"""Read-only workspace collector for the llm-research Research Cockpit Dashboard.

Enforces strict security invariants:
- Workspace root whitelist/blacklist and atomic registration in ${PLUGIN_DATA}/projects.json
- No blind scanning of $HOME, cwd, or plugin directory on unbound cold start
- Path.resolve().is_relative_to() containment (no string startswith)
- followlinks=False, traversal depth <= 6, single file read <= 2 MiB
- Sensitive file exclusion (.env*, *.pem, *.key, *secret*, *token*, *credential*, colab_*.json, .git, .venv, node_modules)
- Holdout zero-leakage (only reads .research/holdout_access.jsonl ledger metadata; never reads holdout files)
- Precompute manifest checks (stat + raw line count only; never parses dataset/generation fields)
- Dual anomaly_log.md parser (YAML frontmatter + [ANOMALY LOG] 7-field blocks)
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_WALK_DEPTH = 6
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_SNAPSHOT_BYTES = 60 * 1024  # Keep structuredContent comfortably < 64 KB
VALID_TABS = frozenset({"overview", "stages", "precompute", "audits", "anomalies"})

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)

HOLDOUT_NAME_RE = re.compile(r"(holdout|blind_test|final_test|private_test)", re.IGNORECASE)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EXPLORE_RUN_KINDS = frozenset({"explore", "smoke", "tune"})
CONFIRMATORY_RUN_KINDS = frozenset({"confirm", "final_eval"})
ALLOWED_RUN_KINDS = EXPLORE_RUN_KINDS | CONFIRMATORY_RUN_KINDS

AUTHOR_NEEDED_RE = re.compile(
    r"(\[AUTHOR_INPUT_NEEDED\b[^\n\]]*\]?|\[Evidence needed\b[^\n\]]*\]?|`AUTHOR_INPUT_NEEDED:[^`\n]+`|AUTHOR_INPUT_NEEDED:\s*[^\n]+)"
)
ANOMALY_HEADER_RE = re.compile(r"^\s*\[ANOMALY LOG\]\s*$", re.IGNORECASE)
ANOMALY_FIELD_RE = re.compile(r"^\s*(?:-\s*)?([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.*)$")

AUDITORS_ORDER = (
    "audit_dataset",
    "audit_stats",
    "audit_paper",
    "audit_paper_card",
    "audit_rebuttal",
)

ANOMALY_7_FIELDS = frozenset(
    {
        "timestamp",
        "step_or_arm",
        "symptom",
        "vram_or_exit_code",
        "suspected_cause",
        "action_taken",
        "invalidated_outputs",
    }
)


class ProjectRootError(ValueError):
    """Raised when a workspace path is invalid, blacklisted, or escapes boundaries."""


def _reject_nonfinite(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_json_loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_nonfinite)


def _allowed_temp_parents() -> list[Path]:
    """Return resolved temp container directories whose subdirectories (not themselves) are allowed."""
    candidates: list[Path] = []
    for raw in ("/tmp", "/private/tmp", "/private/var/folders", "/private/var/tmp", tempfile.gettempdir()):
        try:
            p = Path(raw).resolve()
            if p not in candidates:
                candidates.append(p)
        except OSError:
            continue
    return candidates


def _is_inside_allowed_temp_subtree(resolved: Path) -> bool:
    for parent in _allowed_temp_parents():
        if resolved != parent and resolved.is_relative_to(parent):
            return True
    return False


def is_blacklisted_root(raw_path: str | Path) -> str | None:
    """Return reason string if raw_path hits the root hard blacklist, else None."""
    try:
        expanded = Path(raw_path).expanduser()
        raw_abs = Path(os.path.abspath(os.fspath(expanded)))
        resolved = expanded.resolve()
    except OSError as exc:
        return f"无法解析路径: {exc}"

    home = Path.home()
    try:
        home_resolved = home.resolve()
    except OSError:
        home_resolved = home

    # Exact matches: / and $HOME itself (and bare temp roots)
    exact_ban = {Path("/"), home, home_resolved}
    for t in ("/tmp", "/private/tmp", tempfile.gettempdir()):
        try:
            exact_ban.add(Path(t))
            exact_ban.add(Path(t).resolve())
        except OSError:
            pass

    if raw_abs in exact_ban or resolved in exact_ban:
        return f"禁止将系统根目录、用户主目录或裸临时根目录作为工作区: {raw_path}"

    # Privacy directories inside $HOME (and anything inside them)
    for priv_name in (".ssh", ".aws", ".config", ".gnupg"):
        for base in {home, home_resolved}:
            priv_dir = base / priv_name
            priv_candidates = [priv_dir]
            try:
                priv_candidates.append(priv_dir.resolve())
            except OSError:
                pass
            for target in priv_candidates:
                if raw_abs.is_relative_to(target) or resolved.is_relative_to(target):
                    return f"禁止访问隐私敏感目录: {raw_path}"

    # System subtrees (and anything inside them)
    always_banned_subtrees: list[Path] = []
    for sys_dir in ("/etc", "/usr", "/System", "/Library", "/bin", "/sbin", "/private/etc"):
        always_banned_subtrees.append(Path(sys_dir))
        try:
            always_banned_subtrees.append(Path(sys_dir).resolve())
        except OSError:
            pass

    for target in always_banned_subtrees:
        if raw_abs.is_relative_to(target) or resolved.is_relative_to(target):
            return f"禁止访问系统目录: {raw_path}"

    # /var and /private (and anything inside them EXCEPT concrete temp subdirectories like pytest tmp_path)
    var_priv_subtrees: list[Path] = []
    for vp in ("/var", "/private", "/private/var"):
        var_priv_subtrees.append(Path(vp))
        try:
            var_priv_subtrees.append(Path(vp).resolve())
        except OSError:
            pass

    in_var_or_private = any(
        raw_abs.is_relative_to(t) or resolved.is_relative_to(t) for t in var_priv_subtrees
    )
    if in_var_or_private and not _is_inside_allowed_temp_subtree(resolved):
        return f"禁止访问受限系统目录 (/var 或 /private): {raw_path}"

    return None


def validate_project_root(raw_path: str | Path) -> Path:
    """Validate and resolve a workspace root, raising ProjectRootError if unsafe or invalid."""
    if not isinstance(raw_path, (str, Path)):
        raise ProjectRootError("project_root 必须是路径字符串")
    raw_str = os.fspath(raw_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise ProjectRootError("project_root 不能为空或包含空字节")

    ban_reason = is_blacklisted_root(raw_str)
    if ban_reason is not None:
        raise ProjectRootError(ban_reason)

    expanded = Path(raw_str).expanduser()
    if expanded.is_symlink():
        # Verify resolved target isn't blacklisted either (already checked above),
        # and reject direct symlink roots pointing to unexpected targets.
        raise ProjectRootError(f"禁止直接绑定软链接作为工作区根目录: {raw_str}")

    try:
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ProjectRootError(f"工作区目录不存在或不可访问: {raw_str} ({exc})") from exc

    if not resolved.is_dir():
        raise ProjectRootError(f"工作区路径不是目录: {raw_str}")

    ban_resolved = is_blacklisted_root(resolved)
    if ban_resolved is not None:
        raise ProjectRootError(ban_resolved)

    return resolved


def is_sensitive_name(name: str) -> bool:
    """Return True if a file or directory name matches sensitive patterns."""
    low = name.lower()
    if low.startswith(".env"):
        return True
    if low.endswith(".pem") or low.endswith(".key"):
        return True
    if any(kw in low for kw in ("secret", "token", "credential")):
        return True
    if fnmatch.fnmatch(low, "colab_*.json"):
        return True
    return False


def ensure_within_root(
    candidate: str | Path,
    root_resolved: Path,
    *,
    allow_missing: bool = False,
) -> Path:
    """Verify candidate path is inside root_resolved with no symlink traversal or prefix tricks."""
    raw_str = os.fspath(candidate)
    if not raw_str or "\x00" in raw_str:
        raise ProjectRootError("路径不能为空或包含空字节")

    p = Path(raw_str)
    if not p.is_absolute():
        p = root_resolved / p

    # Reject symlinks anywhere along the relative segment under root_resolved
    try:
        abs_p = Path(os.path.abspath(os.fspath(p)))
        if not abs_p.is_relative_to(root_resolved):
            raise ProjectRootError(f"路径越界（不在工作区内）: {candidate}")
        rel = abs_p.relative_to(root_resolved)
        cur = root_resolved
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                raise ProjectRootError(f"拒绝通过软链接访问路径: {candidate}")
        resolved = abs_p.resolve(strict=not allow_missing)
    except ProjectRootError:
        raise
    except OSError as exc:
        raise ProjectRootError(f"路径不可访问: {candidate} ({exc})") from exc

    if not resolved.is_relative_to(root_resolved):
        raise ProjectRootError(f"路径解析后越出工作区: {candidate}")

    # Check relative parts for excluded dirs or sensitive files
    rel_resolved = resolved.relative_to(root_resolved)
    for part in rel_resolved.parts[:-1]:
        if part in EXCLUDED_DIRS or is_sensitive_name(part):
            raise ProjectRootError(f"拒绝访问受限目录内的路径: {candidate}")
    if rel_resolved.parts and is_sensitive_name(rel_resolved.name):
        raise ProjectRootError(f"拒绝访问敏感文件: {candidate}")

    return resolved


def is_holdout_path(rel_path_str: str, path: Path, sealed_splits: set[str]) -> bool:
    """Return True if path matches holdout patterns or a sealed split (except the ledger itself)."""
    norm_rel = rel_path_str.replace("\\", "/")
    if norm_rel == ".research/holdout_access.jsonl":
        return False
    if HOLDOUT_NAME_RE.search(norm_rel):
        return True
    if sealed_splits:
        rel_low = norm_rel.lower()
        stem_low = path.stem.lower()
        name_low = path.name.lower()
        parts_low = [pt.lower() for pt in Path(norm_rel).parts[:-1]]
        for split in sealed_splits:
            sp = split.strip().lower()
            if not sp:
                continue
            if rel_low == sp or name_low == sp or stem_low == sp or name_low.startswith(f"{sp}."):
                return True
            if sp in parts_low and path.suffix.lower() in {".jsonl", ".json", ".csv", ".tsv", ".parquet"}:
                return True
    return False


def _read_text_bounded(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str | None:
    """Read a regular non-symlink UTF-8 file up to max_bytes; return None if oversized/unreadable."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        st = path.stat()
        if st.st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


