#!/usr/bin/env python3
"""Zero-dependency paper, LaTeX, BibTeX, SVG/PDF/figure, and consistency auditor.

Subcommands:
  tex-sync           Generate number macros and audit .tex files for withdrawn numbers,
                     residue blacklist, and optional strict table numbers.
  bib-check          Brace-balanced BibTeX/BibLaTeX parser, .tex citation verifier,
                     and optional CrossRef/offline DOI verifier (--verify-doi).
  svg-check          Verify explicit data-series/data-metric/data-value SVG elements
                     against metrics JSON within tolerance.
  svg-layout-check   Audit SVG schematic layout, canvas width, effective pt size,
                     off-canvas text anchors, and forbidden/risky SVG elements.
  pdf-text-check     Audit effective glyph sizes (Tf/Tm/cm) in plain/FlateDecode PDFs.
  fig-lint           Static AST/regex preflight for Python plotting scripts.
  consistency-sweep  Audit manuscript precision drift, rounding drift, term mixing,
                     and equivalent physical/time unit mixing.
  claim-hygiene      Exploration firewall, exploratory label check, and opt-in vague-word scan.

Exit codes:
  0  Passed with zero redline violations (and zero warnings under --strict).
  1  Redline violation detected (or warning detected under --strict).
  2  Missing file, invalid arguments, malformed JSON/XML/BibTeX, or network error.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from _paper_ext import ExtInputError  # noqa: E402
from _paper_ext.bib_doi import verify_bib_dois  # noqa: E402
from _paper_ext.consistency import run_consistency_sweep  # noqa: E402
from _paper_ext.figure_audit import (  # noqa: E402
    run_fig_lint,
    run_pdf_text_check,
    run_svg_layout_check,
)


class InputFormatError(Exception):
    """Raised on missing/malformed inputs or invalid CLI configuration (exit 2)."""


def _reject_nonfinite_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def _finite_float(raw: Any, name: str) -> float:
    if isinstance(raw, bool):
        raise InputFormatError(f"{name} must be numeric, not bool")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise InputFormatError(f"{name} must be numeric: {raw!r}") from exc
    if not math.isfinite(val):
        raise InputFormatError(f"{name} must be finite, got {raw!r}")
    return val


def _read_text(path: Path) -> str:
    if not path.is_file():
        raise InputFormatError(f"File not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise InputFormatError(f"Cannot read {path}: {exc}") from exc


def _load_json_dict(path: Path) -> dict[str, Any]:
    raw = _read_text(path)
    try:
        data = json.loads(raw, parse_constant=_reject_nonfinite_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise InputFormatError(f"Malformed JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InputFormatError(f"Top-level JSON in {path} must be an object")
    return data


def _extract_metrics(data: dict[str, Any], default_decimals: int) -> dict[str, tuple[float, int]]:
    """Extract {metric_key: (numeric_value, decimals)} from metrics JSON."""
    metrics: dict[str, tuple[float, int]] = {}
    short_candidates: dict[str, tuple[float, int] | None] = {}

    def _record_short_key(leaf: str, val_tuple: tuple[float, int]) -> None:
        if leaf in short_candidates:
            short_candidates[leaf] = None
        else:
            short_candidates[leaf] = val_tuple

    def _walk(prefix: str, obj: dict[str, Any]) -> None:
        for key, val in obj.items():
            full_key = f"{prefix}.{key}" if prefix else key
            if isinstance(val, dict) and "value" in val:
                num = _finite_float(val["value"], f"metrics[{full_key!r}].value")
                scale = _finite_float(val.get("scale", 1), f"metrics[{full_key!r}].scale")
                dec = val.get("decimals", default_decimals)
                if isinstance(dec, bool) or not isinstance(dec, int) or dec < 0:
                    raise InputFormatError(f"Invalid decimals for {full_key!r}: {dec!r}")
                entry = (num * scale, dec)
                metrics[full_key] = entry
                if prefix:
                    _record_short_key(key, entry)
            elif isinstance(val, dict):
                _walk(full_key, val)
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                num = _finite_float(val, f"metrics[{full_key!r}]")
                entry = (num, default_decimals)
                metrics[full_key] = entry
                if prefix:
                    _record_short_key(key, entry)
            else:
                raise InputFormatError(f"Unsupported metric entry for {full_key!r}: {val!r}")

    _walk("", data)
    for leaf, entry in short_candidates.items():
        if entry is not None and leaf not in metrics:
            metrics[leaf] = entry
    return metrics


def _strip_tex_comments(text: str) -> str:
    return re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", text)


def _split_csv_or_list(items: list[str] | None) -> list[str]:
    if not items:
        return []
    out: list[str] = []
    for item in items:
        for part in item.split(","):
            s = part.strip()
            if s:
                out.append(s)
    return out


# ---------------------------------------------------------------------------
# Subcommand 1: tex-sync
# ---------------------------------------------------------------------------

_LATEX_MACRO_NAME_RE = re.compile(r"^[A-Za-z]+$")

_STRICT_EXCLUSION_PATTERNS = [
    # Macro definitions (e.g. \newcommand{\Acc}{85.3})
    re.compile(r"\\(?:new|renew|provide)command\*?\s*\{[^{}]*\}(?:\[\d+\])?\{[^{}]*\}"),
    # Citation, cross-ref, counter, and layout commands with brace arguments
    re.compile(
        r"\\(?:[Cc]ite[a-zA-Z]*|parencite|textcite|autocite|nocite|fullcite|footcite|smartcite|supercite"
        r"|ref|eqref|label|pageref|autoref|cref|Cref|hspace|vspace|setlength|addtolength|setcounter"
        r"|usepackage|documentclass|includegraphics|scalebox|resizebox)\*?(?:\[[^\]]*\])*\{[^{}]*\}"
    ),
    # Numeric values followed by TeX layout dimensions or CSS/print units
    re.compile(
        r"\b\d+(?:\.\d+)?\s*(?:\\(?:linewidth|textwidth|columnwidth|paperwidth|paperheight|textheight|baselineskip|parskip)\b"
        r"|pt\b|em\b|ex\b|cm\b|mm\b|in\b|bp\b|sp\b|px\b)"
    ),
    # Model / software / version identifiers like Qwen2.5-72B, Llama-3.1-8B, GPT-4o, v1.2, 7B, 0.5B
    re.compile(r"\b[A-Za-z]+[-_.]?\d+(?:\.\d+)*[A-Za-z]*(?:[-_.][A-Za-z0-9._-]+)*\b"),
    re.compile(r"\b\d+(?:\.\d+)?[BMKbmk]\b"),
    # Statistical thresholds & hyperparameters: p < 0.05, lr = 0.001, $p<0.05$, alpha=0.05, etc.
    re.compile(
        r"(?i)(?<![A-Za-z])(?:p(?:-value)?|q(?:-value)?|alpha|beta|gamma|tau|lr|learning[_\s-]*rate|"
        r"eps|epsilon|dropout|temp|temperature|top_p|top_k|seed|epochs?|batch[_\s-]*size|bs|steps?|"
        r"layers?|heads?|dim|rank|margin|tol|fdr|fpr)\s*(?:=|<|>|\\le|\\ge|\\leq|\\geq|\\approx|\\sim)\s*\$?\s*-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    ),
    # Scientific notation literals like 1e-4 or 3.5e-5
    re.compile(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)?[eE][+-]?\d+(?![A-Za-z0-9.])"),
    # Years (1900-2099)
    re.compile(r"(?<![0-9.])(?:19|20)\d{2}(?![0-9.])"),
    # Numeric bracketed citations [1], [1, 2], [1-3]
    re.compile(r"\[[0-9,\s–-]+\]"),
    # Numbered structural references (Table 1, Fig. 2, Section 3.1, Eq. 4)
    re.compile(
        r"(?i)\b(?:Table|Fig\.?|Figure|Section|Sec\.?|Eq\.?|Equation|Appendix|Algorithm|Step|Theorem|Lemma|Proposition|Line|Ref\.?)\s+\d+(?:\.\d+)*"
    ),
]

_TABLE_ENV_NAMES = frozenset(
    {
        "table",
        "table*",
        "wraptable",
        "sidewaystable",
        "tabular",
        "tabular*",
        "tabularx",
        "longtable",
    }
)
_TABLE_HEADER_ENV_NAMES = _TABLE_ENV_NAMES | {"array"}
_TABLE_ENV_TAG_RE = re.compile(r"(?<!\\)(?:\\\\)*(\\(begin|end)\s*\{([^{}]+)\})")
_NUMERIC_TOKEN_RE = re.compile(r"(?<![0-9.])\d+(?:\.\d+)?(?![0-9.])")
_DECIMAL_TOKEN_RE = re.compile(r"(?<![0-9.])\d+\.\d+(?![0-9.])")
_PERCENT_INT_RE = re.compile(r"(?<![0-9.])\d+(?=\s*\\%)")


def _format_decimal(value: float, decimals: int) -> str:
    quant = Decimal("1") if decimals == 0 else Decimal(10) ** (-decimals)
    try:
        rendered = Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise InputFormatError(f"Cannot format metric value {value!r}") from exc
    return f"{rendered:.{decimals}f}"


def _consume_balanced_optional(text: str, start: int, open_ch: str, close_ch: str) -> int | None:
    """Consume balanced delimiters starting at `start`; return end index or None if unclosed."""
    n = len(text)
    if start >= n or text[start] != open_ch:
        return None
    depth = 0
    i = start
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _extract_table_env_spans(text: str) -> list[tuple[int, int]]:
    """Extract balanced outer/standalone table-related environment spans."""
    spans: list[tuple[int, int]] = []
    stack: list[str] = []
    outer_start = -1
    for m in _TABLE_ENV_TAG_RE.finditer(text):
        kind = m.group(2)
        env_name = m.group(3).strip()
        if env_name not in _TABLE_ENV_NAMES:
            continue
        if kind == "begin":
            if not stack:
                outer_start = m.start(1)
            stack.append(env_name)
        elif stack:
            if stack[-1] == env_name:
                stack.pop()
                if not stack:
                    spans.append((outer_start, m.end(1)))
            elif env_name in stack:
                while stack and stack[-1] != env_name:
                    stack.pop()
                if stack:
                    stack.pop()
                if not stack:
                    spans.append((outer_start, m.end(1)))
    return spans


def _skip_spaces(text: str, idx: int) -> int:
    n = len(text)
    while idx < n and text[idx].isspace():
        idx += 1
    return idx


def _consume_opt_bracket(text: str, idx: int) -> int:
    nxt = _skip_spaces(text, idx)
    if nxt < len(text) and text[nxt] == "[":
        end = _consume_balanced_optional(text, nxt, "[", "]")
        if end is not None:
            return end
    return idx


def _consume_req_brace(text: str, idx: int) -> int:
    nxt = _skip_spaces(text, idx)
    if nxt < len(text) and text[nxt] == "{":
        end = _consume_balanced_optional(text, nxt, "{", "}")
        if end is not None:
            return end
    return idx


def _mask_table_env_headers(text: str) -> str:
    """Replace \\begin{table/tabular...} and its header width/pos/col-spec args with spaces."""
    chars = list(text)
    for m in _TABLE_ENV_TAG_RE.finditer(text):
        if m.group(2) != "begin":
            continue
        env_name = m.group(3).strip()
        if env_name not in _TABLE_HEADER_ENV_NAMES:
            continue
        start = m.start(1)
        pos = m.end(1)
        if env_name in {"table", "table*", "sidewaystable"}:
            pos = _consume_opt_bracket(text, pos)
        elif env_name in {"tabular", "longtable", "array"}:
            pos = _consume_opt_bracket(text, pos)
            pos = _consume_req_brace(text, pos)
        elif env_name in {"tabular*", "tabularx"}:
            pos = _consume_req_brace(text, pos)
            pos = _consume_opt_bracket(text, pos)
            pos = _consume_req_brace(text, pos)
        elif env_name == "wraptable":
            pos = _consume_opt_bracket(text, pos)
            pos = _consume_req_brace(text, pos)
            pos = _consume_opt_bracket(text, pos)
            pos = _consume_req_brace(text, pos)
        for idx in range(start, pos):
            if chars[idx] != "\n":
                chars[idx] = " "
    return "".join(chars)


def _mask_strict_exclusions(text: str) -> str:
    masked = text
    for pat in _STRICT_EXCLUSION_PATTERNS:
        masked = pat.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def _find_strict_table_numbers(tex_body: str) -> list[str]:
    stripped = _strip_tex_comments(tex_body)
    covered_spans = _extract_table_env_spans(stripped)
    header_masked = _mask_table_env_headers(stripped)
    masked = _mask_strict_exclusions(header_masked)
    hits: list[str] = []

    # Check all numbers inside extracted table/tabular environments.
    for start, end in covered_spans:
        for num_match in _NUMERIC_TOKEN_RE.finditer(masked[start:end]):
            hits.append(num_match.group(0))

    # Outside tables, flag un-excluded decimals and explicit percentages.
    outside_chars = list(masked)
    for start, end in covered_spans:
        for idx in range(start, end):
            outside_chars[idx] = " "
    outside_text = "".join(outside_chars)

    for m in _DECIMAL_TOKEN_RE.finditer(outside_text):
        hits.append(m.group(0))
    for m in _PERCENT_INT_RE.finditer(outside_text):
        hits.append(m.group(0))

    return list(dict.fromkeys(hits))


def run_tex_sync(
    *,
    metrics_path: Path | None,
    tex_files: list[Path],
    write_macros: Path | None,
    decimals: int,
    withdrawn_raw: list[str],
    blacklist_raw: str,
    strict_table_numbers: bool,
) -> dict[str, Any]:
    if decimals < 0:
        raise InputFormatError("--decimals must be >= 0")
    if write_macros is not None and metrics_path is None:
        raise InputFormatError("--write-macros requires --metrics")
    if write_macros is None and not tex_files:
        raise InputFormatError("Specify --tex-files or --write-macros")

    macros_written: str | None = None
    rendered_macros: dict[str, str] = {}
    if metrics_path is not None:
        raw_metrics = _load_json_dict(metrics_path)
        parsed_metrics = _extract_metrics(raw_metrics, decimals)
        if write_macros is not None:
            lines = ["% Auto-generated from metrics JSON. Do not edit manually."]
            for name in sorted(parsed_metrics):
                if _LATEX_MACRO_NAME_RE.fullmatch(name) is None:
                    raise InputFormatError(
                        f"Metric key {name!r} is not a valid LaTeX macro name ([A-Za-z]+)"
                    )
                val, dec = parsed_metrics[name]
                formatted = _format_decimal(val, dec)
                rendered_macros[name] = formatted
                lines.append(f"\\newcommand{{\\{name}}}{{{formatted}}}")
            content = "\n".join(lines) + "\n"
            write_macros.parent.mkdir(parents=True, exist_ok=True)
            write_macros.write_text(content, encoding="utf-8")
            macros_written = str(write_macros)

    blacklist = [tok.strip() for tok in blacklist_raw.split(",") if tok.strip()]
    withdrawn = _split_csv_or_list(withdrawn_raw)

    violations: list[dict[str, Any]] = []
    for tex_path in tex_files:
        text = _read_text(tex_path)
        comment_stripped = _strip_tex_comments(text)

        for tok in blacklist:
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", text, flags=re.IGNORECASE):
                violations.append({"file": str(tex_path), "rule": "blacklist", "token": tok})

        for tok in withdrawn:
            if re.search(rf"(?<![0-9.A-Za-z_]){re.escape(tok)}(?![0-9A-Za-z_]|\.[0-9])", comment_stripped):
                violations.append({"file": str(tex_path), "rule": "withdrawn_number", "token": tok})

        if strict_table_numbers:
            if write_macros is not None and tex_path.resolve() == write_macros.resolve():
                continue
            for num in _find_strict_table_numbers(text):
                violations.append({"file": str(tex_path), "rule": "strict_table_number", "token": num})

    return {
        "passed": len(violations) == 0,
        "macros_written": macros_written,
        "n_macros": len(rendered_macros),
        "tex_files_checked": len(tex_files),
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: bib-check
# ---------------------------------------------------------------------------

_CITE_CMD_RE = re.compile(
    r"\\(?:"
    r"(?:[Cc]ites|[Pp]arencites|[Tt]extcites|[Aa]utocites|[Ff]ootcites|[Ss]martcites|[Ss]upercites|[Ff]ullcites)\*?"
    r"(?:\s*(?:\[[^\]]*\]|\([^)]*\)))*"
    r"((?:\s*(?:\[[^\]]*\])*\s*\{[^{}]+\})+)"
    r"|"
    r"(?:[Cc]ite[a-zA-Z]*|[Pp]arencite|[Tt]extcite|[Aa]utocite|[Nn]ocite|"
    r"[Ff]ullcite|[Ff]ootcite|[Ss]martcite|[Ss]upercite)\*?"
    r"(?:\s*(?:\[[^\]]*\]|\([^)]*\)))*"
    r"\s*(\{[^{}]+\})"
    r")"
)
_BRACE_GROUP_RE = re.compile(r"\{([^{}]+)\}")


def _skip_ws(text: str, idx: int) -> int:
    n = len(text)
    while idx < n and text[idx].isspace():
        idx += 1
    return idx


def _consume_balanced(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """Consume from opening delimiter at `start`, returning index after matching closer."""
    n = len(text)
    depth = 0
    in_quote = False
    i = start
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if open_ch == "(" and close_ch == ")":
            if ch == "{":
                i = _consume_balanced(text, i, "{", "}")
                continue
            if ch == '"':
                in_quote = not in_quote
                i += 1
                continue
            if in_quote:
                i += 1
                continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise InputFormatError(f"Unclosed {open_ch!r} starting at offset {start} in .bib")


def _consume_bib_value(text: str, idx: int) -> tuple[str, int]:
    """Parse one BibTeX field value expression (including # concatenations)."""
    parts: list[str] = []
    n = len(text)
    while True:
        idx = _skip_ws(text, idx)
        if idx >= n:
            raise InputFormatError("Unexpected EOF while parsing BibTeX field value")
        ch = text[idx]
        if ch == "{":
            end = _consume_balanced(text, idx, "{", "}")
            parts.append(text[idx + 1 : end - 1])
            idx = end
        elif ch == '"':
            i = idx + 1
            brace_depth = 0
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "{":
                    brace_depth += 1
                elif c == "}":
                    if brace_depth == 0:
                        raise InputFormatError(f"Unmatched '}}' inside quoted value at offset {i}")
                    brace_depth -= 1
                elif c == '"' and brace_depth == 0:
                    parts.append(text[idx + 1 : i])
                    idx = i + 1
                    break
                i += 1
            else:
                raise InputFormatError(f"Unclosed quoted value starting at offset {idx}")
        else:
            start = idx
            while idx < n and text[idx] not in ",}#)\n\r":
                if text[idx].isspace():
                    break
                idx += 1
            if idx == start:
                raise InputFormatError(f"Empty BibTeX field value at offset {idx}")
            parts.append(text[start:idx])

        idx = _skip_ws(text, idx)
        if idx < n and text[idx] == "#":
            idx += 1
            continue
        break
    return " ".join(" ".join(parts).split()), idx


def parse_bib(text: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Parse BibTeX/BibLaTeX entries with full brace-balancing; return (entries, duplicate_keys)."""
    entries: dict[str, dict[str, str]] = {}
    duplicates: list[str] = []
    n = len(text)
    idx = 0

    while idx < n:
        ch = text[idx]
        if ch == "%":
            nl = text.find("\n", idx)
            idx = n if nl < 0 else nl + 1
            continue
        if ch != "@":
            idx += 1
            continue

        # Read @entrytype
        type_start = idx + 1
        type_end = type_start
        while type_end < n and (text[type_end].isalnum() or text[type_end] in "_-"):
            type_end += 1
        entry_type = text[type_start:type_end].strip().lower()
        if not entry_type:
            raise InputFormatError(f"Missing BibTeX entry type after '@' at offset {idx}")

        idx = _skip_ws(text, type_end)
        if entry_type == "comment" and (idx >= n or text[idx] not in "{("):
            nl = text.find("\n", idx)
            idx = n if nl < 0 else nl + 1
            continue
        if idx >= n or text[idx] not in "{(":
            raise InputFormatError(f"Expected '{{' or '(' after @{entry_type} at offset {idx}")

        open_delim = text[idx]
        close_delim = "}" if open_delim == "{" else ")"

        if entry_type in {"comment", "preamble", "string"}:
            idx = _consume_balanced(text, idx, open_delim, close_delim)
            continue

        # Normal bibliography entry: consume opening delimiter, key, comma, fields, closing delimiter.
        entry_end = _consume_balanced(text, idx, open_delim, close_delim)
        body = text[idx + 1 : entry_end - 1]
        idx = entry_end

        comma_pos = body.find(",")
        if comma_pos < 0:
            raise InputFormatError(f"Missing ',' after citation key in @{entry_type}")
        key = body[:comma_pos].strip()
        if not key:
            raise InputFormatError(f"Empty citation key in @{entry_type}")

        if key in entries:
            duplicates.append(key)

        fields: dict[str, str] = {"type": entry_type}
        b_idx = comma_pos + 1
        b_len = len(body)
        while b_idx < b_len:
            b_idx = _skip_ws(body, b_idx)
            if b_idx >= b_len:
                break
            if body[b_idx] == "%":
                nl = body.find("\n", b_idx)
                b_idx = b_len if nl < 0 else nl + 1
                continue
            if body[b_idx] == ",":
                b_idx += 1
                continue
            eq_pos = body.find("=", b_idx)
            if eq_pos < 0:
                raise InputFormatError(f"Missing '=' in field of entry {key!r}")
            field_name = body[b_idx:eq_pos].strip().lower()
            if not field_name:
                raise InputFormatError(f"Empty field name in entry {key!r}")
            val, b_idx = _consume_bib_value(body, eq_pos + 1)
            fields[field_name] = val
            b_idx = _skip_ws(body, b_idx)
            if b_idx < b_len:
                if body[b_idx] == ",":
                    b_idx += 1
                elif body[b_idx] == "%":
                    nl = body.find("\n", b_idx)
                    b_idx = b_len if nl < 0 else nl + 1
                else:
                    raise InputFormatError(
                        f"Expected ',' after field {field_name!r} in entry {key!r}"
                    )

        if key not in entries:
            entries[key] = fields

    return entries, list(dict.fromkeys(duplicates))


def extract_tex_citations(tex_text: str) -> list[str]:
    stripped = _strip_tex_comments(tex_text)
    keys: list[str] = []
    for match in _CITE_CMD_RE.finditer(stripped):
        groups_str = match.group(1) or match.group(2)
        for grp in _BRACE_GROUP_RE.finditer(groups_str):
            for part in grp.group(1).split(","):
                k = part.strip()
                if k and k != "*":
                    keys.append(k)
    return list(dict.fromkeys(keys))


def run_bib_check(
    *,
    bib_path: Path,
    tex_files: list[Path],
    verify_doi: bool = False,
    timeout: float = 10.0,
    offline_fixture: Path | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    if not verify_doi and not tex_files:
        raise InputFormatError("--tex-files is required unless --verify-doi is passed")

    bib_text = _read_text(bib_path)
    entries, duplicate_keys = parse_bib(bib_text)

    cited_keys: list[str] = []
    for tex_path in tex_files:
        tex_text = _read_text(tex_path)
        cited_keys.extend(extract_tex_citations(tex_text))
    cited_unique = list(dict.fromkeys(cited_keys))
    missing_keys = [k for k in cited_unique if k not in entries] if tex_files else []

    empty_bib = len(entries) == 0
    base_passed = (not duplicate_keys) and (not missing_keys) and (not empty_bib)
    base_payload: dict[str, Any] = {
        "passed": base_passed,
        "bib_file": str(bib_path),
        "n_entries": len(entries),
        "n_cited_keys": len(cited_unique),
        "duplicate_keys": duplicate_keys,
        "missing_keys": missing_keys,
        "empty_bib": empty_bib,
    }
    if not verify_doi:
        return base_payload

    violations: list[dict[str, Any]] = []
    if empty_bib:
        violations.append({"rule": "empty_bib", "file": str(bib_path), "detail": "BibTeX file has 0 entries"})
    for dup_key in duplicate_keys:
        violations.append({"rule": "duplicate_bib_key", "key": dup_key, "file": str(bib_path)})
    for miss_key in missing_keys:
        violations.append({"rule": "missing_citation_key", "key": miss_key, "file": str(bib_path)})

    try:
        doi_report = verify_bib_dois(
            entries,
            timeout=timeout,
            offline_fixture=offline_fixture,
        )
    except ExtInputError as exc:
        raise InputFormatError(str(exc)) from exc

    violations.extend(doi_report["doi_violations"])
    warnings: list[dict[str, Any]] = list(doi_report["doi_warnings"])
    passed = (len(violations) == 0) and (not strict or len(warnings) == 0)
    return {
        **base_payload,
        "passed": passed,
        "strict": strict,
        "checked_dois": doi_report["checked_dois"],
        "skipped_no_doi": doi_report["skipped_no_doi"],
        "violations": violations,
        "warnings": warnings,
        "doi_results": doi_report["doi_results"],
    }


# ---------------------------------------------------------------------------
# Subcommand 3: svg-check
# ---------------------------------------------------------------------------

_NUMBER_EXTRACT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _parse_svg_numeric(raw: str, context: str) -> float:
    cleaned = raw.strip().rstrip("%").strip()
    m = _NUMBER_EXTRACT_RE.fullmatch(cleaned)
    if m is None:
        raise ValueError(f"{context}: non-numeric value {raw!r}")
    val = float(cleaned)
    if not math.isfinite(val):
        raise ValueError(f"{context}: non-finite value {raw!r}")
    return val


def run_svg_check(
    *, metrics_path: Path, svg_files: list[Path], tol: float, allow_empty: bool = False
) -> dict[str, Any]:
    tol_val = _finite_float(tol, "--tol")
    if tol_val < 0.0:
        raise InputFormatError("--tol must be >= 0")

    raw_metrics = _load_json_dict(metrics_path)
    metrics = _extract_metrics(raw_metrics, default_decimals=6)

    checked_elements = 0
    mismatches: list[dict[str, Any]] = []

    for svg_path in svg_files:
        svg_text = _read_text(svg_path)
        try:
            root = ET.fromstring(svg_text)
        except ET.ParseError as exc:
            raise InputFormatError(f"Malformed SVG XML in {svg_path}: {exc}") from exc

        for elem in root.iter():
            has_series = "data-series" in elem.attrib
            has_metric = "data-metric" in elem.attrib
            has_value = "data-value" in elem.attrib
            if not (has_series or has_metric or has_value):
                continue

            checked_elements += 1
            metric_attr = elem.attrib.get("data-metric", "").strip()
            series_attr = elem.attrib.get("data-series", "").strip()

            lookup_key: str | None = None
            candidates: list[str] = []
            if series_attr and metric_attr:
                candidates.append(f"{series_attr}.{metric_attr}")
            elif metric_attr:
                candidates.append(metric_attr)
            elif series_attr:
                candidates.append(series_attr)

            for cand in candidates:
                if cand in metrics:
                    lookup_key = cand
                    break

            if lookup_key is None:
                mismatches.append(
                    {
                        "file": str(svg_path),
                        "reason": "unknown_metric",
                        "data_series": series_attr or None,
                        "data_metric": metric_attr or None,
                    }
                )
                continue

            raw_val = elem.attrib["data-value"] if has_value else "".join(elem.itertext()).strip()
            try:
                actual = _parse_svg_numeric(raw_val, f"{svg_path} ({lookup_key})")
            except ValueError as exc:
                mismatches.append(
                    {
                        "file": str(svg_path),
                        "metric": lookup_key,
                        "reason": "invalid_value",
                        "detail": str(exc),
                    }
                )
                continue

            expected = metrics[lookup_key][0]
            if not math.isclose(actual, expected, abs_tol=tol_val, rel_tol=0.0):
                mismatches.append(
                    {
                        "file": str(svg_path),
                        "metric": lookup_key,
                        "reason": "value_mismatch",
                        "actual": actual,
                        "expected": expected,
                        "tol": tol_val,
                    }
                )

    if checked_elements == 0 and not allow_empty:
        mismatches.append(
            {
                "file": ", ".join(str(p) for p in svg_files),
                "reason": "no_annotated_elements",
                "detail": (
                    "Found 0 annotated SVG elements (data-series/data-metric/data-value); "
                    "pass --allow-empty to allow empty SVGs."
                ),
            }
        )

    return {
        "passed": len(mismatches) == 0,
        "svg_files_checked": len(svg_files),
        "checked_elements": checked_elements,
        "mismatches": mismatches,
    }


# ---------------------------------------------------------------------------
# Subcommand 4: claim-hygiene
# ---------------------------------------------------------------------------

_SIG_NUMBER_RE = re.compile(r"(?<![0-9.A-Za-z_])\d+(?:\.\d+)?(?![0-9A-Za-z_]|\.[0-9])")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？\n]+|(?<!\d)\.(?!\d)(?=\s|$)|!(?=\s|$)|\?(?=\s|$)")

_EXPLORATORY_POSITIVE_ZH = ("探索性结果", "标为探索性")
_EXPLORATORY_POSITIVE_EN_RE = re.compile(r"\bexploratory\b", re.IGNORECASE)
_EXPLORATORY_PRIMARY_ZH = ("主结果", "主要结果")
_EXPLORATORY_PRIMARY_EN_RE = re.compile(
    r"\b(?:primary|main|confirmatory)\s+results?\b", re.IGNORECASE
)
_EXPLORATORY_PRIMARY_NEGATED_ZH_RE = re.compile(
    r"(?:不|未|并未|不再|非|不是|并非|勿|切勿|严禁|禁止)(?:作为|纳入|列入|计入|算作|视作|视为|当作|当成|归入|归为)?(?:主结果|主要结果)"
)
_EXPLORATORY_PRIMARY_NEGATED_EN_RE = re.compile(
    r"\b(?:"
    r"(?:not|never|no\s+longer)\s+(?:(?:treated|reported|counted|used|included|considered)\s+)?(?:as\s+)?(?:an?\s+|the\s+)?|"
    r"(?:excluded\s+from|outside)\s+(?:the\s+)?|"
    r"non[-\s]+"
    r")(?:primary|main|confirmatory)\s+results?\b",
    re.IGNORECASE,
)
_EXPLORATORY_NEGATED_ZH = (
    "非探索性",
    "不是探索性",
    "并非探索性",
    "不标为探索性",
    "未标为探索性",
)
_EXPLORATORY_NEGATED_EN_RE = re.compile(
    r"\b(?:not\s+(?:an?\s+)?exploratory|no\s+longer\s+(?:an?\s+)?exploratory|non[-\s]+exploratory)\b",
    re.IGNORECASE,
)

_VAGUE_ASCII_WORDS = (
    "strong",
    "weak",
    "hard",
    "easy",
    "trivial",
    "clearly",
    "obviously",
    "vastly",
    "dramatically",
    "huge",
    "massive",
)
_VAGUE_CJK_UNCONDITIONAL = ("强/弱", "难/易", "轻松解决", "不言自明")
_VAGUE_CJK_NEEDS_STAT = ("显著提升", "大幅提升", "明显提升", "极大提升", "显著优于", "明显优于")
_STAT_SUPPORT_RE = re.compile(
    r"(?i)(?:p\s*(?:<|>|=|<=|>=|\\le|\\ge|\\leq|\\geq)\s*0?\.\d+|95%\s*CI|CI\s*[:=\[]|±|\\pm|"
    r"\bt\s*=|\bz\s*=|\bF\s*=|\bOR\s*=|\bp-value\b|置信区间)"
)


def _sig_figs_count(token: str) -> int:
    if "." in token:
        digits = token.replace(".", "").lstrip("0")
        return len(digits)
    return len(token.lstrip("0").rstrip("0"))


def _extract_sig3_numbers(text: str) -> list[str]:
    nums: list[str] = []
    for m in _SIG_NUMBER_RE.finditer(text):
        tok = m.group(0)
        if _sig_figs_count(tok) >= 3:
            nums.append(tok)
    return list(dict.fromkeys(nums))


def _split_sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]


def _looks_like_file_path(item: str) -> bool:
    s = item.strip()
    if not s or "\n" in s or "\r" in s:
        return False
    lower = s.lower()
    if lower.endswith((".bib", ".txt", ".md", ".tex")):
        return True
    if s.startswith(("/", "./", "../", "~/")) or re.match(r"^[A-Za-z]:[\\/]", s):
        return True
    if ("/" in s or "\\" in s) and not any(ch.isspace() for ch in s):
        return True
    return False


def _check_exploration_firewall(
    *,
    explore_files: list[Path],
    frozen_files: list[Path],
    exempt_numbers_raw: list[str],
    bib_text_items: list[str],
) -> list[dict[str, Any]]:
    if not explore_files or not frozen_files:
        raise InputFormatError("--exploration-firewall requires --explore-files and --frozen-files")

    exempt: set[str] = set(_split_csv_or_list(exempt_numbers_raw))
    for item in bib_text_items:
        p = Path(item)
        if p.is_file():
            content = _read_text(p)
        elif p.exists() or _looks_like_file_path(item):
            raise InputFormatError(f"--bib-text file not found or not a regular file: {item}")
        else:
            content = item
        for m in _SIG_NUMBER_RE.finditer(content):
            exempt.add(m.group(0))

    explore_nums: list[str] = []
    for ef in explore_files:
        text = _read_text(ef)
        explore_nums.extend(_extract_sig3_numbers(text))
    candidate_nums = [tok for tok in dict.fromkeys(explore_nums) if tok not in exempt]

    leaks: list[dict[str, Any]] = []
    for ff in frozen_files:
        raw = _read_text(ff)
        body = _strip_tex_comments(raw) if ff.suffix.lower() == ".tex" else raw
        for tok in candidate_nums:
            if re.search(rf"(?<![0-9.A-Za-z_]){re.escape(tok)}(?![0-9A-Za-z_]|\.[0-9])", body):
                leaks.append({"file": str(ff), "rule": "exploration_firewall", "token": tok})
    return leaks


def _sentence_mentions_key(sentence: str, key: str) -> bool:
    needle = f"{{{{result:{key}}}}}"
    if needle in sentence:
        return True
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(key)}(?![A-Za-z0-9_])", sentence) is not None


def _check_exploratory_labels(
    *, draft_files: list[Path], keys_raw: list[str]
) -> list[dict[str, Any]]:
    keys = _split_csv_or_list(keys_raw)
    if not draft_files or not keys:
        raise InputFormatError("--check-exploratory-labels requires --draft-files and --keys")

    draft_texts = [(df, _read_text(df)) for df in draft_files]
    violations: list[dict[str, Any]] = []

    for key in keys:
        total_mentions = 0
        for df, text in draft_texts:
            for sentence in _split_sentences(text):
                if not _sentence_mentions_key(sentence, key):
                    continue
                total_mentions += 1
                primary_check_sentence = _EXPLORATORY_PRIMARY_NEGATED_EN_RE.sub(
                    " ", _EXPLORATORY_PRIMARY_NEGATED_ZH_RE.sub(" ", sentence)
                )
                if any(tok in primary_check_sentence for tok in _EXPLORATORY_PRIMARY_ZH) or _EXPLORATORY_PRIMARY_EN_RE.search(
                    primary_check_sentence
                ):
                    violations.append(
                        {
                            "file": str(df),
                            "rule": "exploratory_labeled_as_primary",
                            "key": key,
                            "sentence": sentence,
                        }
                    )
                elif any(tok in sentence for tok in _EXPLORATORY_NEGATED_ZH) or _EXPLORATORY_NEGATED_EN_RE.search(sentence):
                    violations.append(
                        {
                            "file": str(df),
                            "rule": "exploratory_negated",
                            "key": key,
                            "sentence": sentence,
                        }
                    )
                elif not (
                    any(tok in sentence for tok in _EXPLORATORY_POSITIVE_ZH)
                    or _EXPLORATORY_POSITIVE_EN_RE.search(sentence)
                ):
                    violations.append(
                        {
                            "file": str(df),
                            "rule": "missing_exploratory_marker",
                            "key": key,
                            "sentence": sentence,
                        }
                    )
        if total_mentions == 0:
            violations.append(
                {
                    "file": str(draft_files[0]),
                    "rule": "exploratory_key_unreferenced",
                    "key": key,
                }
            )
    return violations


def _check_vague_words(files: list[Path]) -> list[dict[str, Any]]:
    if not files:
        raise InputFormatError("--check-vague-words requires target files (--files or --draft-files/--frozen-files)")
    violations: list[dict[str, Any]] = []
    for path in files:
        text = _read_text(path)
        for sentence in _split_sentences(text):
            for word in _VAGUE_ASCII_WORDS:
                if re.search(rf"\b{re.escape(word)}\b", sentence, flags=re.IGNORECASE):
                    violations.append(
                        {"file": str(path), "rule": "vague_word", "word": word, "sentence": sentence}
                    )
            for phrase in _VAGUE_CJK_UNCONDITIONAL:
                if phrase in sentence:
                    violations.append(
                        {"file": str(path), "rule": "vague_word", "word": phrase, "sentence": sentence}
                    )
            for phrase in _VAGUE_CJK_NEEDS_STAT:
                if phrase in sentence and not _STAT_SUPPORT_RE.search(sentence):
                    violations.append(
                        {"file": str(path), "rule": "vague_word", "word": phrase, "sentence": sentence}
                    )
    return violations


def run_claim_hygiene(args: argparse.Namespace) -> dict[str, Any]:
    if not (args.exploration_firewall or args.check_exploratory_labels or args.check_vague_words):
        raise InputFormatError(
            "Specify at least one of --exploration-firewall, --check-exploratory-labels, or --check-vague-words"
        )

    violations: list[dict[str, Any]] = []
    if args.exploration_firewall:
        explore_files = [*(args.explore_files or []), *(args.explore_file or [])]
        violations.extend(
            _check_exploration_firewall(
                explore_files=explore_files,
                frozen_files=args.frozen_files or [],
                exempt_numbers_raw=args.exempt_numbers or [],
                bib_text_items=args.bib_text or [],
            )
        )

    if args.check_exploratory_labels:
        violations.extend(
            _check_exploratory_labels(
                draft_files=args.draft_files or [],
                keys_raw=args.keys or [],
            )
        )

    if args.check_vague_words:
        target_files = (
            args.files
            or args.draft_files
            or args.frozen_files
            or []
        )
        violations.extend(_check_vague_words(target_files))

    return {
        "passed": len(violations) == 0,
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Zero-dependency paper, LaTeX, BibTeX, SVG, and claim-hygiene auditor."
    )
    parser.add_argument("--json", action="store_true", dest="json_global", help="Emit JSON output.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # tex-sync
    p_tex = subparsers.add_parser("tex-sync", allow_abbrev=False, help="Generate macros and audit .tex files.")
    p_tex.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_tex.add_argument("--metrics", type=Path, default=None, help="Metrics JSON path.")
    p_tex.add_argument("--tex-files", nargs="+", type=Path, default=[], help="Target .tex files.")
    p_tex.add_argument("--write-macros", type=Path, default=None, help="Output path for numbers.tex.")
    p_tex.add_argument("--decimals", type=int, default=1, help="Default decimal places for generated macros.")
    p_tex.add_argument("--withdrawn-numbers", nargs="+", default=[], help="Withdrawn numeric tokens to block.")
    p_tex.add_argument("--blacklist", type=str, default="TODO,pending,TBD", help="Comma-separated residue tokens.")
    p_tex.add_argument("--strict-table-numbers", action="store_true", help="Flag un-macroed table/result numbers.")

    # bib-check
    p_bib = subparsers.add_parser("bib-check", allow_abbrev=False, help="Verify .bib syntax/duplicates, .tex citations, and optional DOIs.")
    p_bib.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_bib.add_argument("--bib", type=Path, required=True, help="Path to .bib file.")
    p_bib.add_argument("--tex-files", nargs="+", type=Path, default=[], help="Target .tex files.")
    p_bib.add_argument("--verify-doi", action="store_true", help="Verify entry DOIs against CrossRef or offline fixture.")
    p_bib.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout in seconds for CrossRef queries.")
    p_bib.add_argument("--offline-fixture", type=Path, default=None, help="Offline JSON fixture mapping DOI -> CrossRef payload.")
    p_bib.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit 1).")

    # svg-check
    p_svg = subparsers.add_parser("svg-check", allow_abbrev=False, help="Verify annotated SVG values against metrics JSON.")
    p_svg.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_svg.add_argument("--metrics", type=Path, required=True, help="Metrics JSON path.")
    p_svg.add_argument("--svg-files", nargs="+", type=Path, required=True, help="Target .svg files.")
    p_svg.add_argument("--tol", type=float, default=1e-6, help="Absolute comparison tolerance.")
    p_svg.add_argument(
        "--allow-empty",
        action="store_true",
        help="Allow SVGs with zero annotated elements without failing.",
    )

    # svg-layout-check
    p_svg_layout = subparsers.add_parser("svg-layout-check", allow_abbrev=False, help="Audit SVG layout, font sizes, anchors, and safety.")
    p_svg_layout.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_svg_layout.add_argument("--svg-files", nargs="+", type=Path, required=True, help="Target .svg files.")
    p_svg_layout.add_argument("--max-width-mm", type=float, default=183.0, help="Max allowed canvas width in mm.")
    p_svg_layout.add_argument("--min-font-pt", type=float, default=5.0, help="Minimum effective font size in pt.")
    p_svg_layout.add_argument("--max-font-pt", type=float, default=7.0, help="Maximum ordinary font size in pt.")
    p_svg_layout.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit 1).")

    # pdf-text-check
    p_pdf = subparsers.add_parser("pdf-text-check", allow_abbrev=False, help="Audit effective glyph sizes in PDF content streams.")
    p_pdf.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_pdf.add_argument("--pdf-files", nargs="+", type=Path, required=True, help="Target .pdf files.")
    p_pdf.add_argument("--min-font-pt", type=float, default=5.0, help="Minimum effective font size in pt.")
    p_pdf.add_argument("--max-font-pt", type=float, default=7.0, help="Maximum ordinary font size in pt.")
    p_pdf.add_argument("--check-spacing", action="store_true", help="Flag non-zero Tc/Tw character/word spacing.")
    p_pdf.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit 1).")

    # fig-lint
    p_fig = subparsers.add_parser("fig-lint", allow_abbrev=False, help="Static AST/regex preflight for Python plotting scripts.")
    p_fig.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_fig.add_argument("--py-files", nargs="+", type=Path, required=True, help="Target .py plotting files.")
    p_fig.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit 1).")

    # consistency-sweep
    p_cons = subparsers.add_parser("consistency-sweep", allow_abbrev=False, help="Audit numeric precision, rounding drift, terms, and units.")
    p_cons.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_cons.add_argument("--files", nargs="+", type=Path, required=True, help="Target .tex/.md manuscript files.")
    p_cons.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit 1).")

    # claim-hygiene
    p_ch = subparsers.add_parser("claim-hygiene", allow_abbrev=False, help="Exploration firewall, exploratory labels, vague words.")
    p_ch.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_ch.add_argument("--exploration-firewall", action="store_true")
    p_ch.add_argument("--explore-files", nargs="+", type=Path, default=None)
    p_ch.add_argument("--explore-file", nargs="+", type=Path, default=None)
    p_ch.add_argument("--frozen-files", nargs="+", type=Path, default=None)
    p_ch.add_argument("--exempt-numbers", nargs="+", default=None)
    p_ch.add_argument("--bib-text", nargs="+", default=None)
    p_ch.add_argument("--check-exploratory-labels", action="store_true")
    p_ch.add_argument("--draft-files", nargs="+", type=Path, default=None)
    p_ch.add_argument("--keys", nargs="+", default=None)
    p_ch.add_argument("--check-vague-words", action="store_true")
    p_ch.add_argument("--files", nargs="+", type=Path, default=None)

    return parser


def _emit(payload: dict[str, Any], *, use_json: bool) -> None:
    if use_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        status = "PASS" if payload.get("passed") else "FAIL"
        print(f"[{status}] " + ", ".join(f"{k}={v}" for k, v in payload.items() if k != "passed"))


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    use_json = bool(args.json_global or getattr(args, "json_sub", False))

    try:
        if args.subcommand == "tex-sync":
            res = run_tex_sync(
                metrics_path=args.metrics,
                tex_files=args.tex_files,
                write_macros=args.write_macros,
                decimals=args.decimals,
                withdrawn_raw=args.withdrawn_numbers,
                blacklist_raw=args.blacklist,
                strict_table_numbers=args.strict_table_numbers,
            )
        elif args.subcommand == "bib-check":
            res = run_bib_check(
                bib_path=args.bib,
                tex_files=args.tex_files,
                verify_doi=args.verify_doi,
                timeout=args.timeout,
                offline_fixture=args.offline_fixture,
                strict=args.strict,
            )
        elif args.subcommand == "svg-check":
            res = run_svg_check(
                metrics_path=args.metrics,
                svg_files=args.svg_files,
                tol=args.tol,
                allow_empty=args.allow_empty,
            )
        elif args.subcommand == "svg-layout-check":
            res = run_svg_layout_check(
                svg_files=args.svg_files,
                max_width_mm=args.max_width_mm,
                min_font_pt=args.min_font_pt,
                max_font_pt=args.max_font_pt,
                strict=args.strict,
            )
        elif args.subcommand == "pdf-text-check":
            res = run_pdf_text_check(
                pdf_files=args.pdf_files,
                min_font_pt=args.min_font_pt,
                max_font_pt=args.max_font_pt,
                check_spacing=args.check_spacing,
                strict=args.strict,
            )
        elif args.subcommand == "fig-lint":
            res = run_fig_lint(
                py_files=args.py_files,
                strict=args.strict,
            )
        elif args.subcommand == "consistency-sweep":
            res = run_consistency_sweep(
                files=args.files,
                strict=args.strict,
            )
        elif args.subcommand == "claim-hygiene":
            res = run_claim_hygiene(args)
        else:
            raise InputFormatError(f"Unknown subcommand: {args.subcommand}")

        _emit(res, use_json=use_json)
        return 0 if res["passed"] else 1

    except (InputFormatError, ExtInputError) as exc:
        if use_json:
            print(json.dumps({"passed": False, "error": str(exc)}, indent=2, ensure_ascii=False, allow_nan=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
