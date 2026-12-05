#!/usr/bin/env python3
"""Update checker and safe one-click updater for the llm-research plugin."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

DEFAULT_BRANCH = "main"
DEFAULT_CHECK_INTERVAL_SEC = 3600
DEFAULT_DEBOUNCE_SEC = 300
NETWORK_TIMEOUT_SEC = 8
CLONE_TIMEOUT_SEC = 60
ARCHIVE_TIMEOUT_SEC = 30
VALIDATE_TIMEOUT_SEC = 30
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_FILES = 5000
ARCHIVE_CHUNK_SIZE = 65536
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
SCP_SSH_RE = re.compile(r"^git@([^:]+):(.+)$")
GITHUB_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
REQUIRED_MANIFEST_FILES = (
    "plugin.json",
    "hooks.json",
    "scripts/install.sh",
    "scripts/ensure_global_rules.py",
    "scripts/update_plugin.py",
    "global-rules/epistemic-discipline.md",
)


def resolve_gemini_home(gemini_home: Path | str | None = None) -> Path:
    """Resolve GEMINI_HOME without resolving symlinks."""
    if gemini_home is not None:
        return Path(gemini_home)
    env_home = os.environ.get("GEMINI_HOME")
    if env_home:
        return Path(env_home)
    return Path.home() / ".gemini"


def resolve_plugin_root(plugin_root: Path | str | None = None) -> Path:
    """Resolve active plugin root while preserving symlink identity."""
    if plugin_root is not None:
        return Path(plugin_root)
    return Path(os.path.abspath(__file__)).parent.parent


def resolve_target_plugin_dst(gemini_home: Path | str | None = None) -> Path:
    """Return the standard installed plugin destination under GEMINI_HOME."""
    return resolve_gemini_home(gemini_home) / "config" / "plugins" / "llm-research"


def resolve_cache_dir(gemini_home: Path | str | None = None) -> Path:
    """Resolve the persistent cache directory for update state and metadata."""
    override = os.environ.get("LLM_RESEARCH_CACHE_DIR")
    if override:
        return Path(override)
    return resolve_gemini_home(gemini_home) / "cache" / "llm-research"


def resolve_state_file(
    state_file: Path | str | None = None,
    gemini_home: Path | str | None = None,
) -> Path:
    """Resolve the update-state.json path."""
    if state_file is not None:
        return Path(state_file)
    override = os.environ.get("LLM_RESEARCH_UPDATE_STATE_FILE")
    if override:
        return Path(override)
    return resolve_cache_dir(gemini_home) / "update-state.json"


def _parse_int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def is_update_check_disabled() -> bool:
    """Return True when background update checks are explicitly disabled."""
    return os.environ.get("LLM_RESEARCH_UPDATE_CHECK", "").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }


def is_valid_sha(value: Any) -> bool:
    """Check whether value is a 40-character hexadecimal git commit SHA."""
    return normalize_sha(value) is not None


def normalize_sha(value: Any) -> str | None:
    """Return lowercased 40-char SHA if valid, else None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if SHA_RE.fullmatch(cleaned) else None


def normalize_repo_url(raw_url: str | None) -> str:
    """Normalize SSH/SCP git remotes to HTTPS while preserving local/file URLs."""
    if not raw_url:
        return ""
    url = raw_url.strip()
    if not url:
        return ""

    scp_match = SCP_SSH_RE.match(url)
    if scp_match:
        host = scp_match.group(1).strip()
        repo_path = scp_match.group(2).lstrip("/")
        return f"https://{host}/{repo_path}".rstrip("/")

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "ssh":
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        repo_path = parsed.path.lstrip("/")
        return f"https://{host}/{repo_path}".rstrip("/")

    if parsed.scheme in ("http", "https"):
        return url.rstrip("/")

    return url