# ---------------------------------------------------------------------------
# ${PLUGIN_DATA} resolution & atomic JSON helpers
# ---------------------------------------------------------------------------


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    """Resolve plugin data directory without touching $HOME blindly."""
    raw = data_dir if data_dir is not None else os.environ.get("PLUGIN_DATA")
    if raw and str(raw).strip():
        p = Path(str(raw).strip()).expanduser()
    else:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        p = Path(tempfile.gettempdir()) / f"llm-research-dashboard-{uid}"
    return p


def _assert_no_symlinks_under(base: Path, target: Path) -> None:
    """Ensure neither base nor any path component up to target is a symlink."""
    if base.is_symlink():
        raise OSError(f"Refusing symlink data directory: {base}")
    if target.is_relative_to(base):
        rel = target.relative_to(base)
        cur = base
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                raise OSError(f"Refusing symlink path in data dir: {cur}")
    elif target.is_symlink():
        raise OSError(f"Refusing symlink target: {target}")


def atomic_write_json(data_dir: Path, target: Path, payload: Any) -> None:
    """Atomically write JSON to target under data_dir after verifying no symlinks exist."""
    data_dir_resolved = Path(os.path.abspath(os.fspath(data_dir)))
    target_abs = Path(os.path.abspath(os.fspath(target)))
    if not target_abs.is_relative_to(data_dir_resolved):
        raise ValueError("Target path must reside inside data_dir")
    _assert_no_symlinks_under(data_dir_resolved, target_abs)
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    _assert_no_symlinks_under(data_dir_resolved, target_abs)

    serialized = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_",
        suffix=".json",
        dir=os.fspath(target_abs.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target_abs)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def workspace_hash(root_resolved: Path) -> str:
    return hashlib.sha256(os.fspath(root_resolved).encode("utf-8")).hexdigest()[:16]


def load_known_projects(data_dir: Path) -> list[dict[str, str]]:
    """Load valid registered projects from ${PLUGIN_DATA}/projects.json."""
    reg_file = data_dir / "projects.json"
    if not reg_file.exists() or reg_file.is_symlink():
        return []
    text = _read_text_bounded(reg_file)
    if text is None:
        return []
    try:
        raw = _safe_json_loads(text)
    except (ValueError, TypeError):
        return []

    items = raw.get("projects", []) if isinstance(raw, dict) else []
    if not isinstance(items, list):
        return []

    valid: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        p_raw = item.get("project_root")
        if not isinstance(p_raw, str) or not p_raw.strip():
            continue
        try:
            resolved = validate_project_root(p_raw)
        except ProjectRootError:
            continue
        key = os.fspath(resolved)
        if key in seen:
            continue
        seen.add(key)
        valid.append(
            {
                "project_root": key,
                "project_name": str(item.get("project_name") or resolved.name),
                "last_used_at": str(item.get("last_used_at") or ""),
            }
        )
    return valid


def register_project(data_dir: Path, root_resolved: Path) -> list[dict[str, str]]:
    """Atomically register root_resolved in ${PLUGIN_DATA}/projects.json and return updated list."""
    existing = load_known_projects(data_dir)
    key = os.fspath(root_resolved)
    updated = [
        {
            "project_root": key,
            "project_name": root_resolved.name,
            "last_used_at": _utc_now_iso(),
        }
    ]
    for item in existing:
        if item["project_root"] != key:
            updated.append(item)
    updated = updated[:25]
    atomic_write_json(
        data_dir,
        data_dir / "projects.json",
        {"version": 1, "projects": updated},
    )
    return updated


def resolve_workspace_root(
    *,
    project_root: str | None = None,
    mcp_roots: list[str] | None = None,
    data_dir: Path | None = None,
) -> tuple[Path | None, list[dict[str, str]]]:
    """Resolve workspace root in priority order:
    1) explicit project_root (strictly validated; raises ProjectRootError if invalid/blacklisted)
    2) MCP roots/list recorded at/after initialize (blacklisted roots skipped)
    3) ${PLUGIN_DATA}/projects.json registered workspaces
    Returns (resolved_root_or_None, known_projects).
    """
    dd = resolve_data_dir(data_dir)
    known = load_known_projects(dd)

    if project_root is not None and str(project_root).strip() != "":
        resolved = validate_project_root(project_root)
        known = register_project(dd, resolved)
        return resolved, known

    if mcp_roots:
        for candidate in mcp_roots:
            try:
                resolved = validate_project_root(candidate)
                known = register_project(dd, resolved)
                return resolved, known
            except ProjectRootError:
                continue

    if known:
        try:
            resolved = validate_project_root(known[0]["project_root"])
            return resolved, known
        except ProjectRootError:
            pass

    return None, known


# ---------------------------------------------------------------------------
# Workspace Collectors (Read-Only)
# ---------------------------------------------------------------------------


def collect_holdout_status(root_resolved: Path) -> tuple[dict[str, Any], set[str]]:
    """Read ONLY .research/holdout_access.jsonl ledger metadata. Never reads dataset files."""
    ledger_rel = ".research/holdout_access.jsonl"
    try:
        ledger_path = ensure_within_root(ledger_rel, root_resolved, allow_missing=True)
    except ProjectRootError:
        return (
            {
                "status": "LEDGER_UNSAFE",
                "ledger_path": ledger_rel,
                "entries_count": 0,
                "sealed_splits": [],
                "contaminated_hashes": [],
                "recent_entries": [],
            },
            set(),
        )

    if not ledger_path.exists():
        return (
            {
                "status": "UNINITIALIZED",
                "ledger_path": ledger_rel,
                "entries_count": 0,
                "sealed_splits": [],
                "contaminated_hashes": [],
                "recent_entries": [],
            },
            set(),
        )

    text = _read_text_bounded(ledger_path)
    if text is None:
        return (
            {
                "status": "MALFORMED_LEDGER",
                "ledger_path": ledger_rel,
                "entries_count": 0,
                "sealed_splits": [],
                "contaminated_hashes": [],
                "recent_entries": [],
            },
            set(),
        )

    entries: list[dict[str, Any]] = []
    malformed = False
    sealed_splits: set[str] = set()
    by_sha_kinds: dict[str, set[str]] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            row = _safe_json_loads(line)
        except (ValueError, TypeError):
            malformed = True
            continue
        if not isinstance(row, dict):
            malformed = True
            continue
        sha = row.get("dataset_sha256")
        rk = row.get("run_kind")
        split = str(row.get("split") or "").strip()
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.lower()):
            malformed = True
            continue
        if rk not in ALLOWED_RUN_KINDS:
            malformed = True
            continue
        sha_low = sha.lower()
        if split:
            sealed_splits.add(split)
        by_sha_kinds.setdefault(sha_low, set()).add(str(rk))
        entries.append(
            {
                "dataset_sha256_prefix": sha_low[:12],
                "split": split,
                "run_kind": rk,
                "timestamp": str(row.get("timestamp") or ""),
                "note": str(row.get("note") or "")[:120],
            }
        )

    contaminated = [
        sha[:12]
        for sha, kinds in by_sha_kinds.items()
        if (kinds & EXPLORE_RUN_KINDS) and (kinds & CONFIRMATORY_RUN_KINDS)
    ]

    if malformed:
        status = "MALFORMED_LEDGER"
    elif contaminated:
        status = "HOLDOUT_CONTAMINATION"
    else:
        status = "CLEAN"

    return (
        {
            "status": status,
            "ledger_path": ledger_rel,
            "entries_count": len(entries),
            "sealed_splits": sorted(sealed_splits),
            "contaminated_hashes": contaminated,
            "recent_entries": entries[-10:],
        },
        sealed_splits,
    )


