"""Pure-stdlib paper, BibTeX DOI, figure layout/text/lint, and consistency extensions.

Adapted and refactored from Yuan1z0825/nature-skills (commit 3f036d8, Apache-2.0).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class ExtInputError(Exception):
    """Raised on missing/malformed inputs, invalid flags, or network errors (exit 2)."""


def read_utf8_text(path: Path) -> str:
    """Read a regular UTF-8 text file or raise ExtInputError."""
    if not path.is_file():
        raise ExtInputError(f"File not found: {path}")
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ExtInputError(f"Cannot read {path}: {exc}") from exc


def read_raw_bytes(path: Path) -> bytes:
    """Read raw bytes from a regular file or raise ExtInputError."""
    if not path.is_file():
        raise ExtInputError(f"File not found: {path}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ExtInputError(f"Cannot read {path}: {exc}") from exc


def build_result(
    *,
    violations: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    strict: bool,
    **extra: Any,
) -> dict[str, Any]:
    """Build unified audit payload with strict-mode pass semantics."""
    passed = (len(violations) == 0) and (not strict or len(warnings) == 0)
    return {
        "passed": passed,
        "strict": strict,
        "violations": violations,
        "warnings": warnings,
        **extra,
    }