def _has_control_or_null(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_repo_url(raw_url: str | None) -> str:
    """Validate and normalize a repository URL, blocking option injection and unsafe schemes."""
    if not isinstance(raw_url, str):
        raise ValueError("Repository URL must be a string")
    raw = raw_url.strip()
    if not raw or raw.startswith("-") or _has_control_or_null(raw):
        raise ValueError(f"Unsafe repository URL rejected: {raw_url!r}")

    normalized = normalize_repo_url(raw)
    if not normalized or normalized.startswith("-") or _has_control_or_null(normalized):
        raise ValueError(f"Unsafe repository URL rejected: {raw_url!r}")

    parsed = urllib.parse.urlparse(normalized)
    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        if not parsed.netloc or parsed.netloc.startswith("-") or any(ch.isspace() for ch in normalized):
            raise ValueError(f"Invalid HTTP(S) repository URL: {raw_url!r}")
        return normalized
    if scheme == "file":
        if not parsed.path or parsed.path.startswith("-"):
            raise ValueError(f"Invalid file:// repository URL: {raw_url!r}")
        return normalized
    if scheme == "":
        first_seg = normalized.split("/", 1)[0]
        if "::" in normalized or ":" in first_seg or not Path(normalized).exists():
            raise ValueError(f"Invalid or nonexistent local repository path: {raw_url!r}")
        return normalized

    raise ValueError(f"Unsupported repository URL scheme: {parsed.scheme!r}")


def validate_branch(branch: str | None) -> str:
    """Validate a git branch name, rejecting option injection and dangerous ref sequences."""
    if not isinstance(branch, str):
        raise ValueError("Branch name must be a string")
    cleaned = branch.strip()
    if (
        not cleaned
        or cleaned == "@"
        or cleaned.startswith(("-", "/"))
        or cleaned.endswith(("/", ".", ".lock"))
        or ".." in cleaned
        or "@{" in cleaned
        or "//" in cleaned
        or "/." in cleaned
        or _has_control_or_null(cleaned)
        or not BRANCH_RE.fullmatch(cleaned)
    ):
        raise ValueError(f"Unsafe branch name rejected: {branch!r}")
    return cleaned


def extract_github_owner_repo(repo_url: str) -> tuple[str, str] | None:
    """Extract (owner, repo) from a github.com HTTPS/HTTP/SSH URL, else None."""
    normalized = normalize_repo_url(repo_url)
    if not normalized:
        return None
    parsed = urllib.parse.urlparse(normalized)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() != "github.com":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return None
    owner = parts[0]
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    if not owner or not repo:
        return None
    if not (GITHUB_SLUG_RE.fullmatch(owner) and GITHUB_SLUG_RE.fullmatch(repo)):
        return None
    return owner, repo


def read_json_file(path: Path) -> dict[str, Any]:
    """Read a JSON object from path; return {} if missing or invalid."""
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Write a JSON object atomically via a same-directory temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _acquire_nonblocking_lock(lock_path: Path) -> Iterator[bool]:
    """Try acquiring a non-blocking exclusive advisory file lock."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    acquired = False
    try:
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except OSError:
                acquired = False
        else:  # pragma: no cover - non-POSIX fallback
            acquired = True
        yield acquired
    finally:
        if acquired and fcntl is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            fh.close()


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run_git(
    repo_dir: Path,
    args: list[str],
    timeout: int = NETWORK_TIMEOUT_SEC,
) -> subprocess.CompletedProcess[str] | None:
    """Run a git command in repo_dir; return None if git is unavailable or times out."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


def get_git_head_commit(plugin_root: Path) -> str | None:
    """Read HEAD commit SHA if plugin_root is a git repository."""
    if not (plugin_root / ".git").exists():
        return None
    proc = run_git(plugin_root, ["rev-parse", "HEAD"], timeout=5)
    if proc is None or proc.returncode != 0:
        return None
    return normalize_sha(proc.stdout)


def get_git_origin_url(plugin_root: Path) -> str:
    """Read and normalize git origin URL if plugin_root is a git repository."""
    if not (plugin_root / ".git").exists():
        return ""
    proc = run_git(plugin_root, ["remote", "get-url", "origin"], timeout=5)
    if proc is None or proc.returncode != 0:
        return ""
    return normalize_repo_url(proc.stdout)


def is_git_dirty(repo_dir: Path) -> bool:
    """Return True if repo_dir has modified or untracked files in git."""
    if not (repo_dir / ".git").exists():
        return False
    proc = run_git(repo_dir, ["status", "--porcelain"], timeout=5)
    return proc is not None and proc.returncode == 0 and bool(proc.stdout.strip())


def is_commit_ancestor(plugin_root: Path, candidate_commit: str) -> bool:
    """Return True if candidate_commit is already an ancestor of local git HEAD."""
    if not (plugin_root / ".git").exists() or not is_valid_sha(candidate_commit):
        return False
    proc = run_git(plugin_root, ["merge-base", "--is-ancestor", candidate_commit, "HEAD"], timeout=5)
    return proc is not None and proc.returncode == 0


def build_install_meta(
    source_root: Path,
    plugin_dst: Path,
    *,
    commit: str | None = None,
    repo_url: str | None = None,
    branch: str = DEFAULT_BRANCH,
) -> dict[str, Any]:
    """Collect installation metadata for plugin_dst."""
    manifest = read_json_file(source_root / "plugin.json")
    if not manifest and plugin_dst != source_root:
        manifest = read_json_file(plugin_dst / "plugin.json")

    resolved_commit = (
        normalize_sha(commit)
        or normalize_sha(os.environ.get("LLM_RESEARCH_INSTALL_COMMIT"))
        or get_git_head_commit(source_root)
    )
    raw_repo = (
        repo_url
        or os.environ.get("LLM_RESEARCH_REPO_URL")
        or get_git_origin_url(source_root)
        or str(manifest.get("repository") or "")
    )
    resolved_repo = validate_repo_url(raw_repo) if str(raw_repo).strip() else ""
    resolved_branch = validate_branch(
        branch or os.environ.get("LLM_RESEARCH_BRANCH") or DEFAULT_BRANCH
    )

    if plugin_dst.is_symlink():
        install_mode = "symlink"
    elif (plugin_dst / ".git").exists():
        install_mode = "git"
    else:
        install_mode = "rsync"

    return {
        "schema_version": 1,
        "installed_commit": resolved_commit,
        "installed_version": str(manifest.get("version") or "unknown"),
        "repo_url": resolved_repo,
        "branch": resolved_branch,
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "install_mode": install_mode,
        "plugin_dst": str(plugin_dst),
    }


def write_install_meta(
    source_root: Path,
    plugin_dst: Path,
    gemini_home: Path | str | None = None,
    *,
    commit: str | None = None,
    repo_url: str | None = None,
    branch: str = DEFAULT_BRANCH,
) -> dict[str, Any]:
    """Write installation metadata to cache and (for rsync installs) plugin_dst."""
    meta = build_install_meta(
        source_root,
        plugin_dst,
        commit=commit,
        repo_url=repo_url,
        branch=branch,
    )
    cache_meta_path = resolve_cache_dir(gemini_home) / "install-meta.json"
    write_json_atomic(cache_meta_path, meta)

    # Only write inside plugin_dst for non-symlink, non-git installs so dev checkouts stay clean.
    if not plugin_dst.is_symlink() and not (plugin_dst / ".git").exists() and plugin_dst.is_dir():
        write_json_atomic(plugin_dst / ".install-meta.json", meta)

    return meta


def read_install_info(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
) -> dict[str, Any]:
    """Read effective install metadata combining plugin.json, .git, and .install-meta.json."""
    manifest = read_json_file(plugin_root / "plugin.json")
    local_meta = read_json_file(plugin_root / ".install-meta.json")
    cache_meta = read_json_file(resolve_cache_dir(gemini_home) / "install-meta.json")

    meta: dict[str, Any] = {}
    if cache_meta and (
        not cache_meta.get("plugin_dst")
        or os.path.abspath(str(cache_meta.get("plugin_dst"))) == os.path.abspath(str(plugin_root))
    ):
        meta.update(cache_meta)
    meta.update(local_meta)

    git_commit = get_git_head_commit(plugin_root)
    git_repo = get_git_origin_url(plugin_root)

    if plugin_root.is_symlink():
        install_mode = "symlink"
    elif (plugin_root / ".git").exists():
        install_mode = "git"
    else:
        install_mode = str(meta.get("install_mode") or "rsync")

    raw_repo = (
        git_repo
        or str(meta.get("repo_url") or "")
        or str(manifest.get("repository") or "")
    )
    validated_repo = validate_repo_url(raw_repo) if raw_repo.strip() else ""
    validated_branch = validate_branch(str(meta.get("branch") or DEFAULT_BRANCH))

    return {
        "installed_commit": git_commit or normalize_sha(meta.get("installed_commit")),
        "installed_version": str(manifest.get("version") or meta.get("installed_version") or "unknown"),
        "repo_url": validated_repo,
        "branch": validated_branch,
        "install_mode": install_mode,
        "installed_at": meta.get("installed_at"),
    }


def fetch_remote_commit_via_git(
    repo_url: str,
    branch: str = DEFAULT_BRANCH,
    timeout: int = NETWORK_TIMEOUT_SEC,
) -> str:
    """Resolve remote branch HEAD SHA using git ls-remote."""
    safe_url = validate_repo_url(repo_url)
    safe_branch = validate_branch(branch)
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--", safe_url, f"refs/heads/{safe_branch}"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        raise RuntimeError(f"git ls-remote failed: {exc}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"git ls-remote error: {detail}")

    pattern = re.compile(rf"^([0-9a-fA-F]{{40}})\s+refs/heads/{re.escape(safe_branch)}$")
    for line in proc.stdout.splitlines():
        match = pattern.match(line.strip())
        if match:
            return match.group(1).lower()

    raise RuntimeError(f"No refs/heads/{safe_branch} commit found in git ls-remote output")