def _walk_workspace(root_resolved: Path, sealed_splits: set[str]) -> dict[str, Any]:
    """Safely walk workspace up to MAX_WALK_DEPTH with followlinks=False."""
    files: list[dict[str, Any]] = []
    locked_holdouts: list[dict[str, Any]] = []

    for dirpath, dirnames, filenames in os.walk(root_resolved, topdown=True, followlinks=False):
        dp = Path(dirpath)
        try:
            rel_dir = dp.relative_to(root_resolved)
        except ValueError:
            dirnames[:] = []
            continue

        depth = 0 if rel_dir == Path(".") else len(rel_dir.parts)
        if depth >= MAX_WALK_DEPTH:
            dirnames[:] = []
        else:
            kept: list[str] = []
            for d in sorted(dirnames):
                if d in EXCLUDED_DIRS or is_sensitive_name(d):
                    continue
                cand = dp / d
                if cand.is_symlink():
                    continue
                try:
                    cand_res = cand.resolve()
                except OSError:
                    continue
                if not cand_res.is_relative_to(root_resolved):
                    continue
                rel_sub = cand.relative_to(root_resolved).as_posix()
                if HOLDOUT_NAME_RE.search(rel_sub):
                    # Do not descend into holdout directories
                    locked_holdouts.append({"path": rel_sub, "kind": "dir", "locked": True})
                    continue
                kept.append(d)
            dirnames[:] = kept

        if depth + 1 > MAX_WALK_DEPTH:
            continue

        for fname in sorted(filenames):
            if is_sensitive_name(fname):
                continue
            fpath = dp / fname
            if fpath.is_symlink():
                continue
            try:
                fres = fpath.resolve()
            except OSError:
                continue
            if not fres.is_relative_to(root_resolved):
                continue
            rel_file = fpath.relative_to(root_resolved).as_posix()
            if is_holdout_path(rel_file, fpath, sealed_splits):
                locked_holdouts.append({"path": rel_file, "kind": "file", "locked": True})
                continue
            files.append({"path": fpath, "rel": rel_file})

    return {"files": files, "locked_holdouts": locked_holdouts}


def _strip_wrapping_ticks(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s[0] == "`" and s[-1] == "`":
        s = s[1:-1].strip()
    return s


def parse_anomaly_log_text(text: str, source_file: str) -> list[dict[str, Any]]:
    """Parse BOTH notion_workspace_blueprint YAML blocks and [ANOMALY LOG] 7-field blocks."""
    records: list[dict[str, Any]] = []
    lines = text.splitlines()
    n = len(lines)
    i = 0

    def _parse_yaml_kv(block_lines: list[str]) -> dict[str, str]:
        meta: dict[str, str] = {}
        for ln in block_lines:
            m = re.match(r"^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.*)$", ln)
            if m:
                k = m.group(1).strip()
                v = _strip_wrapping_ticks(m.group(2))
                meta[k] = v
        return meta

    def _collect_yaml_sections(start_idx: int) -> tuple[dict[str, str], int]:
        sections: dict[str, str] = {}
        current_sec: str | None = None
        buf: list[str] = []
        j = start_idx
        while j < n:
            ln = lines[j]
            stripped = ln.strip()
            if stripped == "---" or stripped.startswith("```yaml") or ANOMALY_HEADER_RE.match(ln):
                break
            sec_m = re.match(r"^##\s+(.+?)\s*$", stripped)
            if sec_m:
                if current_sec is not None:
                    sections[current_sec] = "\n".join(buf).strip()
                current_sec = sec_m.group(1).strip()
                buf = []
            elif current_sec is not None:
                buf.append(ln)
            j += 1
        if current_sec is not None:
            sections[current_sec] = "\n".join(buf).strip()
        return sections, j

    while i < n:
        ln = lines[i]
        stripped = ln.strip()

        # Format A: [ANOMALY LOG] 7-field block
        if ANOMALY_HEADER_RE.match(ln):
            fields: dict[str, str] = {}
            j = i + 1
            while j < n:
                nxt = lines[j]
                nxt_stripped = nxt.strip()
                if not nxt_stripped:
                    if fields:
                        j += 1
                        break
                    j += 1
                    continue
                if nxt_stripped == "---" or nxt_stripped.startswith("```") or ANOMALY_HEADER_RE.match(nxt) or nxt_stripped.startswith("#"):
                    break
                fm = ANOMALY_FIELD_RE.match(nxt)
                if fm and fm.group(1) in ANOMALY_7_FIELDS:
                    fields[fm.group(1)] = _strip_wrapping_ticks(fm.group(2))
                    j += 1
                else:
                    break
            if fields:
                records.append(
                    {
                        "format": "anomaly_log_block",
                        "source_file": source_file,
                        "timestamp": fields.get("timestamp", ""),
                        "step_or_arm": fields.get("step_or_arm", ""),
                        "anomaly_type": "",
                        "severity": "",
                        "status": "已隔离" if fields.get("invalidated_outputs") else "已记录",
                        "symptom": fields.get("symptom", ""),
                        "vram_or_exit_code": fields.get("vram_or_exit_code", ""),
                        "suspected_cause": fields.get("suspected_cause", ""),
                        "action_taken": fields.get("action_taken", ""),
                        "impact": "",
                        "invalidated_outputs": fields.get("invalidated_outputs", ""),
                        "notes": "",
                    }
                )
            i = j
            continue

        # Format B1: Fenced ```yaml block
        if stripped.startswith("```yaml"):
            j = i + 1
            yaml_lines: list[str] = []
            closed = False
            while j < n:
                if lines[j].strip() == "```":
                    closed = True
                    j += 1
                    break
                yaml_lines.append(lines[j])
                j += 1
            if closed:
                meta = _parse_yaml_kv(yaml_lines)
                if any(k in meta for k in ("date", "related_exp", "anomaly_type", "severity", "status")):
                    sections, next_i = _collect_yaml_sections(j)
                    records.append(
                        {
                            "format": "yaml",
                            "source_file": source_file,
                            "timestamp": meta.get("date", meta.get("timestamp", "")),
                            "step_or_arm": meta.get("related_exp", meta.get("step_or_arm", "")),
                            "anomaly_type": meta.get("anomaly_type", ""),
                            "severity": meta.get("severity", ""),
                            "status": meta.get("status", ""),
                            "symptom": sections.get("描述", meta.get("symptom", "")),
                            "vram_or_exit_code": meta.get("vram_or_exit_code", ""),
                            "suspected_cause": meta.get("suspected_cause", ""),
                            "action_taken": sections.get("处理", meta.get("action_taken", "")),
                            "impact": sections.get("影响", ""),
                            "invalidated_outputs": meta.get("invalidated_outputs", ""),
                            "notes": sections.get("备注", ""),
                        }
                    )
                    i = next_i
                    continue

        # Format B2: Bare YAML frontmatter --- ... ---
        if stripped == "---":
            j = i + 1
            yaml_lines = []
            closed = False
            while j < n and j - i <= 30:
                if lines[j].strip() == "---":
                    closed = True
                    j += 1
                    break
                yaml_lines.append(lines[j])
                j += 1
            if closed:
                meta = _parse_yaml_kv(yaml_lines)
                if any(k in meta for k in ("date", "related_exp", "anomaly_type", "severity", "status")):
                    sections, next_i = _collect_yaml_sections(j)
                    records.append(
                        {
                            "format": "yaml",
                            "source_file": source_file,
                            "timestamp": meta.get("date", meta.get("timestamp", "")),
                            "step_or_arm": meta.get("related_exp", meta.get("step_or_arm", "")),
                            "anomaly_type": meta.get("anomaly_type", ""),
                            "severity": meta.get("severity", ""),
                            "status": meta.get("status", ""),
                            "symptom": sections.get("描述", meta.get("symptom", "")),
                            "vram_or_exit_code": meta.get("vram_or_exit_code", ""),
                            "suspected_cause": meta.get("suspected_cause", ""),
                            "action_taken": sections.get("处理", meta.get("action_taken", "")),
                            "impact": sections.get("影响", ""),
                            "invalidated_outputs": meta.get("invalidated_outputs", ""),
                            "notes": sections.get("备注", ""),
                        }
                    )
                    i = next_i
                    continue

        i += 1

    return records


def _is_precompute_manifest(rel: str) -> bool:
    low = rel.lower()
    name = Path(low).name
    if not low.endswith(".json"):
        return False
    if "precompute" in low and ("manifest" in name or "fingerprint" in name or low.startswith(".research/precompute")):
        return True
    if name.startswith("fingerprint") or name.startswith("fingerprints"):
        return True
    return False


def _stat_and_count_lines(path: Path) -> tuple[int | None, str | None, int | None]:
    """Stat file and count raw newline records without parsing JSON fields."""
    try:
        if path.is_symlink() or not path.is_file():
            return None, None, None
        st = path.stat()
        mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).replace(microsecond=0).isoformat()
        line_count: int | None = None
        if st.st_size <= MAX_FILE_BYTES:
            with path.open("rb") as f:
                line_count = sum(1 for _ in f)
        return int(st.st_size), mtime, line_count
    except OSError:
        return None, None, None


