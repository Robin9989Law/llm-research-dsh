"""Strictly whitelisted, read-only local CPU audit runner for the Research Cockpit Dashboard.

Enforces DP0-4 and DP1-3:
- Per-script and per-subcommand argument allowlists
- Hard bans on --record-holdout, --write-macros, network --verify-doi without --offline-fixture
- Hard caps on draws <= 20000 and n-boot <= 20000
- Anti-flag-injection (rejects unknown keys and values starting with '-')
- Holdout path & sealed-split hard ban for dataset/stats inputs
- Recursive LaTeX \\input/\\include containment pre-scan within project_root
- Concurrency <= 2, timeout <= 30s, shell=False, stdout/stderr <= 256 KiB, forced --json
- Treats returncode == 1 as a valid completed audit finding violations
- Atomically caches reports under ${PLUGIN_DATA}/projects/<workspace_hash>/audits/
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .collector import (
    CONFIRMATORY_RUN_KINDS,
    EXPLORE_RUN_KINDS,
    MAX_FILE_BYTES,
    ProjectRootError,
    _assert_no_symlinks_under,
    _read_text_bounded,
    atomic_write_json,
    collect_holdout_status,
    ensure_within_root,
    is_holdout_path,
    resolve_data_dir,
    validate_project_root,
    workspace_hash,
)

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

SCRIPT_PATHS: dict[str, Path] = {
    "audit_dataset": PLUGIN_ROOT / "skills" / "experiment-redline-audit" / "scripts" / "audit_dataset.py",
    "audit_stats": PLUGIN_ROOT / "skills" / "experiment-redline-audit" / "scripts" / "audit_stats.py",
    "audit_paper": PLUGIN_ROOT / "skills" / "experiment-redline-audit" / "scripts" / "audit_paper.py",
    "audit_paper_card": PLUGIN_ROOT / "skills" / "research-novelty-and-framing-audit" / "scripts" / "audit_paper_card.py",
    "audit_rebuttal": PLUGIN_ROOT / "skills" / "mock-review-and-rebuttal" / "scripts" / "audit_rebuttal.py",
}

MAX_CONCURRENT_AUDITS = 2
DEFAULT_TIMEOUT_SEC = 30.0
MAX_TIMEOUT_SEC = 30.0
MAX_OUTPUT_BYTES = 256 * 1024  # 256 KiB
MAX_STAT_SAMPLES = 20000

AUDIT_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_AUDITS)

SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_EXPLORE_KINDS = EXPLORE_RUN_KINDS | frozenset({"exploration", "debug"})
_CONFIRM_KINDS = CONFIRMATORY_RUN_KINDS | frozenset({"confirmatory", "final", "eval"})
LATEX_COMMENT_RE = re.compile(r"(?<!\\)((?:\\\\)*)%.*$", flags=re.MULTILINE)
LATEX_INPUT_RE = re.compile(r"(?<!\\)((?:\\\\)*)\\(?:input|include)\s*\{([^{}]+)\}")


class AuditValidationError(ValueError):
    """Raised when audit parameters violate security, allowlist, or path rules."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _reject_nonfinite(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def _check_no_flag_injection(val: str, key: str) -> str:
    if "\x00" in val:
        raise AuditValidationError(f"参数 {key} 包含非法空字节")
    stripped = val.lstrip()
    if stripped.startswith("-"):
        raise AuditValidationError(f"拒绝疑似参数注入的值（以 '-' 开头）: {key}={val!r}")
    return val


def _as_str(val: Any, key: str, *, allow_empty: bool = False) -> str:
    if not isinstance(val, str):
        raise AuditValidationError(f"参数 {key} 必须是字符串")
    _check_no_flag_injection(val, key)
    s = val.strip()
    if not allow_empty and not s:
        raise AuditValidationError(f"参数 {key} 不能为空")
    return s


def _as_bool(val: Any, key: str) -> bool:
    if not isinstance(val, bool):
        raise AuditValidationError(f"参数 {key} 必须是布尔值 (true/false)")
    return val