def fetch_remote_commit_via_github_api(
    repo_url: str,
    branch: str = DEFAULT_BRANCH,
    timeout: int = NETWORK_TIMEOUT_SEC,
) -> str:
    """Resolve remote branch HEAD SHA via GitHub REST API."""
    safe_url = validate_repo_url(repo_url)
    safe_branch = validate_branch(branch)
    slug = extract_github_owner_repo(safe_url)
    if slug is None:
        raise RuntimeError("GitHub REST fallback unavailable for non-GitHub URL")
    owner, repo = slug
    api_url = f"https://api.github.com/repos/{owner}/{repo}/commits/{urllib.parse.quote(safe_branch)}"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "llm-research-updater",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"GitHub API request failed: {exc}") from exc

    sha = normalize_sha(data.get("sha") if isinstance(data, dict) else None)
    if not sha:
        raise RuntimeError("GitHub API response did not contain a valid 40-char sha")
    return sha


def fetch_remote_main_commit(
    repo_url: str,
    branch: str = DEFAULT_BRANCH,
    timeout: int = NETWORK_TIMEOUT_SEC,
) -> str:
    """Fetch remote branch SHA, preferring git ls-remote and falling back to GitHub API."""
    safe_url = validate_repo_url(repo_url)
    safe_branch = validate_branch(branch)
    try:
        return fetch_remote_commit_via_git(safe_url, branch=safe_branch, timeout=timeout)
    except RuntimeError as git_err:
        if extract_github_owner_repo(safe_url) is None:
            raise
        try:
            return fetch_remote_commit_via_github_api(safe_url, branch=safe_branch, timeout=timeout)
        except RuntimeError as api_err:
            raise RuntimeError(f"{git_err}; {api_err}") from api_err


