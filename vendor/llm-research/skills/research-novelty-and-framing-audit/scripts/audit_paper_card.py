#!/usr/bin/env python3
"""Audit reading notes / paper cards for locator grounding and evidence coverage.

Adapted from `Yuan1z0825/nature-skills` @ `3f036d8`
(`skills/nature-paper-card/scripts/audit_paper_card.py`), licensed under the
Apache License, Version 2.0.

Modifications for `llm-research`:
  - Simplified CLI contract to `--note`, `--mode`, `--manifest`, `--strict`, `--json`.
  - Removed rigid 16-section card template checks so any reading ledger or
    research note Markdown can be audited.
  - Added `max_pdf_pages` and sparse `pages` / `available_pages` manifest support.
  - Replaced substring evidence matching with boundary-safe regex matching so
    e.g. `Figure 10` does not falsely satisfy coverage for `Figure 1`.
  - Standardized strict finite JSON output (`allow_nan=False`) and exit codes
    (0 = clean, 1 = violations or `--strict` warnings, 2 = input/schema error).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

LOCATOR_MODES = ("page-grounded", "structure-grounded", "source-limited")
SOURCE_LIMITED_HINTS = (
    "abstract",
    "metadata",
    "user-provided excerpt",
    "excerpt",
    "摘要",
    "元数据",
    "节选",
    "片段",
)

PAPER_POINTER_RE = re.compile(r"\[Paper:\s*([^\]]+)\]", re.I)
PDF_PAGE_MARKER_RE = re.compile(r"\bPDF\s+pp?\.", re.I)
GENERIC_PAGE_MARKER_RE = re.compile(r"(?<!printed\s)\bpp?\.\s*(?=[-+]?\d|[A-Za-z])", re.I)
PDF_PAGE_VALUE_RE = re.compile(
    r"\s*(\d+(?:\s*[-–—]\s*\d+)?(?:\s*[,;]\s*\d+(?:\s*[-–—]\s*\d+)?)*)"
)
TRAILING_BAD_PAGE_TAIL_RE = re.compile(r"(?:[\w\-–—]|\.\w|[,;]\s*[-+]?\d)")

LABELED_ITEM_RE = re.compile(
    r"^(?:(?P<fig>Figures?|Figs?\.?|图)|(?P<tab>Tables?|Tabs?\.?|表)|(?P<eq>Equations?|Eqs?\.?|公式))\s*"
    r"(?:\(\s*(?P<pnum>[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?)\s*\)|(?P<num>[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?))$",
    re.I,
)
BARE_NUM_RE = re.compile(
    r"^(?:\(\s*(?P<pnum>[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?)\s*\)|(?P<num>[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?))$"
)
_KIND_PREFIXES: dict[str, str] = {
    "Figure": r"(?:(?<![A-Za-z0-9_.])(?:Figures?|Figs?\.?)|图)",
    "Table": r"(?:(?<![A-Za-z0-9_.])(?:Tables?|Tabs?\.?)|表)",
    "Equation": r"(?:(?<![A-Za-z0-9_.])(?:Equations?|Eqs?\.?)|公式)",
}
_PLURAL_ITEM_RE_SRC = (
    r"(?:\(\s*[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?(?:\s*\([A-Za-z]\))?\s*\)"
    r"|[A-Za-z]?\d+[A-Za-z]?(?:\.\d+)?(?:\([A-Za-z]\))?)"
)
_PLURAL_SEP_RE_SRC = r"(?:\s*(?:,\s*(?:and|or)\b|,|&|\band\b|\bor\b|、|和|与)\s*)"


class InputSchemaError(ValueError):
    """Raised when input files or manifest JSON violate the expected contract."""


def _reject_nonfinite_json_constant(token: str) -> None:
    raise InputSchemaError(f"Non-standard JSON constant {token!r} is not allowed")


def _is_positive_int(val: Any) -> bool:
    return type(val) is int and val >= 1


def _extract_coverage_items(
    raw_items: Any,
    field_name: str,
    default_kind: str,
) -> list[tuple[str, str]]:
    """Return list of (display_label, default_kind) tuples from manifest list."""
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise InputSchemaError(f"Manifest field '{field_name}' must be a list")

    parsed: list[tuple[str, str]] = []
    for idx, entry in enumerate(raw_items):
        if isinstance(entry, str):
            label = entry.strip()
        elif isinstance(entry, dict):
            raw_id = entry.get("id") if entry.get("id") is not None else entry.get("label")
            if not isinstance(raw_id, str):
                raise InputSchemaError(
                    f"Manifest '{field_name}[{idx}]' dict must have a string 'id' or 'label'"
                )
            label = raw_id.strip()
        else:
            raise InputSchemaError(
                f"Manifest '{field_name}[{idx}]' must be a string or object with 'id'"
            )
        if not label:
            raise InputSchemaError(f"Manifest '{field_name}[{idx}]' must not be empty")
        parsed.append((label, default_kind))
    return parsed


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    """Load and validate optional manifest JSON."""
    if not manifest_path.is_file():
        raise InputSchemaError(f"Manifest file does not exist: {manifest_path}")
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
        data = json.loads(raw_text, parse_constant=_reject_nonfinite_json_constant)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputSchemaError(f"Failed to read manifest JSON '{manifest_path}': {exc}") from exc

    if not isinstance(data, dict):
        raise InputSchemaError("Manifest JSON root must be an object")

    max_pdf_pages: int | None = data.get("max_pdf_pages")
    if max_pdf_pages is not None and not _is_positive_int(max_pdf_pages):
        raise InputSchemaError("Manifest 'max_pdf_pages' must be a positive integer")

    available_pages: set[int] | None = None
    for key in ("available_pages", "pages"):
        if key in data and data[key] is not None:
            raw_pages = data[key]
            if not isinstance(raw_pages, list):
                raise InputSchemaError(f"Manifest '{key}' must be a list")
            pages_set: set[int] = set()
            for idx, item in enumerate(raw_pages):
                if _is_positive_int(item):
                    pages_set.add(item)
                elif isinstance(item, dict) and _is_positive_int(item.get("pdf_page")):
                    pages_set.add(item["pdf_page"])
                else:
                    raise InputSchemaError(
                        f"Manifest '{key}[{idx}]' must be a positive integer or object with positive integer 'pdf_page'"
                    )
            available_pages = pages_set
            break

    inv = data.get("evidence_inventory")
    if inv is not None and not isinstance(inv, dict):
        raise InputSchemaError("Manifest 'evidence_inventory' must be an object")

    coverage_items: list[tuple[str, str]] = []
    for field_name, kind in (("figures", "Figure"), ("tables", "Table"), ("equations", "Equation")):
        source_val = data.get(field_name)
        if source_val is None and isinstance(inv, dict):
            source_val = inv.get(field_name)
        coverage_items.extend(_extract_coverage_items(source_val, field_name, kind))

    return {
        "max_pdf_pages": max_pdf_pages,
        "available_pages": available_pages,
        "coverage_items": coverage_items,
    }


def _collect_pointers(note_text: str) -> list[dict[str, Any]]:
    """Collect `[Paper: ...]` pointers and any standalone `PDF p.` / `PDF pp.` occurrences."""
    pointers: list[dict[str, Any]] = []
    bracket_spans: list[tuple[int, int]] = []

    for match in PAPER_POINTER_RE.finditer(note_text):
        bracket_spans.append((match.start(), match.end()))
        pointers.append(
            {
                "raw": match.group(0),
                "inner": match.group(1),
                "in_paper_tag": True,
            }
        )

    for match in PDF_PAGE_MARKER_RE.finditer(note_text):
        pos = match.start()
        if any(start <= pos < end for start, end in bracket_spans):
            continue
        line_end = note_text.find("\n", pos)
        if line_end == -1:
            line_end = len(note_text)
        snippet = note_text[pos : min(line_end, pos + 64)]
        pointers.append(
            {
                "raw": snippet.strip(),
                "inner": note_text[pos:line_end],
                "in_paper_tag": False,
            }
        )

    return pointers


def _validate_page_ranges(
    pointer_text: str,
    marker_re: re.Pattern[str],
    max_pdf_pages: int | None,
    available_pages: set[int] | None,
    *,
    raw_display: str | None = None,
    first_only: bool = False,
) -> list[str]:
    """Validate page numbers/ranges in one pointer string; return error descriptions."""
    errors: list[str] = []
    display = (raw_display if raw_display is not None else pointer_text).strip()
    for marker in marker_re.finditer(pointer_text):
        tail = pointer_text[marker.end() :]
        val_match = PDF_PAGE_VALUE_RE.match(tail)
        if val_match is None or TRAILING_BAD_PAGE_TAIL_RE.match(tail[val_match.end() :]):
            errors.append(f"Malformed PDF page pointer: '{display}'")
            return errors

        parts = re.split(r"\s*[,;]\s*", val_match.group(1))
        for part in parts:
            endpoints = re.split(r"\s*[-–—]\s*", part)
            start = int(endpoints[0])
            end = int(endpoints[-1])
            if start < 1 or end < start:
                errors.append(f"Invalid PDF page range ({start}-{end}) in '{display}'")
                return errors
            if max_pdf_pages is not None and end > max_pdf_pages:
                errors.append(
                    f"Out-of-range PDF page {end} > max_pdf_pages ({max_pdf_pages}) in '{display}'"
                )
                return errors
            if available_pages is not None:
                missing_pages = [p for p in range(start, end + 1) if p not in available_pages]
                if missing_pages:
                    errors.append(
                        f"PDF page(s) {missing_pages} not in manifest available_pages in '{display}'"
                    )
                    return errors
        if first_only:
            break
    return errors


def _compile_kind_coverage_pattern(kind: str, raw_num: str) -> re.Pattern[str]:
    """Build a boundary-safe regex supporting singular/plural, Eq. (1), and sub-panels."""
    num = re.escape(raw_num)
    subpanel = r"(?:[A-Za-z]|\([A-Za-z]\))?" if raw_num[-1].isdigit() else ""
    boundary = r"(?![\dA-Za-z]|(?:\.\d))"
    target = rf"(?:\(\s*{num}{subpanel}{boundary}\s*\)|{num}{subpanel}{boundary}){boundary}"
    prefix = _KIND_PREFIXES[kind]
    return re.compile(
        rf"{prefix}\s*(?:{_PLURAL_ITEM_RE_SRC}{_PLURAL_SEP_RE_SRC})*{target}",
        re.I,
    )


def _build_coverage_pattern(label: str, default_kind: str) -> re.Pattern[str]:
    """Build a boundary-safe regex so e.g. `Figure 10` never matches `Figure 1`."""
    match = LABELED_ITEM_RE.match(label)
    if match:
        raw_num = match.group("num") or match.group("pnum")
        if match.group("fig"):
            kind = "Figure"
        elif match.group("tab"):
            kind = "Table"
        else:
            kind = "Equation"
        return _compile_kind_coverage_pattern(kind, raw_num)

    bare_match = BARE_NUM_RE.match(label)
    if bare_match:
        raw_num = bare_match.group("num") or bare_match.group("pnum")
        return _compile_kind_coverage_pattern(default_kind, raw_num)

    escaped = re.escape(label)
    prefix = r"(?<![A-Za-z0-9_.])" if re.match(r"^[A-Za-z0-9]", label) else ""
    suffix = r"(?![\dA-Za-z]|(?:\.\d))" if re.search(r"[A-Za-z0-9]$", label) else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.I)


def audit_note(
    note_text: str,
    mode: str,
    manifest: dict[str, Any] | None = None,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Run grounding and coverage audit on a reading note."""
    violations: list[str] = []
    warnings: list[str] = []
    missing_coverage: list[str] = []

    pointers = _collect_pointers(note_text)
    checked_pointers = len(pointers)

    max_pdf_pages = manifest.get("max_pdf_pages") if manifest else None
    available_pages = manifest.get("available_pages") if manifest else None
    coverage_items = manifest.get("coverage_items", []) if manifest else []

    if mode in ("structure-grounded", "source-limited"):
        for ptr in pointers:
            inner = ptr["inner"]
            if PDF_PAGE_MARKER_RE.search(inner) or GENERIC_PAGE_MARKER_RE.search(inner):
                violations.append(
                    f"Page pointer forbidden in '{mode}' mode: {ptr['raw']}"
                )
        if mode == "source-limited":
            for ptr in pointers:
                if ptr["in_paper_tag"] and not any(
                    hint in ptr["inner"].lower() for hint in SOURCE_LIMITED_HINTS
                ):
                    warnings.append(
                        f"Source-limited pointer should cite Abstract/Metadata/Excerpt: {ptr['raw']}"
                    )
    else:
        # page-grounded mode
        pdf_pointer_count = 0
        for ptr in pointers:
            inner = ptr["inner"]
            if PDF_PAGE_MARKER_RE.search(inner):
                pdf_pointer_count += 1
                violations.extend(
                    _validate_page_ranges(
                        inner,
                        PDF_PAGE_MARKER_RE,
                        max_pdf_pages,
                        available_pages,
                        raw_display=ptr["raw"],
                        first_only=not ptr["in_paper_tag"],
                    )
                )
            elif GENERIC_PAGE_MARKER_RE.search(inner):
                pdf_pointer_count += 1
                warnings.append(
                    f"Page pointer omits explicit 'PDF p.' prefix: {ptr['raw']}"
                )
                violations.extend(
                    _validate_page_ranges(
                        inner,
                        GENERIC_PAGE_MARKER_RE,
                        max_pdf_pages,
                        available_pages,
                        raw_display=ptr["raw"],
                        first_only=not ptr["in_paper_tag"],
                    )
                )
        if manifest is None:
            warnings.append(
                "No --manifest supplied; PDF page bounds and figure/table/equation coverage were not checked."
            )
        if checked_pointers == 0:
            violations.append(
                "missing_page_pointers: No '[Paper: ...]' or 'PDF p.' pointers found in 'page-grounded' mode."
            )
        elif pdf_pointer_count == 0:
            warnings.append(
                "No PDF page pointer found in 'page-grounded' mode."
            )

    for label, default_kind in coverage_items:
        pattern = _build_coverage_pattern(label, default_kind)
        if pattern.search(note_text) is None:
            missing_coverage.append(label)
            violations.append(f"Missing required {default_kind.lower()} coverage: {label}")

    passed = len(violations) == 0 and (not strict or len(warnings) == 0)
    return {
        "passed": passed,
        "mode": mode,
        "violations": violations,
        "warnings": warnings,
        "checked_pointers": checked_pointers,
        "missing_coverage": missing_coverage,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Audit paper-reading notes for locator grounding and figure/table/equation coverage."
    )
    parser.add_argument("--note", type=Path, required=True, help="Path to Markdown reading note.")
    parser.add_argument(
        "--mode",
        required=True,
        choices=LOCATOR_MODES,
        help="Locator grounding mode for the note.",
    )
    parser.add_argument("--manifest", type=Path, default=None, help="Optional manifest JSON path.")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as audit failures (exit 1).")
    parser.add_argument("--json", action="store_true", help="Emit strict JSON output (default).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if not args.note.is_file():
            raise InputSchemaError(f"Note file does not exist: {args.note}")
        try:
            note_text = args.note.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise InputSchemaError(f"Failed to read note '{args.note}': {exc}") from exc

        manifest = load_manifest(args.manifest) if args.manifest is not None else None
        result = audit_note(note_text, args.mode, manifest, strict=args.strict)
    except InputSchemaError as exc:
        if args.json:
            print(
                json.dumps(
                    {"passed": False, "mode": args.mode, "error": str(exc)},
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