def _as_int(val: Any, key: str, *, min_val: int | None = None, max_val: int | None = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        if isinstance(val, str):
            _check_no_flag_injection(val, key)
        raise AuditValidationError(f"参数 {key} 必须是整数")
    if min_val is not None and val < min_val:
        raise AuditValidationError(f"参数 {key}={val} 小于允许下限 {min_val}")
    if max_val is not None and val > max_val:
        raise AuditValidationError(f"参数 {key}={val} 超过允许上限 {max_val}")
    return val


def _as_float(
    val: Any,
    key: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
    allow_negative: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        if isinstance(val, str):
            _check_no_flag_injection(val, key)
        raise AuditValidationError(f"参数 {key} 必须是有限数值")
    f = float(val)
    if not math.isfinite(f):
        raise AuditValidationError(f"参数 {key} 不能为 NaN 或 Inf")
    if not allow_negative and f < 0:
        raise AuditValidationError(f"参数 {key} 不能为负数")
    if min_val is not None:
        if (strict_min and f <= min_val) or (not strict_min and f < min_val):
            raise AuditValidationError(f"参数 {key}={f} 超出下限 {min_val}")
    if max_val is not None:
        if (strict_max and f >= max_val) or (not strict_max and f > max_val):
            raise AuditValidationError(f"参数 {key}={f} 超出上限 {max_val}")
    return f


def _as_str_list(val: Any, key: str, *, min_len: int = 1) -> list[str]:
    if not isinstance(val, list):
        raise AuditValidationError(f"参数 {key} 必须是字符串数组")
    out = [_as_str(item, f"{key}[]") for item in val]
    if len(out) < min_len:
        raise AuditValidationError(f"参数 {key} 至少需要 {min_len} 项")
    return out


def _as_path(
    val: Any,
    key: str,
    root_resolved: Path,
    *,
    allow_missing: bool = False,
    block_holdout: bool = True,
    sealed_splits: set[str] | None = None,
) -> Path:
    raw = _as_str(val, key)
    try:
        resolved = ensure_within_root(raw, root_resolved, allow_missing=allow_missing)
    except ProjectRootError as exc:
        raise AuditValidationError(f"参数 {key} 路径不合法: {exc}") from exc
    if block_holdout:
        rel_str = resolved.relative_to(root_resolved).as_posix()
        if is_holdout_path(rel_str, resolved, sealed_splits or set()):
            raise AuditValidationError(f"安全红线拦截：禁止通过 {key} 读取 Holdout/盲测路径 ({rel_str})")
    return resolved


def _as_path_list(
    val: Any,
    key: str,
    root_resolved: Path,
    *,
    min_len: int = 1,
    exact_len: int | None = None,
    block_holdout: bool = True,
    sealed_splits: set[str] | None = None,
) -> list[Path]:
    if not isinstance(val, list):
        raise AuditValidationError(f"参数 {key} 必须是路径数组")
    paths = [
        _as_path(
            item,
            f"{key}[]",
            root_resolved,
            block_holdout=block_holdout,
            sealed_splits=sealed_splits,
        )
        for item in val
    ]
    if exact_len is not None and len(paths) != exact_len:
        raise AuditValidationError(f"参数 {key} 必须恰好包含 {exact_len} 个路径")
    if len(paths) < min_len:
        raise AuditValidationError(f"参数 {key} 至少需要 {min_len} 个路径")
    return paths


def scan_tex_includes_within_root(
    tex_path: Path,
    root_resolved: Path,
    visited: set[Path] | None = None,
    depth: int = 0,
    *,
    sealed_splits: set[str] | None = None,
) -> None:
    """Recursively verify all \\input/\\include targets (including comment lines) stay inside root_resolved and are not holdout paths."""
    if depth > 16:
        raise AuditValidationError(f"LaTeX include 嵌套过深: {tex_path}")
    if visited is None:
        visited = set()
    try:
        resolved = ensure_within_root(tex_path, root_resolved, allow_missing=False)
    except ProjectRootError as exc:
        raise AuditValidationError(f"LaTeX 文件路径不合法: {exc}") from exc

    rel_self = resolved.relative_to(root_resolved).as_posix()
    if is_holdout_path(rel_self, resolved, sealed_splits or set()):
        raise AuditValidationError(f"安全红线拦截：禁止通过 LaTeX 读取 Holdout/盲测路径 ({rel_self})")

    if resolved in visited:
        return
    visited.add(resolved)

    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            raise AuditValidationError(f"LaTeX 文件超过 2 MiB 限制: {resolved.name}")
        raw_text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise AuditValidationError(f"无法读取 LaTeX 文件 {resolved}: {exc}") from exc

    # Scan raw lines BEFORE any comment stripping (catches % REVIEWER: and all % comment lines)
    for match in LATEX_INPUT_RE.finditer(raw_text):
        raw_target = match.group(2).strip()
        if not raw_target or "\x00" in raw_target or "\\" in raw_target:
            raise AuditValidationError(f"LaTeX \\input/\\include 目标非法: {raw_target!r}")
        t_path = Path(raw_target)
        if t_path.is_absolute():
            try:
                abs_res = Path(os.path.abspath(os.fspath(t_path))).resolve(strict=False)
            except OSError as exc:
                raise AuditValidationError(f"LaTeX include 路径无法解析: {raw_target}") from exc
            if not abs_res.is_relative_to(root_resolved):
                raise AuditValidationError(f"LaTeX \\input/\\include 越界工作区: {raw_target}")
            search_bases: list[Path | None] = [None]
        else:
            search_bases = [resolved.parent]
            if resolved.parent != root_resolved:
                search_bases.append(root_resolved)

        in_root_candidates: list[Path] = []
        for base in search_bases:
            cand_raw = t_path if base is None else base / t_path
            cands = [cand_raw] if cand_raw.suffix == ".tex" else [cand_raw.with_name(cand_raw.name + ".tex"), cand_raw]
            matched_existing_in_base = False
            for c in cands:
                # Check containment BEFORE checking existence so ../../etc/passwd is always caught
                try:
                    c_abs = Path(os.path.abspath(os.fspath(c)))
                    c_res = c_abs.resolve(strict=False)
                except OSError as exc:
                    raise AuditValidationError(f"LaTeX include 目标解析失败: {raw_target}") from exc
                if c_abs.is_relative_to(root_resolved) and c_res.is_relative_to(root_resolved):
                    try:
                        c_checked_maybe = ensure_within_root(c_abs, root_resolved, allow_missing=True)
                    except ProjectRootError as exc:
                        raise AuditValidationError(f"LaTeX \\input/\\include 目标路径不合法: {exc}") from exc
                    rel_cand = c_checked_maybe.relative_to(root_resolved).as_posix()
                    if is_holdout_path(rel_cand, c_checked_maybe, sealed_splits or set()):
                        raise AuditValidationError(
                            f"安全红线拦截：LaTeX \\input/\\include 禁止引用 Holdout/盲测路径 ({rel_cand})"
                        )
                    in_root_candidates.append(c_abs)
                    if c_abs.is_file():
                        matched_existing_in_base = True
                else:
                    if c_abs.is_symlink() or c_abs.exists() or c_res.exists():
                        raise AuditValidationError(f"LaTeX \\input/\\include 越界工作区: {raw_target}")
            if matched_existing_in_base:
                break

        if not in_root_candidates:
            raise AuditValidationError(f"LaTeX \\input/\\include 越界工作区: {raw_target}")

        for c_abs in in_root_candidates:
            if c_abs.is_file():
                try:
                    c_checked = ensure_within_root(c_abs, root_resolved, allow_missing=False)
                except ProjectRootError as exc:
                    raise AuditValidationError(f"LaTeX \\input/\\include 目标路径不合法: {exc}") from exc
                scan_tex_includes_within_root(
                    c_checked,
                    root_resolved,
                    visited,
                    depth + 1,
                    sealed_splits=sealed_splits,
                )


def _normalize_key(k: str) -> str:
    if not isinstance(k, str) or not k.strip() or "\x00" in k:
        raise AuditValidationError(f"非法参数名: {k!r}")
    if k.startswith("-"):
        raise AuditValidationError(f"参数名不能带 '-' 前缀: {k!r}")
    return k.replace("_", "-")


def _pick_default_check_holdout_sha256(ledger_path: Path) -> str:
    """Read .research/holdout_access.jsonl and pick contaminated SHA-256 first, else confirm-only SHA-256, else '0'*64."""
    fallback = "0" * 64
    text = _read_text_bounded(ledger_path)
    if not text:
        return fallback
    by_sha_kinds: dict[str, set[str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            row = json.loads(line, parse_constant=_reject_nonfinite)
        except (ValueError, TypeError):
            continue
        if not isinstance(row, dict):
            continue
        sha = row.get("dataset_sha256")
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.strip()):
            continue
        sha_low = sha.strip().lower()
        kinds = by_sha_kinds.setdefault(sha_low, set())
        raw_rk = row.get("run_kind")
        rk = raw_rk.strip().lower() if isinstance(raw_rk, str) else ""
        if not rk:
            raw_st = row.get("status")
            rk = raw_st.strip().lower() if isinstance(raw_st, str) else ""
        if rk:
            kinds.add(rk)

    # Priority 1: Catch real contamination (both explore-like and confirm-like entries on any split, including holdout)
    for sha_low, kinds in by_sha_kinds.items():
        if (kinds & _EXPLORE_KINDS) and (kinds & _CONFIRM_KINDS):
            return sha_low

    # Priority 2: Prefer a SHA-256 with ONLY confirm-like entries (zero explore-like entries), else '0'*64
    confirm_only: str | None = None
    for sha_low, kinds in by_sha_kinds.items():
        if (kinds & _CONFIRM_KINDS) and not (kinds & _EXPLORE_KINDS):
            confirm_only = sha_low
    return confirm_only or fallback


def _build_audit_dataset_argv(
    subcommand: str | None,
    raw_args: dict[str, Any],
    root_resolved: Path,
    sealed_splits: set[str],
) -> tuple[list[str], str | None]:
    if subcommand:
        raise AuditValidationError("audit_dataset 不接受 subcommand")

    norm_args = {_normalize_key(k): v for k, v in raw_args.items()}
    if "record-holdout" in norm_args:
        raise AuditValidationError("安全红线硬封禁：禁止通过看板调用 --record-holdout")

    allowed = {
        "input",
        "splits",
        "parallel",
        "id-field",
        "text-field",
        "label-field",
        "stratum-field",
        "min-stratum-frac",
        "check-holdout",
        "holdout-ledger",
        "dataset-file",
        "dataset-sha256",
        "split",
        "note",
    }
    unknown = sorted(set(norm_args) - allowed)
    if unknown:
        raise AuditValidationError(f"audit_dataset 不允许的参数: {unknown}")

    argv: list[str] = []
    check_holdout = False
    if "check-holdout" in norm_args:
        check_holdout = _as_bool(norm_args["check-holdout"], "check-holdout")
        if check_holdout:
            argv.append("--check-holdout")

    if "input" in norm_args:
        p = _as_path(norm_args["input"], "input", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.extend(["--input", os.fspath(p)])
    if "splits" in norm_args:
        ps = _as_path_list(norm_args["splits"], "splits", root_resolved, min_len=2, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--splits")
        argv.extend(os.fspath(p) for p in ps)
    if "parallel" in norm_args:
        ps = _as_path_list(norm_args["parallel"], "parallel", root_resolved, exact_len=2, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--parallel")
        argv.extend(os.fspath(p) for p in ps)

    for str_key in ("id-field", "text-field", "label-field", "stratum-field", "split", "note"):
        if str_key in norm_args:
            val = _as_str(norm_args[str_key], str_key, allow_empty=(str_key in {"split", "note", "stratum-field"}))
            argv.extend([f"--{str_key}", val])

    if "min-stratum-frac" in norm_args:
        frac = _as_float(norm_args["min-stratum-frac"], "min-stratum-frac", min_val=0.0, max_val=1.0)
        argv.extend(["--min-stratum-frac", str(frac)])

    ledger_path_for_check: Path | None = None
    if "holdout-ledger" in norm_args:
        lp = _as_path(
            norm_args["holdout-ledger"],
            "holdout-ledger",
            root_resolved,
            allow_missing=True,
            block_holdout=True,
            sealed_splits=sealed_splits,
        )
        rel_lp = lp.relative_to(root_resolved).as_posix()
        if not (rel_lp == ".research/holdout_access.jsonl" or rel_lp.endswith("/.research/holdout_access.jsonl")):
            raise AuditValidationError(
                f"安全红线拦截：holdout-ledger 路径必须为 .research/holdout_access.jsonl（收到: {rel_lp}）"
            )
        ledger_path_for_check = lp
        argv.extend(["--holdout-ledger", os.fspath(lp)])
    elif check_holdout:
        try:
            default_lp = ensure_within_root(".research/holdout_access.jsonl", root_resolved, allow_missing=True)
        except ProjectRootError as exc:
            raise AuditValidationError(f"holdout-ledger 路径不合法: {exc}") from exc
        ledger_path_for_check = default_lp
        argv.extend(["--holdout-ledger", os.fspath(default_lp)])

    if "dataset-file" in norm_args:
        if not check_holdout:
            raise AuditValidationError("--dataset-file 仅允许配合 --check-holdout 使用")
        dp = _as_path(
            norm_args["dataset-file"],
            "dataset-file",
            root_resolved,
            block_holdout=True,
            sealed_splits=sealed_splits,
        )
        argv.extend(["--dataset-file", os.fspath(dp)])

    if "dataset-sha256" in norm_args:
        sha = _as_str(norm_args["dataset-sha256"], "dataset-sha256")
        if not SHA256_RE.fullmatch(sha):
            raise AuditValidationError("dataset-sha256 必须是 64 位十六进制 SHA-256")
        argv.extend(["--dataset-sha256", sha.lower()])
    elif check_holdout and "dataset-file" not in norm_args:
        assert ledger_path_for_check is not None
        auto_sha = _pick_default_check_holdout_sha256(ledger_path_for_check)
        argv.extend(["--dataset-sha256", auto_sha])

    if not any(k in norm_args for k in ("input", "splits", "parallel")) and not check_holdout:
        raise AuditValidationError("audit_dataset 至少需要 input、splits、parallel 或 check-holdout=true")

    argv.append("--json")
    return argv, None


def _build_audit_stats_argv(
    subcommand: str | None,
    raw_args: dict[str, Any],
    root_resolved: Path,
    sealed_splits: set[str],
) -> tuple[list[str], str]:
    valid_subs = {"mcnemar", "power", "null-check", "cluster-bootstrap"}
    if not subcommand or subcommand not in valid_subs:
        raise AuditValidationError(f"audit_stats subcommand 必须是 {sorted(valid_subs)} 之一")

    norm_args = {_normalize_key(k): v for k, v in raw_args.items()}
    sub_allow: dict[str, set[str]] = {
        "mcnemar": {"b01", "b10", "input", "alpha", "n-tests", "correction", "alternative", "require-significant"},
        "power": {"p01", "p10", "alpha", "power"},
        "null-check": {"input", "diffs", "draws", "min-draws", "max-fpr", "alpha", "seed"},
        "cluster-bootstrap": {
            "input",
            "treatment",
            "control",
            "expected-arms",
            "n-boot",
            "seed",
            "alpha",
            "non-inferiority-margin",
            "require-beat",
            "require-non-inferior",
        },
    }
    allowed = sub_allow[subcommand]
    unknown = sorted(set(norm_args) - allowed)
    if unknown:
        raise AuditValidationError(f"audit_stats {subcommand} 不允许的参数: {unknown}")

    argv = ["--json", subcommand]

    # Validate hard sample caps before path checks so oversized draws/n-boot always fail on cap
    if subcommand == "null-check":
        if "draws" in norm_args:
            _as_int(norm_args["draws"], "draws", min_val=1, max_val=MAX_STAT_SAMPLES)
        if "min-draws" in norm_args:
            _as_int(norm_args["min-draws"], "min-draws", min_val=1, max_val=MAX_STAT_SAMPLES)
    elif subcommand == "cluster-bootstrap" and "n-boot" in norm_args:
        _as_int(norm_args["n-boot"], "n-boot", min_val=1, max_val=MAX_STAT_SAMPLES)

    if "input" in norm_args:
        p = _as_path(norm_args["input"], "input", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.extend(["--input", os.fspath(p)])

    if subcommand == "mcnemar":
        if "b01" in norm_args:
            argv.extend(["--b01", str(_as_int(norm_args["b01"], "b01", min_val=0))])
        if "b10" in norm_args:
            argv.extend(["--b10", str(_as_int(norm_args["b10"], "b10", min_val=0))])
        if "alpha" in norm_args:
            if isinstance(norm_args["alpha"], str):
                a_str = _as_str(norm_args["alpha"], "alpha")
                try:
                    parsed_alpha = float(a_str)
                except ValueError as exc:
                    raise AuditValidationError("参数 alpha 必须是有限数值") from exc
                a_val = _as_float(parsed_alpha, "alpha", min_val=0.0, max_val=1.0, strict_min=True, strict_max=True)
                argv.extend(["--alpha", a_str])
            else:
                a_val = _as_float(norm_args["alpha"], "alpha", min_val=0.0, max_val=1.0, strict_min=True, strict_max=True)
                argv.extend(["--alpha", str(a_val)])
        if "n-tests" in norm_args:
            argv.extend(["--n-tests", str(_as_int(norm_args["n-tests"], "n-tests", min_val=1))])
        if "correction" in norm_args:
            corr = _as_str(norm_args["correction"], "correction")
            if corr not in {"none", "bonferroni"}:
                raise AuditValidationError("correction 必须是 none 或 bonferroni")
            argv.extend(["--correction", corr])
        if "alternative" in norm_args:
            alt = _as_str(norm_args["alternative"], "alternative")
            if alt not in {"two-sided", "greater"}:
                raise AuditValidationError("alternative 必须是 two-sided 或 greater")
            argv.extend(["--alternative", alt])
        if norm_args.get("require-significant") is not None:
            if _as_bool(norm_args["require-significant"], "require-significant"):
                argv.append("--require-significant")

    elif subcommand == "power":
        for req in ("p01", "p10"):
            if req not in norm_args:
                raise AuditValidationError(f"audit_stats power 缺少必填参数: {req}")
            val = _as_float(norm_args[req], req, min_val=0.0, max_val=1.0, strict_min=True, strict_max=True)
            argv.extend([f"--{req}", str(val)])
        for opt in ("alpha", "power"):
            if opt in norm_args:
                val = _as_float(norm_args[opt], opt, min_val=0.0, max_val=1.0, strict_min=True, strict_max=True)
                argv.extend([f"--{opt}", str(val)])

    elif subcommand == "null-check":
        if "diffs" in norm_args:
            raw_diffs = norm_args["diffs"]
            if not isinstance(raw_diffs, list) or not raw_diffs:
                raise AuditValidationError("diffs 必须是非空数值数组")
            argv.append("--diffs")
            for item in raw_diffs:
                val = _as_float(item, "diffs[]", allow_negative=True)
                # Ensure argparse doesn't interpret non-numeric flags
                argv.append(str(val))
        if "draws" in norm_args:
            draws = _as_int(norm_args["draws"], "draws", min_val=1, max_val=MAX_STAT_SAMPLES)
            argv.extend(["--draws", str(draws)])
        if "min-draws" in norm_args:
            mdraws = _as_int(norm_args["min-draws"], "min-draws", min_val=1, max_val=MAX_STAT_SAMPLES)
            argv.extend(["--min-draws", str(mdraws)])
        if "max-fpr" in norm_args:
            argv.extend(["--max-fpr", str(_as_float(norm_args["max-fpr"], "max-fpr", min_val=0.0, max_val=1.0, strict_min=True))])
        if "alpha" in norm_args:
            argv.extend(["--alpha", str(_as_float(norm_args["alpha"], "alpha", min_val=0.0, max_val=1.0, strict_min=True, strict_max=True))])
        if "seed" in norm_args:
            argv.extend(["--seed", str(_as_int(norm_args["seed"], "seed", min_val=0))])

    elif subcommand == "cluster-bootstrap":
        for req in ("input", "treatment", "control"):
            if req not in norm_args:
                raise AuditValidationError(f"audit_stats cluster-bootstrap 缺少必填参数: {req}")
        argv.extend(["--treatment", _as_str(norm_args["treatment"], "treatment")])
        argv.extend(["--control", _as_str(norm_args["control"], "control")])
        if "expected-arms" in norm_args:
            argv.extend(["--expected-arms", _as_str(norm_args["expected-arms"], "expected-arms")])
        if "n-boot" in norm_args:
            nb = _as_int(norm_args["n-boot"], "n-boot", min_val=1, max_val=MAX_STAT_SAMPLES)
            argv.extend(["--n-boot", str(nb)])
        if "seed" in norm_args:
            argv.extend(["--seed", str(_as_int(norm_args["seed"], "seed", min_val=0))])
        if "alpha" in norm_args:
            argv.extend(["--alpha", str(_as_float(norm_args["alpha"], "alpha", min_val=0.0, max_val=1.0, strict_min=True, strict_max=True))])
        if "non-inferiority-margin" in norm_args:
            argv.extend(["--non-inferiority-margin", str(_as_float(norm_args["non-inferiority-margin"], "non-inferiority-margin", min_val=0.0))])
        rb = _as_bool(norm_args["require-beat"], "require-beat") if "require-beat" in norm_args else False
        rni = _as_bool(norm_args["require-non-inferior"], "require-non-inferior") if "require-non-inferior" in norm_args else False
        if rb and rni:
            raise AuditValidationError("require-beat 与 require-non-inferior 不能同时为 true")
        if rb:
            argv.append("--require-beat")
        if rni:
            argv.append("--require-non-inferior")

    return argv, subcommand


def _build_audit_paper_argv(
    subcommand: str | None,
    raw_args: dict[str, Any],
    root_resolved: Path,
    sealed_splits: set[str],
) -> tuple[list[str], str]:
    valid_subs = {
        "tex-sync",
        "bib-check",
        "svg-check",
        "svg-layout-check",
        "pdf-text-check",
        "fig-lint",
        "consistency-sweep",
        "claim-hygiene",
    }
    if not subcommand or subcommand not in valid_subs:
        raise AuditValidationError(f"audit_paper subcommand 必须是 {sorted(valid_subs)} 之一")

    norm_args = {_normalize_key(k): v for k, v in raw_args.items()}
    if "write-macros" in norm_args:
        raise AuditValidationError("安全红线硬封禁：只读看板禁止调用 --write-macros")

    sub_allow: dict[str, set[str]] = {
        "tex-sync": {"metrics", "tex-files", "decimals", "withdrawn-numbers", "blacklist", "strict-table-numbers"},
        "bib-check": {"bib", "tex-files", "verify-doi", "timeout", "offline-fixture", "strict"},
        "svg-check": {"metrics", "svg-files", "tol", "allow-empty"},
        "svg-layout-check": {"svg-files", "max-width-mm", "min-font-pt", "max-font-pt", "strict"},
        "pdf-text-check": {"pdf-files", "min-font-pt", "max-font-pt", "check-spacing", "strict"},
        "fig-lint": {"py-files", "strict"},
        "consistency-sweep": {"files", "strict"},
        "claim-hygiene": {
            "exploration-firewall",
            "explore-files",
            "explore-file",
            "frozen-files",
            "exempt-numbers",
            "bib-text",
            "check-exploratory-labels",
            "draft-files",
            "keys",
            "check-vague-words",
            "files",
        },
    }
    allowed = sub_allow[subcommand]
    unknown = sorted(set(norm_args) - allowed)
    if unknown:
        raise AuditValidationError(f"audit_paper {subcommand} 不允许的参数: {unknown}")

    argv = ["--json", subcommand]

    def _add_tex_list(key: str, *, required: bool = False) -> None:
        if key not in norm_args:
            if required:
                raise AuditValidationError(f"audit_paper {subcommand} 缺少必填参数: {key}")
            return
        ps = _as_path_list(
            norm_args[key],
            key,
            root_resolved,
            block_holdout=True,
            sealed_splits=sealed_splits,
        )
        for p in ps:
            if p.suffix.lower() == ".tex":
                scan_tex_includes_within_root(p, root_resolved, sealed_splits=sealed_splits)
        argv.append(f"--{key}")
        argv.extend(os.fspath(p) for p in ps)

    if subcommand == "tex-sync":
        if "metrics" in norm_args:
            argv.extend(["--metrics", os.fspath(_as_path(norm_args["metrics"], "metrics", root_resolved, block_holdout=True, sealed_splits=sealed_splits))])
        _add_tex_list("tex-files", required=True)
        if "decimals" in norm_args:
            argv.extend(["--decimals", str(_as_int(norm_args["decimals"], "decimals", min_val=0, max_val=12))])
        if "withdrawn-numbers" in norm_args:
            wn = _as_str_list(norm_args["withdrawn-numbers"], "withdrawn-numbers")
            argv.append("--withdrawn-numbers")
            argv.extend(wn)
        if "blacklist" in norm_args:
            argv.extend(["--blacklist", _as_str(norm_args["blacklist"], "blacklist", allow_empty=True)])
        if norm_args.get("strict-table-numbers") is not None:
            if _as_bool(norm_args["strict-table-numbers"], "strict-table-numbers"):
                argv.append("--strict-table-numbers")

    elif subcommand == "bib-check":
        if "bib" not in norm_args:
            raise AuditValidationError("audit_paper bib-check 缺少必填参数: bib")
        argv.extend(["--bib", os.fspath(_as_path(norm_args["bib"], "bib", root_resolved, block_holdout=True, sealed_splits=sealed_splits))])
        _add_tex_list("tex-files", required=False)
        verify_doi = _as_bool(norm_args["verify-doi"], "verify-doi") if "verify-doi" in norm_args else False
        has_fixture = "offline-fixture" in norm_args and norm_args["offline-fixture"] is not None
        if verify_doi and not has_fixture:
            raise AuditValidationError("安全红线硬封禁：--verify-doi 必须同时提供 --offline-fixture（禁止后台外网请求）")
        if verify_doi:
            argv.append("--verify-doi")
        if has_fixture:
            argv.extend(["--offline-fixture", os.fspath(_as_path(norm_args["offline-fixture"], "offline-fixture", root_resolved, block_holdout=True, sealed_splits=sealed_splits))])
        if "timeout" in norm_args:
            argv.extend(["--timeout", str(_as_float(norm_args["timeout"], "timeout", min_val=0.0, max_val=10.0, strict_min=True))])
        if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
            argv.append("--strict")

    elif subcommand == "svg-check":
        if "metrics" not in norm_args or "svg-files" not in norm_args:
            raise AuditValidationError("audit_paper svg-check 需要 metrics 和 svg-files")
        argv.extend(["--metrics", os.fspath(_as_path(norm_args["metrics"], "metrics", root_resolved, block_holdout=True, sealed_splits=sealed_splits))])
        svgs = _as_path_list(norm_args["svg-files"], "svg-files", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--svg-files")
        argv.extend(os.fspath(p) for p in svgs)
        if "tol" in norm_args:
            argv.extend(["--tol", str(_as_float(norm_args["tol"], "tol", min_val=0.0))])
        if norm_args.get("allow-empty") is not None and _as_bool(norm_args["allow-empty"], "allow-empty"):
            argv.append("--allow-empty")

    elif subcommand == "svg-layout-check":
        if "svg-files" not in norm_args:
            raise AuditValidationError("audit_paper svg-layout-check 需要 svg-files")
        svgs = _as_path_list(norm_args["svg-files"], "svg-files", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--svg-files")
        argv.extend(os.fspath(p) for p in svgs)
        for fk in ("max-width-mm", "min-font-pt", "max-font-pt"):
            if fk in norm_args:
                argv.extend([f"--{fk}", str(_as_float(norm_args[fk], fk, min_val=0.0, strict_min=True))])
        if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
            argv.append("--strict")

    elif subcommand == "pdf-text-check":
        if "pdf-files" not in norm_args:
            raise AuditValidationError("audit_paper pdf-text-check 需要 pdf-files")
        pdfs = _as_path_list(norm_args["pdf-files"], "pdf-files", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--pdf-files")
        argv.extend(os.fspath(p) for p in pdfs)
        for fk in ("min-font-pt", "max-font-pt"):
            if fk in norm_args:
                argv.extend([f"--{fk}", str(_as_float(norm_args[fk], fk, min_val=0.0, strict_min=True))])
        if norm_args.get("check-spacing") is not None and _as_bool(norm_args["check-spacing"], "check-spacing"):
            argv.append("--check-spacing")
        if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
            argv.append("--strict")

    elif subcommand == "fig-lint":
        if "py-files" not in norm_args:
            raise AuditValidationError("audit_paper fig-lint 需要 py-files")
        pys = _as_path_list(norm_args["py-files"], "py-files", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.append("--py-files")
        argv.extend(os.fspath(p) for p in pys)
        if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
            argv.append("--strict")

    elif subcommand == "consistency-sweep":
        _add_tex_list("files", required=True)
        if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
            argv.append("--strict")

    elif subcommand == "claim-hygiene":
        for bkey in ("exploration-firewall", "check-exploratory-labels", "check-vague-words"):
            if bkey in norm_args and _as_bool(norm_args[bkey], bkey):
                argv.append(f"--{bkey}")
        for pkey in ("explore-files", "explore-file", "frozen-files", "draft-files", "files"):
            _add_tex_list(pkey, required=False)
        for skey in ("exempt-numbers", "bib-text", "keys"):
            if skey in norm_args:
                vals = _as_str_list(norm_args[skey], skey)
                argv.append(f"--{skey}")
                argv.extend(vals)

    return argv, subcommand


def _build_audit_paper_card_argv(
    subcommand: str | None,
    raw_args: dict[str, Any],
    root_resolved: Path,
    sealed_splits: set[str],
) -> tuple[list[str], None]:
    if subcommand:
        raise AuditValidationError("audit_paper_card 不接受 subcommand")

    norm_args = {_normalize_key(k): v for k, v in raw_args.items()}
    allowed = {"note", "mode", "manifest", "strict"}
    unknown = sorted(set(norm_args) - allowed)
    if unknown:
        raise AuditValidationError(f"audit_paper_card 不允许的参数: {unknown}")

    for req in ("note", "mode"):
        if req not in norm_args:
            raise AuditValidationError(f"audit_paper_card 缺少必填参数: {req}")

    note_p = _as_path(norm_args["note"], "note", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
    mode = _as_str(norm_args["mode"], "mode")
    if mode not in {"page-grounded", "structure-grounded", "source-limited"}:
        raise AuditValidationError("mode 必须是 page-grounded / structure-grounded / source-limited 之一")

    argv = ["--note", os.fspath(note_p), "--mode", mode]
    if "manifest" in norm_args and norm_args["manifest"] is not None:
        mp = _as_path(norm_args["manifest"], "manifest", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        argv.extend(["--manifest", os.fspath(mp)])
    if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
        argv.append("--strict")
    argv.append("--json")
    return argv, None


def _build_audit_rebuttal_argv(
    subcommand: str | None,
    raw_args: dict[str, Any],
    root_resolved: Path,
    sealed_splits: set[str],
) -> tuple[list[str], None]:
    if subcommand:
        raise AuditValidationError("audit_rebuttal 不接受 subcommand")

    norm_args = {_normalize_key(k): v for k, v in raw_args.items()}
    allowed = {"response", "manuscript", "redline", "expected-comments", "reviewer-counts", "strict"}
    unknown = sorted(set(norm_args) - allowed)
    if unknown:
        raise AuditValidationError(f"audit_rebuttal 不允许的参数: {unknown}")

    for req in ("response", "manuscript"):
        if req not in norm_args:
            raise AuditValidationError(f"audit_rebuttal 缺少必填参数: {req}")

    resp_p = _as_path(norm_args["response"], "response", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
    manu_p = _as_path(norm_args["manuscript"], "manuscript", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
    scan_tex_includes_within_root(resp_p, root_resolved, sealed_splits=sealed_splits)
    scan_tex_includes_within_root(manu_p, root_resolved, sealed_splits=sealed_splits)

    argv = ["--response", os.fspath(resp_p), "--manuscript", os.fspath(manu_p)]
    if "redline" in norm_args and norm_args["redline"] is not None:
        red_p = _as_path(norm_args["redline"], "redline", root_resolved, block_holdout=True, sealed_splits=sealed_splits)
        scan_tex_includes_within_root(red_p, root_resolved, sealed_splits=sealed_splits)
        argv.extend(["--redline", os.fspath(red_p)])
    if "expected-comments" in norm_args and norm_args["expected-comments"] is not None:
        argv.extend(["--expected-comments", str(_as_int(norm_args["expected-comments"], "expected-comments", min_val=1))])
    if "reviewer-counts" in norm_args and norm_args["reviewer-counts"] is not None:
        argv.extend(["--reviewer-counts", _as_str(norm_args["reviewer-counts"], "reviewer-counts")])
    if norm_args.get("strict") is not None and _as_bool(norm_args["strict"], "strict"):
        argv.append("--strict")
    argv.append("--json")
    return argv, None


def _truncate_text(raw: str, max_bytes: int = MAX_OUTPUT_BYTES) -> tuple[str, bool]:
    encoded = raw.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw, False
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated, True


def _cache_audit_report(
    data_dir: Path,
    root_resolved: Path,
    auditor: str,
    subcommand: str | None,
    result: dict[str, Any],
) -> Path:
    data_dir_resolved = Path(os.path.abspath(os.fspath(data_dir)))
    ws_id = workspace_hash(root_resolved)
    cache_name = f"{auditor}__{subcommand}.json" if auditor == "audit_paper" and subcommand else f"{auditor}.json"
    target_cache = data_dir_resolved / "projects" / ws_id / "audits" / cache_name
    _assert_no_symlinks_under(data_dir_resolved, target_cache)
    atomic_write_json(data_dir_resolved, target_cache, result)
    return target_cache


def _append_audit_history(data_dir: Path, root_resolved: Path, entry: dict[str, Any]) -> None:
    data_dir_resolved = Path(os.path.abspath(os.fspath(data_dir)))
    ws_id = workspace_hash(root_resolved)
    audits_dir = data_dir_resolved / "projects" / ws_id / "audits"
    hist_file = audits_dir / "history.jsonl"
    if not hist_file.is_relative_to(data_dir_resolved):
        raise ValueError("History path must reside inside data_dir")
    _assert_no_symlinks_under(data_dir_resolved, hist_file)
    audits_dir.mkdir(parents=True, exist_ok=True)
    _assert_no_symlinks_under(data_dir_resolved, hist_file)
    line = json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n"
    with hist_file.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()


def run_cpu_audit(
    *,
    project_root: str,
    auditor: str,
    subcommand: str | None = None,
    target_args: dict[str, Any] | None = None,
    data_dir: str | Path | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Validate parameters, execute a whitelisted CPU audit script, and cache its JSON report."""
    if auditor not in SCRIPT_PATHS:
        raise AuditValidationError(f"未知审计脚本: {auditor!r}")
    script_path = SCRIPT_PATHS[auditor]
    if not script_path.is_file():
        raise AuditValidationError(f"审计脚本不存在: {script_path}")

    root_resolved = validate_project_root(project_root)
    dd = resolve_data_dir(data_dir)
    raw_args = target_args if target_args is not None else {}
    if not isinstance(raw_args, dict):
        raise AuditValidationError("target_args 必须是对象字典")

    _, sealed_splits = collect_holdout_status(root_resolved)

    if auditor == "audit_dataset":
        argv_tail, norm_sub = _build_audit_dataset_argv(subcommand, raw_args, root_resolved, sealed_splits)
    elif auditor == "audit_stats":
        argv_tail, norm_sub = _build_audit_stats_argv(subcommand, raw_args, root_resolved, sealed_splits)
    elif auditor == "audit_paper":
        argv_tail, norm_sub = _build_audit_paper_argv(subcommand, raw_args, root_resolved, sealed_splits)
    elif auditor == "audit_paper_card":
        argv_tail, norm_sub = _build_audit_paper_card_argv(subcommand, raw_args, root_resolved, sealed_splits)
    elif auditor == "audit_rebuttal":
        argv_tail, norm_sub = _build_audit_rebuttal_argv(subcommand, raw_args, root_resolved, sealed_splits)
    else:
        raise AuditValidationError(f"不支持的审计脚本: {auditor!r}")

    eff_timeout = min(max(float(timeout_sec), 1.0), MAX_TIMEOUT_SEC)
    cmd = [sys.executable, "-B", os.fspath(script_path), *argv_tail]

    acquired = AUDIT_SEMAPHORE.acquire(timeout=eff_timeout)
    if not acquired:
        raise AuditValidationError("并发 CPU 体检任务已达上限（<= 2），请稍后重试")
    try:
        proc = subprocess.run(
            cmd,
            cwd=os.fspath(root_resolved),
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=eff_timeout,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except subprocess.TimeoutExpired as exc:
        raise AuditValidationError(f"审计脚本执行超时（>{eff_timeout:.0f}s）: {auditor}") from exc
    finally:
        AUDIT_SEMAPHORE.release()

    stdout_text, stdout_truncated = _truncate_text(proc.stdout or "")
    stderr_text, stderr_truncated = _truncate_text(proc.stderr or "")

    parsed_report: dict[str, Any] | None = None
    parse_error: str | None = None
    if stdout_text.strip():
        try:
            loaded = json.loads(stdout_text, parse_constant=_reject_nonfinite)
            if isinstance(loaded, dict):
                parsed_report = loaded
            else:
                parse_error = "审计脚本输出的 JSON 顶层不是对象"
        except (ValueError, TypeError) as exc:
            parse_error = f"审计脚本输出 JSON 解析失败: {exc}"

    # Explicitly treat returncode == 1 as a VALID completed audit finding violations
    ok = proc.returncode in (0, 1) and parsed_report is not None
    ts = _utc_now_iso()

    result: dict[str, Any] = {
        "ok": ok,
        "auditor": auditor,
        "subcommand": norm_sub,
        "returncode": proc.returncode,
        "timestamp": ts,
        "project_root": os.fspath(root_resolved),
        "report": parsed_report,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
    }
    if not ok:
        result["error"] = parse_error or stderr_text.strip() or f"审计脚本异常退出 (returncode={proc.returncode})"
        if stderr_text.strip():
            result["stderr"] = stderr_text[:4096]

    # Atomically cache valid audit reports (RC 0 or RC 1) under ${PLUGIN_DATA}
    if ok:
        try:
            target_cache = _cache_audit_report(dd, root_resolved, auditor, norm_sub, result)
            passed_flag = parsed_report.get("passed") if isinstance(parsed_report, dict) else (proc.returncode == 0)
            v_cnt = len(parsed_report.get("violations", [])) if isinstance(parsed_report, dict) and isinstance(parsed_report.get("violations"), list) else (0 if passed_flag else 1)
            w_cnt = len(parsed_report.get("warnings", [])) if isinstance(parsed_report, dict) and isinstance(parsed_report.get("warnings"), list) else 0
            label = f"{auditor}:{norm_sub}" if norm_sub else auditor
            _append_audit_history(
                dd,
                root_resolved,
                {
                    "timestamp": ts,
                    "auditor": auditor,
                    "subcommand": norm_sub,
                    "label": label,
                    "status": "pass" if passed_flag and w_cnt == 0 else ("warn" if passed_flag else "fail"),
                    "passed": bool(passed_flag),
                    "returncode": proc.returncode,
                    "violations_count": v_cnt,
                    "warnings_count": w_cnt,
                },
            )
            result["cached_path"] = os.fspath(target_cache)
        except OSError as exc:
            raise AuditValidationError(f"缓存或历史记录写入被拒绝: {exc}") from exc

    return result