def is_update_available(
    plugin_root: Path,
    state: dict[str, Any],
    install_info: dict[str, Any],
    *,
    respect_dismissed: bool = True,
) -> bool:
    """Return True if cached remote_commit represents an actionable newer commit."""
    remote_commit = normalize_sha(state.get("remote_commit"))
    if not remote_commit:
        return False

    installed_commit = normalize_sha(install_info.get("installed_commit"))
    if installed_commit and remote_commit == installed_commit:
        return False

    if (plugin_root / ".git").exists() and is_commit_ancestor(plugin_root, remote_commit):
        return False

    if respect_dismissed:
        dismissed_commit = normalize_sha(state.get("dismissed_commit"))
        if dismissed_commit and dismissed_commit == remote_commit:
            return False

    return True


def should_spawn_background_check(
    state: dict[str, Any],
    now: float | None = None,
    interval: int | None = None,
    debounce: int | None = None,
) -> bool:
    """Return True if interval and debounce windows permit a new background check."""
    ts = time.time() if now is None else now
    eff_interval = (
        interval
        if interval is not None
        else _parse_int_env("LLM_RESEARCH_UPDATE_INTERVAL", DEFAULT_CHECK_INTERVAL_SEC, 0)
    )
    eff_debounce = (
        debounce
        if debounce is not None
        else _parse_int_env("LLM_RESEARCH_UPDATE_DEBOUNCE", DEFAULT_DEBOUNCE_SEC, 0)
    )

    last_attempt = float(state.get("last_attempt_at") or 0.0)
    if last_attempt > 0 and (ts - last_attempt) < eff_debounce:
        return False

    last_success = float(state.get("remote_checked_at") or 0.0)
    if last_success > 0 and (ts - last_success) < eff_interval:
        return False

    return True


def get_pending_update_notice(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
) -> str | None:
    """Build a concise SessionStart update prompt if a non-dismissed update exists."""
    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    state = read_json_file(resolved_state)
    install_info = read_install_info(plugin_root, resolved_home)

    if not is_update_available(plugin_root, state, install_info, respect_dismissed=True):
        return None

    remote_commit = normalize_sha(state.get("remote_commit"))
    assert remote_commit is not None
    installed_commit = normalize_sha(install_info.get("installed_commit"))
    cur_short = installed_commit[:7] if installed_commit else "unknown"
    remote_short = remote_commit[:7]
    version = install_info.get("installed_version") or "unknown"
    script_quoted = shlex.quote(str(plugin_root / "scripts" / "update_plugin.py"))

    return (
        f"[llm-research] 检测到远端 main 新提交（当前 v{version} @ {cur_short} -> 远端 {remote_short}）。"
        f"请先向用户提示并征得确认后再执行一键更新：python3 {script_quoted} --apply ；"
        f"如需忽略此版本提示请执行：python3 {script_quoted} --dismiss （绝不静默覆盖）。"
    )


