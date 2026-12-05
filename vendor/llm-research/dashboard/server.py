#!/usr/bin/env python3
"""Pure Python stdlib MCP stdio NDJSON server for the llm-research Research Cockpit Dashboard."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from dashboard import __version__  # noqa: E402
from dashboard.audit_runner import AuditValidationError, run_cpu_audit  # noqa: E402
from dashboard.collector import (  # noqa: E402
    VALID_TABS,
    ProjectRootError,
    collect_dashboard_data,
    format_dashboard_summary_lines,
    resolve_data_dir,
)

DASHBOARD_URI = "ui://llm-research/dashboard.html"
DASHBOARD_MIME = "text/html;profile=mcp-app"
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

TOOLS_DEFINITION: list[dict[str, Any]] = [
    {
        "name": "open_research_dashboard",
        "title": "科研看板",
        "description": "打开或刷新 llm-research 科研驾驶舱看板，返回 3 行中文摘要与紧凑结构化概览（不读取 Holdout 内容）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {
                    "type": "string",
                    "description": "科研项目根目录绝对路径（可选，不传则按 MCP roots 与已登记项目解析）",
                },
                "tab": {
                    "type": "string",
                    "enum": ["overview", "stages", "precompute", "audits", "anomalies"],
                    "description": "默认打开的看板分页（可选）",
                },
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"resourceUri": DASHBOARD_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [{"type": "aux_pane", "title": "科研看板"}]
            },
        },
    },
    {
        "name": "app_get_dashboard_details",
        "title": "拉取看板分页详情",
        "description": "供科研看板界面按需拉取阶段信号、预计算清单、红线明细、待补人工项与双格式异常记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {
                    "type": "string",
                    "description": "科研项目根目录绝对路径（可选）",
                },
                "tab": {
                    "type": "string",
                    "enum": ["overview", "stages", "precompute", "audits", "anomalies"],
                    "description": "目标分页标识（可选）",
                },
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "app_run_cpu_audit",
        "title": "执行本地 CPU 体检",
        "description": "按严格只读参数白名单执行 5 个本地 audit_*.py 脚本之一，并将结果原子缓存到插件数据目录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_root": {
                    "type": "string",
                    "description": "科研项目根目录绝对路径",
                },
                "auditor": {
                    "type": "string",
                    "enum": [
                        "audit_dataset",
                        "audit_stats",
                        "audit_paper",
                        "audit_paper_card",
                        "audit_rebuttal",
                    ],
                    "description": "要执行的体检脚本名称",
                },
                "subcommand": {
                    "type": "string",
                    "description": "子命令（audit_stats 与 audit_paper 必填）",
                },
                "target_args": {
                    "type": "object",
                    "description": "白名单校验后的只读参数字典",
                },
            },
            "required": ["project_root", "auditor"],
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
]


def _extract_file_roots(raw_roots: Any) -> list[str]:
    paths: list[str] = []
    if not isinstance(raw_roots, list):
        return paths
    for item in raw_roots:
        uri = item.get("uri") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        if not isinstance(uri, str) or not uri.strip():
            continue
        if uri.startswith("file://"):
            parsed = urlparse(uri)
            local = unquote(parsed.path)
            if local:
                paths.append(local)
        elif not "://" in uri:
            paths.append(uri.strip())
    return paths


def _resolve_dashboard_html_path() -> Path:
    override = os.environ.get("LLM_RESEARCH_DASHBOARD_HTML", "").strip()
    if override:
        return Path(override).expanduser()
    return PLUGIN_ROOT / "dashboard" / "assets" / "dashboard.html"


class DashboardMCPServer:
    """Line-delimited JSON-RPC 2.0 MCP stdio server."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = resolve_data_dir(data_dir)
        self.mcp_roots: list[str] = []

    def _emit_response(self, req_id: Any, result: dict[str, Any]) -> None:
        payload = {"jsonrpc": "2.0", "id": req_id, "result": result}
        line = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def _emit_error(self, req_id: Any, code: int, message: str, data: Any = None) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        payload = {"jsonrpc": "2.0", "id": req_id, "error": err}
        line = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        for key in ("roots", "workspaceFolders"):
            extracted = _extract_file_roots(params.get(key))
            for r in extracted:
                if r not in self.mcp_roots:
                    self.mcp_roots.append(r)

        init_opts = params.get("initializationOptions")
        if isinstance(init_opts, dict):
            for r in _extract_file_roots(init_opts.get("roots")):
                if r not in self.mcp_roots:
                    self.mcp_roots.append(r)

        req_proto = params.get("protocolVersion")
        proto = req_proto.strip() if isinstance(req_proto, str) and req_proto.strip() else DEFAULT_PROTOCOL_VERSION
        return {
            "protocolVersion": proto,
            "capabilities": {
                "tools": {},
                "resources": {},
            },
            "serverInfo": {
                "name": "llm-research-dashboard",
                "version": __version__,
            },
        }

    def _handle_resources_list(self) -> dict[str, Any]:
        return {
            "resources": [
                {
                    "uri": DASHBOARD_URI,
                    "name": "科研驾驶舱看板",
                    "description": "llm-research 本地只读科研进度、预计算指纹与红线体检看板",
                    "mimeType": DASHBOARD_MIME,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        }

    def _handle_resources_read(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("INVALID_PARAMS: resources/read requires string 'uri'")
        if uri.strip() != DASHBOARD_URI:
            raise LookupError(f"UNKNOWN_RESOURCE: {uri}")

        html_path = _resolve_dashboard_html_path()
        try:
            if not html_path.is_file():
                raise FileNotFoundError(f"Dashboard HTML asset not found: {html_path}")
            html_text = html_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"Failed to read dashboard HTML ({html_path}): {exc}") from exc

        return {
            "contents": [
                {
                    "uri": DASHBOARD_URI,
                    "mimeType": DASHBOARD_MIME,
                    "text": html_text,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        }

    def _tool_error(self, message: str, structured: dict[str, Any] | None = None) -> dict[str, Any]:
        res: dict[str, Any] = {
            "content": [{"type": "text", "text": message}],
            "isError": True,
        }
        if structured is not None:
            res["structuredContent"] = structured
        return res

    def _handle_tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("INVALID_PARAMS: tools/call requires string 'name'")

        raw_args = params.get("arguments")
        if raw_args is None:
            args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            raise ValueError("INVALID_PARAMS: tools/call 'arguments' must be an object")

        if name == "open_research_dashboard":
            allowed_keys = {"project_root", "tab"}
            unknown = sorted(set(args) - allowed_keys)
            if unknown:
                return self._tool_error(f"不支持的参数: {unknown}")
            tab = args.get("tab")
            if tab is not None and (not isinstance(tab, str) or tab not in VALID_TABS):
                return self._tool_error(f"无效的 tab 参数: {tab!r}")
            project_root = args.get("project_root")
            if project_root is not None and not isinstance(project_root, str):
                return self._tool_error("project_root 必须是字符串")
            try:
                collected = collect_dashboard_data(
                    project_root=project_root,
                    tab=tab,
                    mcp_roots=self.mcp_roots,
                    data_dir=self.data_dir,
                )
            except ProjectRootError as exc:
                return self._tool_error(str(exc))

            snapshot = collected["snapshot"]
            summary = format_dashboard_summary_lines(snapshot)
            return {
                "content": [{"type": "text", "text": summary}],
                "structuredContent": snapshot,
            }

        if name == "app_get_dashboard_details":
            allowed_keys = {"project_root", "tab"}
            unknown = sorted(set(args) - allowed_keys)
            if unknown:
                return self._tool_error(f"不支持的参数: {unknown}")
            tab = args.get("tab")
            if tab is not None and (not isinstance(tab, str) or tab not in VALID_TABS):
                return self._tool_error(f"无效的 tab 参数: {tab!r}")
            project_root = args.get("project_root")
            if project_root is not None and not isinstance(project_root, str):
                return self._tool_error("project_root 必须是字符串")
            try:
                collected = collect_dashboard_data(
                    project_root=project_root,
                    tab=tab,
                    mcp_roots=self.mcp_roots,
                    data_dir=self.data_dir,
                )
            except ProjectRootError as exc:
                return self._tool_error(str(exc))

            snapshot = collected["snapshot"]
            details = collected["details"]
            payload = {
                "bound": snapshot["bound"],
                "tab": snapshot["active_tab"],
                "snapshot": snapshot,
                "details": details,
            }
            return {
                "content": [{"type": "text", "text": format_dashboard_summary_lines(snapshot)}],
                "structuredContent": payload,
            }

        if name == "app_run_cpu_audit":
            allowed_keys = {"project_root", "auditor", "subcommand", "target_args"}
            unknown = sorted(set(args) - allowed_keys)
            if unknown:
                return self._tool_error(f"不支持的参数: {unknown}")
            project_root = args.get("project_root")
            auditor = args.get("auditor")
            subcommand = args.get("subcommand")
            target_args = args.get("target_args")
            if not isinstance(project_root, str) or not project_root.strip():
                return self._tool_error("app_run_cpu_audit 需要非空字符串 project_root")
            if not isinstance(auditor, str) or not auditor.strip():
                return self._tool_error("app_run_cpu_audit 需要非空字符串 auditor")
            if subcommand is not None and not isinstance(subcommand, str):
                return self._tool_error("subcommand 必须是字符串")
            if target_args is not None and not isinstance(target_args, dict):
                return self._tool_error("target_args 必须是对象字典")

            try:
                run_res = run_cpu_audit(
                    project_root=project_root,
                    auditor=auditor,
                    subcommand=subcommand,
                    target_args=target_args,
                    data_dir=self.data_dir,
                )
            except (AuditValidationError, ProjectRootError) as exc:
                return self._tool_error(str(exc))

            if not run_res["ok"]:
                return self._tool_error(
                    f"体检执行失败 ({auditor}, rc={run_res['returncode']}): {run_res.get('error', '')}",
                    structured=run_res,
                )

            rc = run_res["returncode"]
            status_text = "通过 (RC=0)" if rc == 0 else "检出红线违规 (RC=1)"
            return {
                "content": [{"type": "text", "text": f"{auditor} 已完成：{status_text}"}],
                "structuredContent": run_res,
            }

        raise LookupError(f"UNKNOWN_TOOL: {name}")

    def handle_line(self, raw_line: str) -> None:
        line = raw_line.strip()
        if not line:
            return
        try:
            msg = json.loads(line)
        except (ValueError, TypeError) as exc:
            self._emit_error(None, -32700, f"Parse error: {exc}")
            return

        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            req_id = msg.get("id") if isinstance(msg, dict) else None
            if not isinstance(req_id, (str, int)) or isinstance(req_id, bool):
                req_id = None
            self._emit_error(req_id, -32600, "Invalid Request")
            return

        has_id = "id" in msg
        req_id = msg.get("id")
        method = msg.get("method")

        # Silently ignore JSON-RPC responses (e.g. roots/list reply) if any arrive
        if has_id and method is None and ("result" in msg or "error" in msg):
            res = msg.get("result")
            if isinstance(res, dict) and "roots" in res:
                for r in _extract_file_roots(res.get("roots")):
                    if r not in self.mcp_roots:
                        self.mcp_roots.append(r)
            return

        # Notifications (no "id" key): consume silently with NO response
        if not has_id:
            if method == "notifications/roots/list_changed":
                pass
            return

        if not isinstance(req_id, (str, int)) or isinstance(req_id, bool):
            self._emit_error(None, -32600, "Invalid Request: invalid id")
            return

        if not isinstance(method, str) or not method:
            self._emit_error(req_id, -32600, "Invalid Request: missing method")
            return

        raw_params = msg.get("params")
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            self._emit_error(req_id, -32602, "Invalid params: expected object")
            return

        try:
            if method == "initialize":
                self._emit_response(req_id, self._handle_initialize(params))
            elif method == "ping":
                self._emit_response(req_id, {})
            elif method == "resources/list":
                self._emit_response(req_id, self._handle_resources_list())
            elif method == "resources/read":
                self._emit_response(req_id, self._handle_resources_read(params))
            elif method == "tools/list":
                self._emit_response(req_id, {"tools": TOOLS_DEFINITION})
            elif method == "tools/call":
                self._emit_response(req_id, self._handle_tools_call(params))
            else:
                self._emit_error(req_id, -32601, f"Method not found: {method}")
        except ValueError as exc:
            self._emit_error(req_id, -32602, str(exc))
        except LookupError as exc:
            self._emit_error(req_id, -32601, str(exc))
        except Exception as exc:  # pragma: no cover - defensive boundary
            print(f"[dashboard-mcp] internal error on {method}: {exc}", file=sys.stderr)
            self._emit_error(req_id, -32603, f"Internal error: {exc}")

    def serve_forever(self) -> int:
        while True:
            raw_line = sys.stdin.readline()
            if not raw_line:
                break
            self.handle_line(raw_line)
        return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="llm-research MCP App Dashboard stdio server")
    parser.add_argument("--data-dir", default=None, help="Plugin data directory (${PLUGIN_DATA}).")
    args = parser.parse_args(argv)

    server = DashboardMCPServer(data_dir=args.data_dir)
    return server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