def _collect_precompute(
    root_resolved: Path,
    walked_files: list[dict[str, Any]],
    locked_holdouts: list[dict[str, Any]],
    sealed_splits: set[str],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []

    for item in walked_files:
        rel = item["rel"]
        fpath = item["path"]
        if not _is_precompute_manifest(rel):
            continue
        text = _read_text_bounded(fpath)
        if text is None:
            continue
        try:
            data = _safe_json_loads(text)
        except (ValueError, TypeError):
            continue

        raw_list: list[dict[str, Any]] = []
        if isinstance(data, list):
            raw_list = [x for x in data if isinstance(x, dict)]
        elif isinstance(data, dict):
            found_nested = False
            for k in ("entries", "shards", "arms", "artifacts", "items"):
                v = data.get(k)
                if isinstance(v, list):
                    raw_list = [x for x in v if isinstance(x, dict)]
                    found_nested = True
                    break
            if not found_nested:
                raw_list = [data]

        for idx, rec in enumerate(raw_list):
            arm = str(rec.get("arm") or rec.get("step_or_arm") or rec.get("name") or f"arm_{idx}")
            shard = str(rec.get("shard") or rec.get("shard_id") or rec.get("split") or "default")
            fp = str(
                rec.get("input_fingerprint")
                or rec.get("combined_sha256")
                or rec.get("fingerprint")
                or ""
            )
            expected_fp = rec.get("expected_fingerprint") or rec.get("current_fingerprint")
            art_raw = str(
                rec.get("artifact_path")
                or rec.get("output_path")
                or rec.get("path")
                or rec.get("file")
                or ""
            ).strip()
            explicit_status = str(rec.get("status") or "").strip().lower()
            explicit_valid = rec.get("valid")

            # Holdout zero-leak check on artifact_path / arm / shard
            combined_hint = f"{arm}/{shard}/{art_raw}"
            if HOLDOUT_NAME_RE.search(combined_hint) or (
                art_raw and is_holdout_path(art_raw, Path(art_raw), sealed_splits)
            ):
                entries.append(
                    {
                        "arm": arm,
                        "shard": shard,
                        "status": "locked",
                        "input_fingerprint": fp[:16] if fp else "",
                        "artifact_path": art_raw or "[HOLD_LOCKED]",
                        "manifest_path": rel,
                        "size_bytes": None,
                        "mtime": None,
                        "line_count": None,
                    }
                )
                continue

            size_bytes: int | None = None
            mtime: str | None = None
            line_count: int | None = None
            art_exists = False
            if art_raw:
                try:
                    # Try relative to root first, then manifest dir
                    cand = Path(art_raw)
                    if not cand.is_absolute() and not (root_resolved / cand).exists():
                        cand_local = fpath.parent / cand
                        if cand_local.exists():
                            cand = cand_local
                    art_resolved = ensure_within_root(cand, root_resolved, allow_missing=True)
                    if is_holdout_path(art_resolved.relative_to(root_resolved).as_posix(), art_resolved, sealed_splits):
                        entries.append(
                            {
                                "arm": arm,
                                "shard": shard,
                                "status": "locked",
                                "input_fingerprint": fp[:16] if fp else "",
                                "artifact_path": art_raw,
                                "manifest_path": rel,
                                "size_bytes": None,
                                "mtime": None,
                                "line_count": None,
                            }
                        )
                        continue
                    if art_resolved.is_file():
                        art_exists = True
                        size_bytes, mtime, line_count = _stat_and_count_lines(art_resolved)
                except ProjectRootError:
                    pass

            # Determine fingerprint hygiene status
            fp_mismatch = bool(expected_fp and fp and str(expected_fp) != fp)
            # Also check nested current_hashes vs hashes if provided
            if not fp_mismatch and isinstance(rec.get("hashes"), dict) and isinstance(rec.get("current_hashes"), dict):
                if rec["hashes"] != rec["current_hashes"]:
                    fp_mismatch = True

            if explicit_valid is False or explicit_status in {"invalidated", "stale", "expired", "mismatch"} or fp_mismatch:
                status = "invalidated"
            elif fp and (art_exists or not art_raw):
                status = "reusable"
            elif art_raw and not art_exists:
                status = "missing"
            else:
                status = "missing"

            entries.append(
                {
                    "arm": arm,
                    "shard": shard,
                    "status": status,
                    "input_fingerprint": fp[:16] if fp else "",
                    "artifact_path": art_raw,
                    "manifest_path": rel,
                    "size_bytes": size_bytes,
                    "mtime": mtime,
                    "line_count": line_count,
                }
            )

    # Also surface locked holdout files in the precompute matrix as locked cells (never reading them)
    for lk in locked_holdouts:
        if lk.get("kind") == "file":
            entries.append(
                {
                    "arm": "holdout_sealed",
                    "shard": Path(lk["path"]).name,
                    "status": "locked",
                    "input_fingerprint": "",
                    "artifact_path": lk["path"],
                    "manifest_path": ".research/holdout_access.jsonl",
                    "size_bytes": None,
                    "mtime": None,
                    "line_count": None,
                }
            )

    return entries


def _collect_audit_reports(data_dir: Path, root_resolved: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read cached audit reports from ${PLUGIN_DATA}/projects/<hash>/audits/ and read-only .research/audits/."""
    ws_id = workspace_hash(root_resolved)
    plugin_audits_dir = data_dir / "projects" / ws_id / "audits"
    repo_audits_dir = root_resolved / ".research" / "audits"

    reports: dict[str, Any] = {}
    timeline: list[dict[str, Any]] = []
    valid_auditors = set(AUDITORS_ORDER)

    for base_dir, source_label in ((repo_audits_dir, "workspace"), (plugin_audits_dir, "plugin_data")):
        if not base_dir.exists() or base_dir.is_symlink() or not base_dir.is_dir():
            continue
        try:
            entries = sorted(base_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for fpath in entries:
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if not fpath.name.startswith("audit_") or fpath.suffix != ".json":
                continue
            report_key = fpath.stem
            base_auditor = report_key.split("__", 1)[0]
            if base_auditor not in valid_auditors:
                continue
            text = _read_text_bounded(fpath)
            if text is None:
                continue
            try:
                data = _safe_json_loads(text)
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict):
                data.setdefault("source", source_label)
                data.setdefault("auditor", base_auditor)
                if "__" in report_key and not data.get("subcommand"):
                    data["subcommand"] = report_key.split("__", 1)[1]
                reports[report_key] = data

        hist_path = base_dir / "history.jsonl"
        if hist_path.exists() and not hist_path.is_symlink():
            htext = _read_text_bounded(hist_path)
            if htext:
                for line in htext.splitlines():
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        item = _safe_json_loads(s)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(item, dict):
                        au = str(item.get("auditor") or "")
                        sub = item.get("subcommand")
                        if au and not item.get("label"):
                            item["label"] = f"{au}:{sub}" if sub else au
                        timeline.append(item)

    if not timeline and reports:
        for report_key, rep in reports.items():
            summary = _summarize_report(report_key, rep)
            timeline.append(summary)

    timeline.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
    return reports, timeline[:50]


def _extract_report_counts(rep: dict[str, Any]) -> tuple[bool | None, int, int, int]:
    """Return (passed, returncode, violations_count, warnings_count) from wrapped or raw report."""
    rc = int(rep.get("returncode", 0 if rep.get("passed") else 1))
    inner = rep.get("report") if isinstance(rep.get("report"), dict) else rep
    passed = inner.get("passed") if isinstance(inner, dict) else None
    if passed is None and isinstance(rep.get("ok"), bool) and rc in (0, 1):
        passed = rc == 0

    v_count = 0
    w_count = 0
    if isinstance(inner, dict):
        if isinstance(inner.get("violations"), list):
            v_count = len(inner["violations"])
        elif passed is False:
            v_count = 1
        if isinstance(inner.get("warnings"), list):
            w_count = len(inner["warnings"])
        # Nested sections like audit_dataset single/splits/parallel
        for sub_key in ("single", "splits", "parallel", "holdout"):
            sub = inner.get(sub_key)
            if isinstance(sub, dict):
                if isinstance(sub.get("warnings"), list):
                    w_count += len(sub["warnings"])
                if sub.get("passed") is False and v_count == 0:
                    v_count += 1
    return passed, rc, v_count, w_count


def _summarize_report(auditor: str, rep: dict[str, Any]) -> dict[str, Any]:
    base_auditor = str(rep.get("auditor") or auditor.split("__", 1)[0])
    sub = rep.get("subcommand")
    if not sub and "__" in auditor:
        sub = auditor.split("__", 1)[1]
    label = f"{base_auditor}:{sub}" if sub else base_auditor
    passed, rc, v_count, w_count = _extract_report_counts(rep)
    if rc not in (0, 1):
        status = "error"
    elif passed is False or v_count > 0:
        status = "fail"
    elif w_count > 0:
        status = "warn"
    else:
        status = "pass"
    return {
        "timestamp": str(rep.get("timestamp") or ""),
        "auditor": base_auditor,
        "subcommand": sub,
        "label": label,
        "status": status,
        "passed": passed,
        "returncode": rc,
        "violations_count": v_count,
        "warnings_count": w_count,
    }


def _aggregate_paper_bucket(
    key: str,
    label: str,
    items: list[tuple[str, str, dict[str, Any]]],
) -> dict[str, str]:
    if not items:
        return {"key": key, "label": label, "status": "unrun", "detail": "未运行"}
    rank = {"pass": 0, "warn": 1, "fail": 2, "error": 3}
    worst_status = "pass"
    total_v = 0
    total_w = 0
    subs: list[str] = []
    for rep_key, sub, rep in items:
        s = _summarize_report(rep_key, rep)
        st = s["status"]
        if rank.get(st, 0) > rank.get(worst_status, 0):
            worst_status = st
        total_v += int(s["violations_count"])
        total_w += int(s["warnings_count"])
        subs.append(sub or rep_key)
    return {
        "key": key,
        "label": label,
        "status": worst_status,
        "detail": f"{', '.join(subs)}: 违规 {total_v} / 提醒 {total_w}",
    }


def _build_redline_grid(
    reports: dict[str, Any],
    holdout_info: dict[str, Any],
) -> list[dict[str, str]]:
    def _from_report(auditor: str, label: str, key: str) -> dict[str, str]:
        rep = reports.get(auditor)
        if not isinstance(rep, dict):
            return {"key": key, "label": label, "status": "unrun", "detail": "未运行"}
        s = _summarize_report(auditor, rep)
        st = s["status"]
        detail = f"违规 {s['violations_count']} / 提醒 {s['warnings_count']}" if st != "unrun" else "未运行"
        return {"key": key, "label": label, "status": st, "detail": detail}

    # Data isolation combines audit_dataset + holdout ledger
    ds_cell = _from_report("audit_dataset", "数据隔离", "data_isolation")
    if holdout_info["status"] == "HOLDOUT_CONTAMINATION":
        ds_cell = {"key": "data_isolation", "label": "数据隔离", "status": "fail", "detail": "HOLDOUT_CONTAMINATION"}
    elif ds_cell["status"] == "unrun" and holdout_info["status"] == "CLEAN" and holdout_info["entries_count"] > 0:
        ds_cell = {"key": "data_isolation", "label": "数据隔离", "status": "pass", "detail": "账本 CLEAN"}

    stats_cell = _from_report("audit_stats", "统计功效", "stats_power")

    # audit_paper subcommands split independently into bib_doi, figure_svg, consistency
    bib_items: list[tuple[str, str, dict[str, Any]]] = []
    fig_items: list[tuple[str, str, dict[str, Any]]] = []
    cons_items: list[tuple[str, str, dict[str, Any]]] = []

    for rep_key, rep in reports.items():
        if not isinstance(rep, dict):
            continue
        if not (rep_key == "audit_paper" or rep_key.startswith("audit_paper__") or rep.get("auditor") == "audit_paper"):
            continue
        sub = str(rep.get("subcommand") or (rep_key.split("__", 1)[1] if "__" in rep_key else ""))
        if sub == "bib-check":
            bib_items.append((rep_key, sub, rep))
        elif sub in {"svg-check", "svg-layout-check", "pdf-text-check", "fig-lint"}:
            fig_items.append((rep_key, sub, rep))
        elif sub in {"tex-sync", "consistency-sweep", "claim-hygiene"}:
            cons_items.append((rep_key, sub, rep))

    bib_cell = _aggregate_paper_bucket("bib_doi", "引用/DOI", bib_items)
    fig_cell = _aggregate_paper_bucket("figure_svg", "图字号/SVG", fig_items)
    cons_cell = _aggregate_paper_bucket("consistency", "数字一致性", cons_items)

    card_cell = _from_report("audit_paper_card", "精读卡", "paper_card")
    reb_cell = _from_report("audit_rebuttal", "Rebuttal", "rebuttal")

    return [ds_cell, stats_cell, bib_cell, fig_cell, cons_cell, card_cell, reb_cell]


STAGE_MILESTONE_DEFS: tuple[dict[str, Any], ...] = (
    {
        "stage_id": "stage_1_novelty",
        "step_id": "1_novelty",
        "name": "1 立题查新",
        "milestones": (
            {"id": "novelty_plan", "label": "立题与计划书", "artifact_hint": "*plan*.md / *proposal*.md"},
            {"id": "paper_cards", "label": "原文精读卡", "artifact_hint": "*paper_card*.md / audit_paper_card"},
            {"id": "anomaly_ready", "label": "异常与实验台账", "artifact_hint": "anomaly_log.md"},
        ),
    },
    {
        "stage_id": "stage_2_experiments",
        "step_id": "2_experiment",
        "name": "2 跑卡实验",
        "milestones": (
            {"id": "dataset_clean", "label": "数据隔离与零泄露", "artifact_hint": "*.jsonl / audit_dataset"},
            {"id": "holdout_sealed", "label": "Holdout 账本封存", "artifact_hint": ".research/holdout_access.jsonl"},
            {"id": "precompute_fp", "label": "显卡指纹预计算", "artifact_hint": "precompute manifest"},
            {"id": "stats_power", "label": "统计功效与检验", "artifact_hint": "audit_stats"},
        ),
    },
    {
        "stage_id": "stage_3_writing",
        "step_id": "3_writing",
        "name": "3 写 .tex 稿",
        "milestones": (
            {"id": "tex_manuscript", "label": "LaTeX 正文与图表", "artifact_hint": "*.tex"},
            {"id": "bib_consistency", "label": "引文/DOI/一致性", "artifact_hint": "audit_paper"},
            {"id": "claim_hygiene", "label": "声明完整无待补缺", "artifact_hint": "AUTHOR_INPUT_NEEDED / Evidence needed"},
        ),
    },
    {
        "stage_id": "stage_4_review",
        "step_id": "4_review",
        "name": "4 模拟审稿",
        "milestones": (
            {"id": "mock_review", "label": "3 路模拟审稿记录", "artifact_hint": "*mock_review*.md / *review*.md"},
            {"id": "rebuttal_pkg", "label": "互盲返修与红线对齐", "artifact_hint": "*rebuttal*.tex / audit_rebuttal"},
        ),
    },
)

TOTAL_MILESTONES = sum(len(s["milestones"]) for s in STAGE_MILESTONE_DEFS)


def _make_milestone(
    defn: dict[str, str],
    status: str,
    evidence: str,
) -> dict[str, str]:
    return {
        "id": defn["id"],
        "label": defn["label"],
        "artifact_hint": defn["artifact_hint"],
        "status": status,
        "evidence": evidence,
    }


def _milestone_from_audit(
    defn: dict[str, str],
    auditor: str,
    reports: dict[str, Any],
    *,
    fallback_files: list[str] | None = None,
    fallback_msg: str = "",
) -> dict[str, str]:
    rep = reports.get(auditor)
    if isinstance(rep, dict):
        summary = _summarize_report(auditor, rep)
        st = summary["status"]
        v = summary["violations_count"]
        w = summary["warnings_count"]
        if st == "pass":
            return _make_milestone(defn, "done", "已通过（0 违规）")
        if st == "warn":
            return _make_milestone(defn, "warn", f"{w} 项提醒待核")
        return _make_milestone(defn, "fail", f"{max(v, 1)} 项违规待修")
    if fallback_files:
        return _make_milestone(defn, "warn", fallback_msg or f"已发现产物（{fallback_files[0]}），待运行 {auditor}")
    return _make_milestone(defn, "pending", "未检测到产物")


def _build_stage_steps(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": s["step_id"],
            "step": idx + 1,
            "label": s["name"],
            "status": s["status"],
            "milestones": s["milestones"],
        }
        for idx, s in enumerate(stages)
    ]


def _detect_stages(
    walked_files: list[dict[str, Any]],
    holdout_info: dict[str, Any],
    precompute_entries: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
    reports: dict[str, Any],
    author_needed_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rels = [f["rel"] for f in walked_files]

    def _status_label(st: str) -> str:
        return {"pending": "未开始", "active": "进行中", "done": "已完成"}[st]

    # Collect per-milestone file matches without guessing
    plan_files = [
        r
        for r in rels
        if r.lower().endswith(".md")
        and (
            fnmatch.fnmatch(Path(r).name.lower(), "*plan*.md")
            or fnmatch.fnmatch(Path(r).name.lower(), "*proposal*.md")
        )
    ]
    paper_card_files = [
        r
        for r in rels
        if r.lower().endswith(".md") and fnmatch.fnmatch(Path(r).name.lower(), "*paper_card*.md")
    ]
    anomaly_files = [
        r
        for r in rels
        if r.lower().endswith(".md") and "anomaly_log" in Path(r).name.lower()
    ]
    jsonl_files = [
        r
        for r in rels
        if r.lower().endswith(".jsonl") and r != ".research/holdout_access.jsonl"
    ]
    tex_files = [
        r
        for r in rels
        if r.lower().endswith(".tex")
        and not any(kw in r.lower() for kw in ("rebuttal", "response", "redline"))
    ]
    bib_files = [
        r
        for r in rels
        if r.lower().endswith(".bib")
        and not any(kw in r.lower() for kw in ("rebuttal", "response", "redline"))
    ]
    mock_review_files = [
        r
        for r in rels
        if r.lower().endswith(".md")
        and "literature" not in Path(r).name.lower()
        and (
            fnmatch.fnmatch(Path(r).name.lower(), "*mock_review*.md")
            or fnmatch.fnmatch(Path(r).name.lower(), "*review*.md")
        )
    ]
    rebuttal_files = [
        r
        for r in rels
        if (r.lower().endswith(".tex") or r.lower().endswith(".md"))
        and any(kw in r.lower() for kw in ("rebuttal", "response-to-reviewers", "response_to_reviewers", "redline"))
    ]

    # Stage 1 milestones
    m_novelty_plan = (
        _make_milestone(STAGE_MILESTONE_DEFS[0]["milestones"][0], "done", f"检测到 {len(plan_files)} 份（{plan_files[0]}）")
        if plan_files
        else _make_milestone(STAGE_MILESTONE_DEFS[0]["milestones"][0], "pending", "未检测到产物")
    )
    m_paper_cards = _milestone_from_audit(
        STAGE_MILESTONE_DEFS[0]["milestones"][1],
        "audit_paper_card",
        reports,
        fallback_files=paper_card_files,
        fallback_msg=(
            f"已有精读卡（{paper_card_files[0]}），待运行 audit_paper_card"
            if paper_card_files
            else ""
        ),
    )
    if anomaly_files:
        unresolved = [
            a
            for a in anomalies
            if any(k in str(a.get("status") or "").lower() for k in ("未处理", "待处理", "open", "pending"))
        ]
        if unresolved:
            m_anomaly = _make_milestone(
                STAGE_MILESTONE_DEFS[0]["milestones"][2],
                "warn",
                f"{len(unresolved)} 条异常待处理（{anomaly_files[0]}）",
            )
        else:
            m_anomaly = _make_milestone(
                STAGE_MILESTONE_DEFS[0]["milestones"][2],
                "done",
                f"台账就绪（{len(anomalies)} 条记录）",
            )
    else:
        m_anomaly = _make_milestone(STAGE_MILESTONE_DEFS[0]["milestones"][2], "pending", "未检测到产物")

    # Stage 2 milestones
    m_dataset_clean = _milestone_from_audit(
        STAGE_MILESTONE_DEFS[1]["milestones"][0],
        "audit_dataset",
        reports,
        fallback_files=jsonl_files,
        fallback_msg=(
            f"检测到 {len(jsonl_files)} 份数据文件，待运行 audit_dataset"
            if jsonl_files
            else ""
        ),
    )
    h_status = holdout_info["status"]
    h_entries = int(holdout_info.get("entries_count") or 0)
    if h_status == "CLEAN" and h_entries > 0:
        m_holdout = _make_milestone(
            STAGE_MILESTONE_DEFS[1]["milestones"][1],
            "done",
            f"账本 CLEAN（{h_entries} 条封存记录）",
        )
    elif h_status == "CLEAN":
        m_holdout = _make_milestone(
            STAGE_MILESTONE_DEFS[1]["milestones"][1],
            "warn",
            "账本文件存在但暂无封存记录",
        )
    elif h_status == "UNINITIALIZED":
        m_holdout = _make_milestone(STAGE_MILESTONE_DEFS[1]["milestones"][1], "pending", "未检测到产物")
    else:
        m_holdout = _make_milestone(
            STAGE_MILESTONE_DEFS[1]["milestones"][1],
            "fail",
            f"账本异常（{h_status}）",
        )

    reusable_cnt = sum(1 for e in precompute_entries if e["status"] == "reusable")
    stale_cnt = sum(1 for e in precompute_entries if e["status"] == "invalidated")
    if stale_cnt > 0:
        m_precompute = _make_milestone(
            STAGE_MILESTONE_DEFS[1]["milestones"][2],
            "fail",
            f"{stale_cnt} 项指纹失效待重算",
        )
    elif reusable_cnt > 0 and stale_cnt == 0:
        m_precompute = _make_milestone(
            STAGE_MILESTONE_DEFS[1]["milestones"][2],
            "done",
            f"已就绪（{reusable_cnt} 项可复用，0 失效）",
        )
    else:
        m_precompute = _make_milestone(STAGE_MILESTONE_DEFS[1]["milestones"][2], "pending", "未检测到产物")

    m_stats_power = _milestone_from_audit(
        STAGE_MILESTONE_DEFS[1]["milestones"][3],
        "audit_stats",
        reports,
    )

    # Stage 3 milestones
    m_tex = (
        _make_milestone(
            STAGE_MILESTONE_DEFS[2]["milestones"][0],
            "done",
            f"检测到 {len(tex_files)} 份正文文件（{tex_files[0]}）",
        )
        if tex_files
        else _make_milestone(STAGE_MILESTONE_DEFS[2]["milestones"][0], "pending", "未检测到产物")
    )
    paper_reps = [
        (k, r)
        for k, r in reports.items()
        if (k == "audit_paper" or k.startswith("audit_paper__")) and isinstance(r, dict)
    ]
    if paper_reps:
        paper_summaries = [_summarize_report(k, r) for k, r in paper_reps]
        if any(s["status"] in {"fail", "error"} for s in paper_summaries):
            total_v = sum(s["violations_count"] for s in paper_summaries)
            m_bib = _make_milestone(
                STAGE_MILESTONE_DEFS[2]["milestones"][1],
                "fail",
                f"{max(total_v, 1)} 项违规待修",
            )
        elif any(s["status"] == "warn" for s in paper_summaries):
            total_w = sum(s["warnings_count"] for s in paper_summaries)
            m_bib = _make_milestone(
                STAGE_MILESTONE_DEFS[2]["milestones"][1],
                "warn",
                f"{total_w} 项提醒待核",
            )
        else:
            m_bib = _make_milestone(
                STAGE_MILESTONE_DEFS[2]["milestones"][1],
                "done",
                "已通过（0 违规）",
            )
    elif tex_files or bib_files:
        m_bib = _make_milestone(
            STAGE_MILESTONE_DEFS[2]["milestones"][1],
            "warn",
            "已有稿件/引文文件，待运行 audit_paper",
        )
    else:
        m_bib = _make_milestone(STAGE_MILESTONE_DEFS[2]["milestones"][1], "pending", "未检测到产物")
    if tex_files:
        if len(author_needed_items) == 0:
            m_claim = _make_milestone(
                STAGE_MILESTONE_DEFS[2]["milestones"][2],
                "done",
                "已通过（0 条待补缺声明）",
            )
        else:
            m_claim = _make_milestone(
                STAGE_MILESTONE_DEFS[2]["milestones"][2],
                "warn",
                f"{len(author_needed_items)} 条待作者补填",
            )
    else:
        m_claim = _make_milestone(STAGE_MILESTONE_DEFS[2]["milestones"][2], "pending", "未检测到产物")

    # Stage 4 milestones
    m_mock_review = (
        _make_milestone(
            STAGE_MILESTONE_DEFS[3]["milestones"][0],
            "done",
            f"检测到 {len(mock_review_files)} 份审稿记录（{mock_review_files[0]}）",
        )
        if mock_review_files
        else _make_milestone(STAGE_MILESTONE_DEFS[3]["milestones"][0], "pending", "未检测到产物")
    )
    m_rebuttal = _milestone_from_audit(
        STAGE_MILESTONE_DEFS[3]["milestones"][1],
        "audit_rebuttal",
        reports,
        fallback_files=rebuttal_files,
        fallback_msg=f"已有返修文件（{rebuttal_files[0]}），待运行 audit_rebuttal" if rebuttal_files else "",
    )

    # Stage 1: 立题查新
    s1_signals = [
        r
        for r in rels
        if (
            r.lower().endswith(".md")
            and any(
                kw in r.lower()
                for kw in ("paper_card", "reading_note", "literature", "novelty", "plan.md", "proposal")
            )
        )
    ]
    if "audit_paper_card" in reports:
        s1_signals.append("audit:audit_paper_card")
    if "audit_paper_card" in reports and _summarize_report("audit_paper_card", reports["audit_paper_card"])["status"] == "pass":
        s1_status = "done"
    elif s1_signals or plan_files or anomaly_files:
        s1_status = "active"
    else:
        s1_status = "pending"

    # Stage 2: 跑卡实验
    s2_signals: list[str] = []
    if holdout_info["entries_count"] > 0:
        s2_signals.append(holdout_info["ledger_path"])
    if precompute_entries:
        s2_signals.append(f"precompute({len(precompute_entries)})")
    if anomalies:
        s2_signals.append(f"anomaly_log({len(anomalies)})")
    for r in rels:
        rl = r.lower()
        name = Path(rl).name
        if (
            name.startswith("summary") and rl.endswith(".json")
            or name.startswith("metrics") and rl.endswith(".json")
            or name.startswith("per_item") and rl.endswith(".jsonl")
            or name.startswith("raw_generations") and rl.endswith(".jsonl")
        ):
            s2_signals.append(r)
    for au in ("audit_dataset", "audit_stats"):
        if au in reports:
            s2_signals.append(f"audit:{au}")

    ds_ok = "audit_dataset" in reports and _summarize_report("audit_dataset", reports["audit_dataset"])["status"] == "pass"
    st_ok = "audit_stats" in reports and _summarize_report("audit_stats", reports["audit_stats"])["status"] == "pass"
    if ds_ok and st_ok and holdout_info["status"] != "HOLDOUT_CONTAMINATION":
        s2_status = "done"
    elif s2_signals or any(m["status"] != "pending" for m in (m_dataset_clean, m_holdout, m_precompute, m_stats_power)):
        s2_status = "active"
    else:
        s2_status = "pending"

    # Stage 3: 写 .tex 稿
    s3_signals = [
        r
        for r in rels
        if (r.lower().endswith(".tex") or r.lower().endswith(".bib"))
        and not any(kw in r.lower() for kw in ("rebuttal", "response", "redline"))
    ]
    for k, _ in paper_reps:
        s3_signals.append(f"audit:{k}")
    if (
        s3_signals
        and paper_reps
        and all(_summarize_report(k, r)["status"] == "pass" for k, r in paper_reps)
        and len(author_needed_items) == 0
    ):
        s3_status = "done"
    elif s3_signals:
        s3_status = "active"
    else:
        s3_status = "pending"

    # Stage 4: 模拟审稿
    s4_signals = [
        r
        for r in rels
        if any(kw in r.lower() for kw in ("rebuttal", "response-to-reviewers", "response_to_reviewers", "redline", "mock_review"))
    ]
    if "audit_rebuttal" in reports:
        s4_signals.append("audit:audit_rebuttal")
    if "audit_rebuttal" in reports and _summarize_report("audit_rebuttal", reports["audit_rebuttal"])["status"] == "pass":
        s4_status = "done"
    elif s4_signals or mock_review_files:
        s4_status = "active"
    else:
        s4_status = "pending"

    stage_milestones = [
        [m_novelty_plan, m_paper_cards, m_anomaly],
        [m_dataset_clean, m_holdout, m_precompute, m_stats_power],
        [m_tex, m_bib, m_claim],
        [m_mock_review, m_rebuttal],
    ]
    stage_statuses = [s1_status, s2_status, s3_status, s4_status]
    stage_signals = [s1_signals[:20], s2_signals[:20], s3_signals[:20], s4_signals[:20]]

    return [
        {
            "id": defn["stage_id"],
            "step_id": defn["step_id"],
            "name": defn["name"],
            "status": st,
            "label": _status_label(st),
            "signals": sigs,
            "milestones": ms,
        }
        for defn, st, sigs, ms in zip(STAGE_MILESTONE_DEFS, stage_statuses, stage_signals, stage_milestones)
    ]


def _build_unbound_payload(tab: str, known_projects: list[dict[str, str]]) -> dict[str, Any]:
    stages = [
        {
            "id": defn["stage_id"],
            "step_id": defn["step_id"],
            "name": defn["name"],
            "status": "pending",
            "label": "未开始",
            "signals": [],
            "milestones": [
                _make_milestone(m, "pending", "未绑定工作区")
                for m in defn["milestones"]
            ],
        }
        for defn in STAGE_MILESTONE_DEFS
    ]
    stage_steps = _build_stage_steps(stages)
    redline_grid = [
        {"key": "data_isolation", "label": "数据隔离", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "stats_power", "label": "统计功效", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "bib_doi", "label": "引用/DOI", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "figure_svg", "label": "图字号/SVG", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "consistency", "label": "数字一致性", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "paper_card", "label": "精读卡", "status": "unrun", "detail": "未绑定工作区"},
        {"key": "rebuttal", "label": "Rebuttal", "status": "unrun", "detail": "未绑定工作区"},
    ]
    snapshot = {
        "bound": False,
        "project_root": None,
        "project_name": "未绑定工作区",
        "active_tab": tab,
        "updated_at": _utc_now_iso(),
        "message": "未绑定科研工作区，请在面板选择项目或传入 project_root",
        "known_projects": known_projects,
        "cards": {
            "stage": {
                "current_stage": "未开始",
                "current_label": "未绑定工作区",
                "label": "未开始",
                "active_count": 0,
                "done_count": 0,
                "total_stages": len(stages),
                "open_redlines": 0,
                "trend": [0, 0, 0, 0],
                "milestones_done": 0,
                "milestones_total": TOTAL_MILESTONES,
                "steps": stage_steps,
                "stages_summary": [
                    {"id": s["id"], "name": s["name"], "status": s["status"], "label": s["label"]}
                    for s in stages
                ],
            },
            "precompute": {
                "total_entries": 0,
                "reusable_count": 0,
                "invalidated_count": 0,
                "missing_count": 0,
                "locked_count": 0,
            },
            "audits": {
                "total_reports": 0,
                "passed_count": 0,
                "failed_count": 0,
                "warning_count": 0,
                "author_needed_count": 0,
                "holdout_status": "UNINITIALIZED",
            },
        },
        "matrix": {
            "precompute_arms": [],
            "redline_grid": redline_grid,
        },
        "timeline": [],
        "anomalies_count": 0,
    }
    details = {
        "stages": stages,
        "precompute_entries": [],
        "audit_reports": {},
        "author_needed_items": [],
        "anomalies": [],
        "holdout": {
            "status": "UNINITIALIZED",
            "ledger_path": ".research/holdout_access.jsonl",
            "entries_count": 0,
            "sealed_splits": [],
            "contaminated_hashes": [],
            "recent_entries": [],
        },
    }
    return {"snapshot": snapshot, "details": details}


def _trim_snapshot_under_budget(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Ensure serialized snapshot stays strictly < 64 KB."""
    encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) <= MAX_SNAPSHOT_BYTES:
        return snapshot

    trimmed = dict(snapshot)
    trimmed["matrix"] = dict(snapshot["matrix"])
    arms = list(trimmed["matrix"].get("precompute_arms", []))
    tl = list(trimmed.get("timeline", []))

    while len(json.dumps(trimmed, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        if len(arms) > 20:
            arms = arms[: len(arms) // 2]
            trimmed["matrix"]["precompute_arms"] = arms
        elif len(tl) > 10:
            tl = tl[: len(tl) // 2]
            trimmed["timeline"] = tl
        elif arms:
            arms = arms[:-1]
            trimmed["matrix"]["precompute_arms"] = arms
        elif tl:
            tl = tl[:-1]
            trimmed["timeline"] = tl
        else:
            break
    return trimmed


def collect_dashboard_data(
    *,
    project_root: str | None = None,
    tab: str | None = None,
    mcp_roots: list[str] | None = None,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Collect read-only workspace snapshot and details for the dashboard."""
    active_tab = tab if tab in VALID_TABS else "overview"
    dd = resolve_data_dir(data_dir)
    root_resolved, known_projects = resolve_workspace_root(
        project_root=project_root,
        mcp_roots=mcp_roots,
        data_dir=dd,
    )
    if root_resolved is None:
        return _build_unbound_payload(active_tab, known_projects)

    holdout_info, sealed_splits = collect_holdout_status(root_resolved)
    walked = _walk_workspace(root_resolved, sealed_splits)
    walked_files = walked["files"]
    locked_holdouts = walked["locked_holdouts"]

    # Collect anomalies from *anomaly_log*.md files
    anomalies: list[dict[str, Any]] = []
    author_needed_items: list[dict[str, Any]] = []
    for item in walked_files:
        rel = item["rel"]
        fpath = item["path"]
        low = rel.lower()
        name_low = fpath.name.lower()
        is_anomaly_file = "anomaly_log" in name_low and name_low.endswith(".md")
        is_draft_doc = low.endswith(".md") or low.endswith(".tex")
        if not (is_anomaly_file or is_draft_doc):
            continue
        text = _read_text_bounded(fpath)
        if text is None:
            continue
        if is_anomaly_file:
            anomalies.extend(parse_anomaly_log_text(text, rel))
        if is_draft_doc:
            for lineno, line in enumerate(text.splitlines(), start=1):
                for m in AUTHOR_NEEDED_RE.finditer(line):
                    token = m.group(0).strip()
                    kind = "Evidence needed" if "evidence needed" in token.lower() else "AUTHOR_INPUT_NEEDED"
                    author_needed_items.append(
                        {
                            "file": rel,
                            "line": lineno,
                            "kind": kind,
                            "snippet": token[:160],
                        }
                    )

    precompute_entries = _collect_precompute(root_resolved, walked_files, locked_holdouts, sealed_splits)
    reports, timeline = _collect_audit_reports(dd, root_resolved)
    stages = _detect_stages(
        walked_files,
        holdout_info,
        precompute_entries,
        anomalies,
        reports,
        author_needed_items,
    )
    redline_grid = _build_redline_grid(reports, holdout_info)

    active_stages = [s for s in stages if s["status"] == "active"]
    done_stages = [s for s in stages if s["status"] == "done"]
    if active_stages:
        current_stage = active_stages[-1]["name"]
        current_label = "进行中"
        stage_label = current_stage
    elif done_stages:
        current_stage = done_stages[-1]["name"]
        current_label = "已完成" if len(done_stages) == len(stages) else "部分完成"
        stage_label = current_stage
    else:
        current_stage = stages[0]["name"]
        current_label = "未开始"
        stage_label = "未开始"

    stage_steps = _build_stage_steps(stages)
    open_redlines = sum(1 for cell in redline_grid if cell["status"] in {"fail", "error"})
    milestones_done = sum(
        1 for s in stages for m in s["milestones"] if m["status"] == "done"
    )
    trend = [
        sum(1 for m in s["milestones"] if m["status"] == "done")
        for s in stages
    ]

    reusable_cnt = sum(1 for e in precompute_entries if e["status"] == "reusable")
    invalidated_cnt = sum(1 for e in precompute_entries if e["status"] == "invalidated")
    missing_cnt = sum(1 for e in precompute_entries if e["status"] == "missing")
    locked_cnt = sum(1 for e in precompute_entries if e["status"] == "locked")

    summaries = [_summarize_report(au, rep) for au, rep in reports.items()]
    passed_cnt = sum(1 for s in summaries if s["status"] == "pass")
    failed_cnt = sum(1 for s in summaries if s["status"] in {"fail", "error"})
    warning_cnt = sum(s["warnings_count"] for s in summaries)

    snapshot = {
        "bound": True,
        "project_root": os.fspath(root_resolved),
        "project_name": root_resolved.name,
        "active_tab": active_tab,
        "updated_at": _utc_now_iso(),
        "message": f"已连接科研工作区 {root_resolved.name}",
        "known_projects": known_projects,
        "cards": {
            "stage": {
                "current_stage": current_stage,
                "current_label": current_label,
                "label": stage_label,
                "active_count": len(active_stages),
                "done_count": len(done_stages),
                "total_stages": len(stages),
                "open_redlines": open_redlines,
                "trend": trend,
                "milestones_done": milestones_done,
                "milestones_total": TOTAL_MILESTONES,
                "steps": stage_steps,
                "stages_summary": [
                    {"id": s["id"], "name": s["name"], "status": s["status"], "label": s["label"]}
                    for s in stages
                ],
            },
            "precompute": {
                "total_entries": len(precompute_entries),
                "reusable_count": reusable_cnt,
                "invalidated_count": invalidated_cnt,
                "missing_count": missing_cnt,
                "locked_count": locked_cnt,
            },
            "audits": {
                "total_reports": len(reports),
                "passed_count": passed_cnt,
                "failed_count": failed_cnt,
                "warning_count": warning_cnt,
                "author_needed_count": len(author_needed_items),
                "holdout_status": holdout_info["status"],
            },
        },
        "matrix": {
            "precompute_arms": [
                {
                    "arm": e["arm"],
                    "shard": e["shard"],
                    "status": e["status"],
                    "input_fingerprint": e["input_fingerprint"],
                    "line_count": e["line_count"],
                    "size_bytes": e["size_bytes"],
                }
                for e in precompute_entries[:80]
            ],
            "redline_grid": redline_grid,
        },
        "timeline": timeline[:30],
        "anomalies_count": len(anomalies),
    }
    snapshot = _trim_snapshot_under_budget(snapshot)

    details = {
        "stages": stages,
        "precompute_entries": precompute_entries,
        "audit_reports": reports,
        "author_needed_items": author_needed_items,
        "anomalies": anomalies,
        "holdout": holdout_info,
    }
    return {"snapshot": snapshot, "details": details}


def format_dashboard_summary_lines(snapshot: dict[str, Any]) -> str:
    """Format compact 3-line plain-Chinese summary for LLM context."""
    if not snapshot.get("bound"):
        return (
            "工作区状态：未绑定科研工作区（未扫描主目录或插件目录）。\n"
            "预计算与盲测：暂无数据（请先在右侧看板选择项目目录或传入 project_root）。\n"
            "红线体检：尚未执行本地 CPU 体检。"
        )
    st = snapshot["cards"]["stage"]
    pc = snapshot["cards"]["precompute"]
    au = snapshot["cards"]["audits"]
    line1 = (
        f"工作区：{snapshot['project_name']}｜当前阶段：{st['current_stage']}"
        f"（{st['current_label']}，阶段 {st['done_count']}/{st['total_stages']}，"
        f"里程碑 {st['milestones_done']}/{st['milestones_total']}）"
    )
    line2 = (
        f"显卡预计算：可复用 {pc['reusable_count']} 项 / 已失效 {pc['invalidated_count']} 项 / 封存锁定 {pc['locked_count']} 项"
        f"｜Holdout 账本：{au['holdout_status']}"
    )
    line3 = (
        f"红线体检：通过 {au['passed_count']} 份 / 违规失败 {au['failed_count']} 份 / 提醒 {au['warning_count']} 条"
        f"｜待补人工项：{au['author_needed_count']} 条｜异常记录：{snapshot['anomalies_count']} 条"
    )
    return f"{line1}\n{line2}\n{line3}"