def maybe_spawn_background_check(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
    now: float | None = None,
) -> bool:
    """Asynchronously trigger a debounced, locked background check from SessionStart."""
    if is_update_check_disabled():
        return False

    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    cache_dir = resolve_cache_dir(resolved_home)
    ts = time.time() if now is None else now

    with _acquire_nonblocking_lock(cache_dir / "update-check.lock") as acquired:
        if not acquired:
            return False

        state = read_json_file(resolved_state)
        if not should_spawn_background_check(state, now=ts):
            return False

        update_script = plugin_root / "scripts" / "update_plugin.py"
        if not update_script.is_file():
            return False

        # Stamp last_attempt_at before spawning so concurrent SessionStart calls debounce cleanly.
        stamped = dict(state)
        stamped.setdefault("schema_version", 1)
        stamped["last_attempt_at"] = ts
        write_json_atomic(resolved_state, stamped)

    cmd = [
        sys.executable,
        str(update_script),
        "--background",
        "--plugin-root",
        str(plugin_root),
        "--gemini-home",
        str(resolved_home),
        "--state-file",
        str(resolved_state),
    ]
    subprocess.Popen(
        cmd,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    return True


def check_for_updates(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
    branch: str | None = None,
    *,
    use_lock: bool = True,
) -> dict[str, Any]:
    """Fetch remote main SHA and persist updated cache state."""
    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    cache_dir = resolve_cache_dir(resolved_home)

    try:
        install_info = read_install_info(plugin_root, resolved_home)
        repo_url = validate_repo_url(install_info["repo_url"])
        eff_branch = validate_branch(branch or install_info["branch"] or DEFAULT_BRANCH)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    def _run_check() -> dict[str, Any]:
        now = time.time()
        state = read_json_file(resolved_state)
        new_state = {
            "schema_version": 1,
            "repo_url": repo_url,
            "branch": eff_branch,
            "remote_commit": normalize_sha(state.get("remote_commit")),
            "remote_checked_at": state.get("remote_checked_at"),
            "last_attempt_at": now,
            "last_error": None,
            "dismissed_commit": normalize_sha(state.get("dismissed_commit")),
        }
        try:
            remote_sha = fetch_remote_main_commit(repo_url, branch=eff_branch)
            new_state["remote_commit"] = remote_sha
            new_state["remote_checked_at"] = now
            new_state["last_error"] = None
            write_json_atomic(resolved_state, new_state)
            return {
                "ok": True,
                "repo_url": repo_url,
                "branch": eff_branch,
                "installed_commit": install_info["installed_commit"],
                "remote_commit": remote_sha,
                "update_available": is_update_available(
                    plugin_root, new_state, install_info, respect_dismissed=True
                ),
            }
        except Exception as exc:
            new_state["last_error"] = str(exc)[:500]
            write_json_atomic(resolved_state, new_state)
            return {
                "ok": False,
                "repo_url": repo_url,
                "branch": eff_branch,
                "installed_commit": install_info["installed_commit"],
                "remote_commit": new_state["remote_commit"],
                "error": new_state["last_error"],
            }

    if not use_lock:
        return _run_check()

    with _acquire_nonblocking_lock(cache_dir / "update-check.lock") as acquired:
        if not acquired:
            return {"ok": True, "skipped": "locked"}
        return _run_check()


def _validate_zip_member(member: zipfile.ZipInfo, extract_root: Path) -> tuple[Path, int, bool]:
    """Validate ZipInfo safety (path traversal, Windows drives, symlinks, special modes)."""
    name = member.filename
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or PureWindowsPath(name).drive
        or WINDOWS_DRIVE_RE.match(name)
        or ".." in name.split("/")
    ):
        raise RuntimeError(f"Unsafe path in archive: {name!r}")

    mode = member.external_attr >> 16
    ftype = stat.S_IFMT(mode)
    if stat.S_ISLNK(mode):
        raise RuntimeError(f"Unsafe symlink entry in archive: {name!r}")
    if ftype not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise RuntimeError(f"Unsafe file type in archive: {name!r} (mode={oct(mode)})")

    member_path = (extract_root / name).resolve()
    if member_path != extract_root and extract_root not in member_path.parents:
        raise RuntimeError(f"Unsafe path escaping extract root in archive: {name!r}")

    is_dir = member.is_dir() or ftype == stat.S_IFDIR or name.endswith("/")
    return member_path, mode, is_dir


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    """Safely extract a GitHub archive zip with symlink, path, count, and size protections."""
    extract_root = extract_dir.resolve()
    total_uncompressed = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = zf.infolist()
        if len(members) > MAX_ARCHIVE_FILES:
            raise RuntimeError(
                f"Archive exceeds maximum entry count ({len(members)} > {MAX_ARCHIVE_FILES})"
            )

        for member in members:
            member_path, mode, is_dir = _validate_zip_member(member, extract_root)
            if member.file_size < 0 or total_uncompressed + member.file_size > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise RuntimeError(
                    f"Archive exceeds maximum uncompressed size ({MAX_ARCHIVE_UNCOMPRESSED_BYTES} bytes)"
                )
            if is_dir:
                member_path.mkdir(parents=True, exist_ok=True)
                continue

            member_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, member_path.open("wb") as dst:
                while True:
                    chunk = src.read(ARCHIVE_CHUNK_SIZE)
                    if not chunk:
                        break
                    total_uncompressed += len(chunk)
                    if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                        raise RuntimeError(
                            f"Archive exceeds maximum uncompressed size ({MAX_ARCHIVE_UNCOMPRESSED_BYTES} bytes)"
                        )
                    dst.write(chunk)

            if (mode & 0o111) != 0 or member.filename.endswith(".sh"):
                os.chmod(member_path, 0o755)
            else:
                os.chmod(member_path, 0o644)

    subdirs = [p for p in extract_root.iterdir() if p.is_dir()]
    if len(subdirs) == 1:
        return subdirs[0]
    return extract_root


def _download_archive_bounded(archive_url: str, zip_path: Path) -> None:
    """Download a remote zip archive enforcing size limits."""
    req = urllib.request.Request(archive_url, headers={"User-Agent": "llm-research-updater"})
    with urllib.request.urlopen(req, timeout=ARCHIVE_TIMEOUT_SEC) as resp:
        headers = getattr(resp, "headers", None)
        content_len = headers.get("Content-Length") if headers is not None else None
        if content_len:
            with contextlib.suppress(ValueError):
                if int(content_len) > MAX_ARCHIVE_BYTES:
                    raise RuntimeError(
                        f"Archive Content-Length exceeds limit ({content_len} > {MAX_ARCHIVE_BYTES})"
                    )
        total = 0
        with zip_path.open("wb") as out:
            while True:
                chunk = resp.read(ARCHIVE_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise RuntimeError(
                        f"Archive download exceeds maximum size ({MAX_ARCHIVE_BYTES} bytes)"
                    )
                out.write(chunk)


def fetch_staging_repo(
    repo_url: str,
    branch: str,
    tmp_dir: Path,
) -> tuple[Path, str | None]:
    """Fetch remote branch into a temporary staging directory and return (staging_dir, commit)."""
    safe_url = validate_repo_url(repo_url)
    safe_branch = validate_branch(branch)

    staging = tmp_dir / "repo"
    git_err_detail = ""
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", safe_branch, "--", safe_url, str(staging)],
            capture_output=True,
            text=True,
            timeout=CLONE_TIMEOUT_SEC,
            env=_git_env(),
        )
        if proc.returncode == 0 and staging.is_dir():
            return staging, get_git_head_commit(staging)
        git_err_detail = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        git_err_detail = str(exc)

    shutil.rmtree(staging, ignore_errors=True)

    slug = extract_github_owner_repo(safe_url)
    if slug is None:
        raise RuntimeError(f"git clone failed: {git_err_detail}")

    owner, repo = slug
    archive_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{urllib.parse.quote(safe_branch)}.zip"
    zip_path = tmp_dir / "archive.zip"
    extract_dir = tmp_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        _download_archive_bounded(archive_url, zip_path)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
        raise RuntimeError(f"git clone failed ({git_err_detail}); archive download failed ({exc})") from exc

    extracted_root = _safe_extract_zip(zip_path, extract_dir)
    commit: str | None = None
    with contextlib.suppress(RuntimeError):
        commit = fetch_remote_commit_via_github_api(safe_url, branch=safe_branch)
    return extracted_root, commit


def validate_staging_dir(staging: Path) -> None:
    """Verify required plugin manifest, hook scripts, and agy strict validation in staging."""
    for rel_path in REQUIRED_MANIFEST_FILES:
        target = staging / rel_path
        if not target.is_file() or target.stat().st_size == 0:
            raise RuntimeError(f"Staging validation failed: missing or empty {rel_path}")

    manifest = read_json_file(staging / "plugin.json")
    if manifest.get("name") != "llm-research":
        raise RuntimeError("Staging validation failed: invalid plugin.json name")

    hooks = read_json_file(staging / "hooks.json")
    if "llm-research-global-rules" not in hooks:
        raise RuntimeError("Staging validation failed: invalid hooks.json structure")

    agy_bin = shutil.which("agy")
    if agy_bin:
        try:
            proc = subprocess.run(
                [agy_bin, "plugin", "validate", str(staging), "--strict"],
                capture_output=True,
                text=True,
                timeout=VALIDATE_TIMEOUT_SEC,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise RuntimeError(f"agy plugin validate failed to run: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
            raise RuntimeError(f"agy plugin validate --strict failed: {detail}")


def _check_safe_apply_target(plugin_root: Path, target_dst: Path) -> str | None:
    """Return a refusal message if target is a symlink or git checkout, else None."""
    if target_dst.is_symlink():
        real = Path(os.path.realpath(target_dst))
        return (
            f"Refusing to overwrite symlinked development install at {target_dst} -> {real}. "
            f"Please update manually with: git -C {shlex.quote(str(real))} pull"
        )
    if plugin_root.is_symlink() and os.path.abspath(str(plugin_root)) == os.path.abspath(str(target_dst)):
        real = Path(os.path.realpath(plugin_root))
        return (
            f"Refusing to overwrite symlinked development install at {plugin_root} -> {real}. "
            f"Please update manually with: git -C {shlex.quote(str(real))} pull"
        )
    if (target_dst / ".git").exists():
        if is_git_dirty(target_dst):
            return (
                f"Refusing to overwrite dirty git checkout at {target_dst}. "
                f"Please commit/stash your changes and run: git -C {shlex.quote(str(target_dst))} pull"
            )
        return (
            f"Refusing to overwrite git checkout at {target_dst}. "
            f"Please update manually with: git -C {shlex.quote(str(target_dst))} pull"
        )
    return None


def _run_staging_install(
    staging: Path,
    gemini_home: Path,
    repo_url: str,
    branch: str,
    commit: str | None,
) -> str:
    """Execute staging scripts/install.sh with resolved metadata env vars."""
    install_env = os.environ.copy()
    install_env["GEMINI_HOME"] = str(gemini_home)
    install_env["LLM_RESEARCH_REPO_URL"] = repo_url
    install_env["LLM_RESEARCH_BRANCH"] = branch
    if commit:
        install_env["LLM_RESEARCH_INSTALL_COMMIT"] = commit
    else:
        install_env.pop("LLM_RESEARCH_INSTALL_COMMIT", None)

    proc = subprocess.run(
        ["bash", str(staging / "scripts" / "install.sh")],
        capture_output=True,
        text=True,
        env=install_env,
        timeout=CLONE_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"staging install.sh failed: {detail}")
    return proc.stdout.strip()


def apply_update(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
    branch: str | None = None,
) -> dict[str, Any]:
    """Safely download, validate, and apply the latest main branch update."""
    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    cache_dir = resolve_cache_dir(resolved_home)
    target_dst = resolve_target_plugin_dst(resolved_home)

    refusal = _check_safe_apply_target(plugin_root, target_dst)
    if refusal is not None:
        return {"ok": False, "refused": True, "exit_code": 2, "error": refusal}

    with _acquire_nonblocking_lock(cache_dir / "apply.lock") as acquired:
        if not acquired:
            return {
                "ok": False,
                "refused": True,
                "exit_code": 1,
                "error": "Another update (--apply) is already in progress.",
            }

        try:
            install_info = read_install_info(plugin_root, resolved_home)
            repo_url = validate_repo_url(install_info["repo_url"])
            eff_branch = validate_branch(branch or install_info["branch"] or DEFAULT_BRANCH)
        except ValueError as exc:
            return {"ok": False, "refused": False, "exit_code": 1, "error": str(exc)}

        prev_state = read_json_file(resolved_state)
        tmp_dir = Path(tempfile.mkdtemp(prefix="llm-research-update-"))
        try:
            staging, fetched_commit = fetch_staging_repo(repo_url, eff_branch, tmp_dir)
            validate_staging_dir(staging)
            effective_commit = fetched_commit or normalize_sha(prev_state.get("remote_commit"))

            install_output = _run_staging_install(
                staging, resolved_home, repo_url, eff_branch, effective_commit
            )

            new_info = read_install_info(target_dst, resolved_home)
            if effective_commit and new_info.get("installed_commit") != effective_commit:
                write_install_meta(
                    target_dst,
                    target_dst,
                    resolved_home,
                    commit=effective_commit,
                    repo_url=repo_url,
                    branch=eff_branch,
                )
                new_info = read_install_info(target_dst, resolved_home)

            final_commit = effective_commit or new_info.get("installed_commit")
            now = time.time()
            updated_state = {
                "schema_version": 1,
                "repo_url": repo_url,
                "branch": eff_branch,
                "remote_commit": final_commit,
                "remote_checked_at": now,
                "last_attempt_at": now,
                "last_error": None,
                "dismissed_commit": None,
            }
            write_json_atomic(resolved_state, updated_state)

            return {
                "ok": True,
                "exit_code": 0,
                "plugin_dst": str(target_dst),
                "installed_version": new_info.get("installed_version"),
                "installed_commit": final_commit,
                "repo_url": repo_url,
                "branch": eff_branch,
                "install_output": install_output,
            }
        except Exception as exc:
            return {"ok": False, "refused": False, "exit_code": 1, "error": str(exc)}
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def dismiss_update(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
) -> dict[str, Any]:
    """Mark the currently cached remote_commit as dismissed."""
    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    state = read_json_file(resolved_state)
    remote_commit = normalize_sha(state.get("remote_commit"))
    if not remote_commit:
        return {"ok": True, "dismissed_commit": None, "note": "No cached remote commit to dismiss."}

    new_state = dict(state)
    new_state.setdefault("schema_version", 1)
    new_state["dismissed_commit"] = remote_commit
    write_json_atomic(resolved_state, new_state)
    return {"ok": True, "dismissed_commit": remote_commit}


def get_status(
    plugin_root: Path,
    gemini_home: Path | str | None = None,
    state_file: Path | str | None = None,
) -> dict[str, Any]:
    """Return combined installation metadata and cached update check status."""
    resolved_home = resolve_gemini_home(gemini_home)
    resolved_state = resolve_state_file(state_file, resolved_home)
    install_info = read_install_info(plugin_root, resolved_home)
    state = read_json_file(resolved_state)
    return {
        "plugin_root": str(plugin_root),
        "state_file": str(resolved_state),
        **install_info,
        "remote_commit": normalize_sha(state.get("remote_commit")),
        "remote_checked_at": state.get("remote_checked_at"),
        "last_attempt_at": state.get("last_attempt_at"),
        "last_error": state.get("last_error"),
        "dismissed_commit": normalize_sha(state.get("dismissed_commit")),
        "update_available": is_update_available(
            plugin_root, state, install_info, respect_dismissed=True
        ),
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="llm-research plugin update manager")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="Show local & cached update status")
    mode.add_argument("--check", action="store_true", help="Synchronously check remote main commit")
    mode.add_argument("--background", action="store_true", help="Quietly check remote main commit")
    mode.add_argument("--apply", action="store_true", help="Safely fetch, validate, and apply update")
    mode.add_argument("--dismiss", action="store_true", help="Dismiss prompt for current remote commit")
    mode.add_argument("--write-install-meta", action="store_true", help="Record install metadata")

    parser.add_argument("--plugin-root", default=None, help="Override plugin root path")
    parser.add_argument("--gemini-home", default=None, help="Override GEMINI_HOME path")
    parser.add_argument("--state-file", default=None, help="Override update-state.json path")
    parser.add_argument("--branch", default=None, help="Override branch name (default: main)")
    parser.add_argument("--source-root", default=None, help="Source repo root for --write-install-meta")
    parser.add_argument("--plugin-dst", default=None, help="Installed plugin dir for --write-install-meta")
    parser.add_argument("--commit", default=None, help="Explicit commit SHA for --write-install-meta")
    parser.add_argument("--repo-url", default=None, help="Explicit repo URL for --write-install-meta")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    plugin_root = resolve_plugin_root(args.plugin_root)
    gemini_home = resolve_gemini_home(args.gemini_home)
    state_file = resolve_state_file(args.state_file, gemini_home)

    if args.write_install_meta:
        src = Path(args.source_root) if args.source_root else plugin_root
        dst = Path(args.plugin_dst) if args.plugin_dst else resolve_target_plugin_dst(gemini_home)
        meta = write_install_meta(
            src,
            dst,
            gemini_home,
            commit=args.commit,
            repo_url=args.repo_url,
            branch=args.branch or DEFAULT_BRANCH,
        )
        if args.json:
            print(json.dumps(meta, ensure_ascii=False))
        return 0

    if args.background:
        with contextlib.suppress(Exception):
            check_for_updates(plugin_root, gemini_home, state_file, branch=args.branch, use_lock=True)
        return 0

    if args.check:
        res = check_for_updates(plugin_root, gemini_home, state_file, branch=args.branch, use_lock=True)
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            if res.get("skipped") == "locked":
                print("Skipped update check: another check is already in progress.")
            elif res.get("ok"):
                cur = (res.get("installed_commit") or "unknown")[:7]
                rem = (res.get("remote_commit") or "unknown")[:7]
                print(f"Checked {res.get('repo_url')} ({res.get('branch')}): local={cur}, remote={rem}")
            else:
                print(f"Update check failed: {res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1

    if args.dismiss:
        res = dismiss_update(plugin_root, gemini_home, state_file)
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            if res.get("dismissed_commit"):
                print(f"Dismissed update notification for commit {res['dismissed_commit'][:7]}.")
            else:
                print(res.get("note", "No pending update to dismiss."))
        return 0

    if args.apply:
        res = apply_update(plugin_root, gemini_home, state_file, branch=args.branch)
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            if res.get("ok"):
                commit_short = (res.get("installed_commit") or "unknown")[:7]
                print(
                    f"Updated llm-research to v{res.get('installed_version')} ({commit_short}) "
                    f"at {res.get('plugin_dst')}."
                )
                if res.get("install_output"):
                    print(res["install_output"])
            else:
                print(res.get("error", "Update failed."), file=sys.stderr)
        return int(res.get("exit_code", 0 if res.get("ok") else 1))

    # Default / --status
    status = get_status(plugin_root, gemini_home, state_file)
    if args.json:
        print(json.dumps(status, ensure_ascii=False))
    else:
        cur = (status.get("installed_commit") or "unknown")[:7]
        rem = (status.get("remote_commit") or "none")[:7]
        print(
            f"llm-research v{status.get('installed_version')} @ {cur} "
            f"(mode={status.get('install_mode')}, remote={rem}, update_available={status.get('update_available')})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
