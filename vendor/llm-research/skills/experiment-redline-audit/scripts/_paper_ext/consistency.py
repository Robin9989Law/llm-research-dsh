"""Manuscript numeric precision, rounding drift, terminology, and unit consistency sweep.

Adapted from Yuan1z0825/nature-skills (commit 3f036d8, Apache-2.0)
``skills/nature-shared/scripts/check_consistency.py``.

Modifications for ``audit_paper.py``:
  - Excludes pure integers, 4-digit years, structural references
    (``\\section``/``Section``/``Figure``/``Fig.``/``Table``/``Eq.``/``Appendix``),
    version strings (``vX.Y``), and ``p <`` statistical thresholds from numeric
    precision checks to avoid false positives.
  - Adds time unit mixing (``ms`` vs ``s``) alongside length units
    (``um``/``mm``/``cm``/``m``).
  - Adds ``ROUNDING_PRECISION_DRIFT`` warning detection via
    ``Decimal.quantize(..., rounding=ROUND_HALF_UP)`` for decimal numbers whose
    lower-precision representation has >= 2 decimal places.
  - Emits unified ``violations`` / ``warnings`` schema.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable

from _paper_ext import ExtInputError, build_result, read_utf8_text

DEFAULT_TERM_GROUPS: dict[str, tuple[str, ...]] = {
    "self-reference": ("this study", "this work", "this paper", "this article"),
    "standard-deviation": ("standard deviation", "SD", "Std"),
}

_UNIT_FACTORS: dict[str, tuple[str, Decimal]] = {
    "um": ("length", Decimal("0.000001")),
    "mm": ("length", Decimal("0.001")),
    "cm": ("length", Decimal("0.01")),
    "m": ("length", Decimal("1")),
    "ms": ("time", Decimal("0.001")),
    "s": ("time", Decimal("1")),
}

_PRECISION_EXCLUSION_PATTERNS = (
    # Structural section/figure/table/equation references
    re.compile(
        r"(?i)\b(?:Table|Fig\.?|Figure|Section|Sec\.?|Eq\.?|Equation|Appendix|"
        r"Algorithm|Step|Theorem|Lemma|Proposition|Line|Ref\.?)\s+[A-Za-z]?\d+(?:\.\d+)*"
    ),
    re.compile(r"\\(?:section|subsection|subsubsection|paragraph|chapter|cite[a-zA-Z]*|ref|eqref|label)\*?(?:\[[^\]]*\])*\{[^{}]*\}"),
    # Version / model identifiers like v0.11, v1.2.3, Qwen2.5, Llama-3.1-8B
    re.compile(r"\bv\d+(?:\.\d+)+\b", re.IGNORECASE),
    re.compile(r"\b[A-Za-z]+[-_.]?\d+(?:\.\d+)+[A-Za-z0-9._-]*\b"),
    # Statistical thresholds: p < 0.05, $p$ < 0.05, alpha = 0.050, q <= 0.01
    re.compile(
        r"(?i)(?<![A-Za-z])\$?\s*(?:p(?:\$?-value)?|q(?:\$?-value)?|\\?alpha|fdr)\s*\$?\s*"
        r"(?:<=|>=|<|>|=|\\leq|\\geq|\\le|\\ge|\\approx|\\sim)\s*\$?\s*[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    ),
    # Scientific notation literals like 1.0e-4
    re.compile(r"(?<![A-Za-z0-9_.])[+-]?\d+(?:\.\d+)?[eE][+-]?\d+(?![A-Za-z0-9_.])"),
    # Years (1900-2099)
    re.compile(r"(?<![0-9.])(?:19|20)\d{2}(?![0-9.])"),
)

# Strictly decimal tokens (containing `.`) to exclude pure integers from precision drift.
_DECIMAL_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])([+-]?\d+\.\d+)(?![A-Za-z0-9_]|\.\d)")

# Case-sensitive unit matching: mM (millimolar) must not read as mm; m/s must not read as m.
_UNIT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_.])([+-]?(?:\d+\.\d+|\d+))\s*(?:\\,\s*)?"
    r"(?:\\(?:mathrm|text)\s*\{\s*)?(μm|µm|um|mm|cm|m|ms|s)(?:\s*\})?(?![A-Za-z0-9_/])"
)
_DECADE_RE = re.compile(r"^(?:19|20)\d{2}s$")


@dataclass(frozen=True)
class _Occurrence:
    path: Path
    line: int
    value: str

    def label(self) -> str:
        return f"{self.path}:{self.line}: {self.value}"


_SD_DEF_RE = re.compile(r"(?<![\w-])standard\s+deviation\s*\(\s*SD\s*\)(?![\w-])", re.IGNORECASE)


def _visible_lines(text: str, *, strip_tex_comments: bool = True) -> Iterable[tuple[int, str]]:
    """Yield (1-based line_number, line) stripping Markdown code fences and optional TeX % comments."""
    in_fence = False
    fence_marker = ""
    for line_no, raw_line in enumerate(text.splitlines(), 1):
        stripped = raw_line.lstrip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence_marker = stripped[:3]
            continue
        if in_fence:
            if stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            continue
        out_line = re.sub(r"(?<!\\)((?:\\\\)*)%.*$", r"\1", raw_line) if strip_tex_comments else raw_line
        yield line_no, out_line


def _mask_precision_exclusions(line: str) -> str:
    masked = line
    for pat in _PRECISION_EXCLUSION_PATTERNS:
        masked = pat.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def _decimal_places(token: str) -> int:
    unsigned = token.lstrip("+-")
    return len(unsigned.partition(".")[2]) if "." in unsigned else 0


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(phrase).replace(r"\ ", r"\s+")
    prefix = r"(?<![\w-])" if phrase[0].isalnum() else ""
    suffix = r"(?![\w-])" if phrase[-1].isalnum() else ""
    return re.compile(prefix + escaped + suffix, re.IGNORECASE)


def _has_valid_sd_acronym_intro(sources: dict[Path, str]) -> bool:
    """Return True when 'SD' only appears alongside/after 'standard deviation (SD)'."""
    sd_def_spans: list[tuple[int, int, int, int]] = []
    phrase_spans: list[tuple[int, int, int, int]] = []
    sd_starts: list[tuple[int, int, int]] = []
    phrase_pat = _phrase_pattern("standard deviation")
    sd_pat = _phrase_pattern("SD")

    for file_idx, (path, text) in enumerate(sources.items()):
        is_tex = path.suffix.lower() == ".tex"
        for line_no, line in _visible_lines(text, strip_tex_comments=is_tex):
            for m in _SD_DEF_RE.finditer(line):
                sd_def_spans.append((file_idx, line_no, m.start(), m.end()))
            for m in phrase_pat.finditer(line):
                phrase_spans.append((file_idx, line_no, m.start(), m.end()))
            for m in sd_pat.finditer(line):
                sd_starts.append((file_idx, line_no, m.start()))

    if not sd_def_spans or not phrase_spans or not sd_starts:
        return False
    first_def = (sd_def_spans[0][0], sd_def_spans[0][1], sd_def_spans[0][2])
    if any(pos < first_def for pos in sd_starts):
        return False
    for fi, li, ps, pe in phrase_spans:
        if not any(fi == df and li == dl and ds <= ps and pe <= de for df, dl, ds, de in sd_def_spans):
            return False
    return True


def _check_term_groups(sources: dict[Path, str]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for group_name, variants in DEFAULT_TERM_GROUPS.items():
        present: list[tuple[str, list[_Occurrence]]] = []
        for variant in variants:
            pat = _phrase_pattern(variant)
            occs: list[_Occurrence] = []
            for path, text in sources.items():
                is_tex = path.suffix.lower() == ".tex"
                for line_no, line in _visible_lines(text, strip_tex_comments=is_tex):
                    for m in pat.finditer(line):
                        occs.append(_Occurrence(path, line_no, m.group(0)))
            if occs:
                present.append((variant, occs))
        if group_name == "standard-deviation":
            present_names = {v for v, _ in present}
            if {"standard deviation", "SD"} <= present_names and _has_valid_sd_acronym_intro(sources):
                merged_occs = [
                    occ for v, items in present if v in {"standard deviation", "SD"} for occ in items
                ]
                present = [
                    ("standard deviation / SD", merged_occs),
                    *[(v, items) for v, items in present if v not in {"standard deviation", "SD"}],
                ]
        if len(present) < 2:
            continue
        counts = ", ".join(f"{v}={len(items)}" for v, items in present)
        evidence = [occ.label() for _, items in present for occ in items[:3]]
        violations.append(
            {
                "rule": "TERM_VARIANTS_PRESENT",
                "group": group_name,
                "variants": [v for v, _ in present],
                "message": f"term group '{group_name}' mixes variants: {counts}",
                "evidence": evidence,
            }
        )
    return violations


def _check_numeric_precision_and_rounding(
    sources: dict[Path, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # exact_groups[Decimal_value][places] -> list[_Occurrence]
    exact_groups: dict[Decimal, dict[int, list[_Occurrence]]] = {}
    # distinct_tokens[(Decimal_value, places)] -> list[_Occurrence]
    distinct_tokens: dict[tuple[Decimal, int], list[_Occurrence]] = {}

    for path, text in sources.items():
        for line_no, line in _visible_lines(text, strip_tex_comments=(path.suffix.lower() == ".tex")):
            masked = _mask_precision_exclusions(line)
            for m in _DECIMAL_TOKEN_RE.finditer(masked):
                token = m.group(1)
                try:
                    val = Decimal(token)
                except InvalidOperation:
                    continue
                places = _decimal_places(token)
                occ = _Occurrence(path, line_no, token)
                exact_groups.setdefault(val, {}).setdefault(places, []).append(occ)
                distinct_tokens.setdefault((val, places), []).append(occ)

    violations: list[dict[str, Any]] = []
    for val, prec_map in exact_groups.items():
        if len(prec_map) < 2:
            continue
        summary = ", ".join(
            f"{places}dp={len(items)}" for places, items in sorted(prec_map.items())
        )
        evidence = [occ.label() for _, items in sorted(prec_map.items()) for occ in items[:3]]
        violations.append(
            {
                "rule": "NUMERIC_PRECISION_VARIANT",
                "value": str(val),
                "precisions": sorted(prec_map.keys()),
                "message": f"numeric value {val} appears with inconsistent trailing-zero precisions: {summary}",
                "evidence": evidence,
            }
        )

    warnings: list[dict[str, Any]] = []
    items = sorted(distinct_tokens.items(), key=lambda kv: (kv[0][1], kv[0][0]))
    seen_pairs: set[tuple[Decimal, int, Decimal, int]] = set()
    for i in range(len(items)):
        (val_a, places_a), occs_a = items[i]
        for j in range(i + 1, len(items)):
            (val_b, places_b), occs_b = items[j]
            if val_a == val_b or places_a == places_b:
                continue
            if places_a < places_b:
                low_val, low_places, low_occs = val_a, places_a, occs_a
                high_val, high_places, high_occs = val_b, places_b, occs_b
            else:
                low_val, low_places, low_occs = val_b, places_b, occs_b
                high_val, high_places, high_occs = val_a, places_a, occs_a

            if low_places < 2:
                continue
            quant = Decimal(10) ** (-low_places)
            if high_val.quantize(quant, rounding=ROUND_HALF_UP) == low_val:
                pair_key = (low_val, low_places, high_val, high_places)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                evidence = [o.label() for o in low_occs[:2]] + [o.label() for o in high_occs[:2]]
                warnings.append(
                    {
                        "rule": "ROUNDING_PRECISION_DRIFT",
                        "low_value": low_occs[0].value,
                        "high_value": high_occs[0].value,
                        "low_places": low_places,
                        "high_places": high_places,
                        "message": (
                            f"{high_occs[0].value} rounds (ROUND_HALF_UP) to {low_occs[0].value} "
                            f"at {low_places} decimal places; verify whether these represent the same metric"
                        ),
                        "evidence": evidence,
                    }
                )

    return violations, warnings


def _normalize_unit(raw_unit: str) -> str:
    return "um" if raw_unit in {"μm", "µm"} else raw_unit


def _check_equivalent_units(sources: dict[Path, str]) -> list[dict[str, Any]]:
    # buckets[category][canonical_scalar][unit] -> list[_Occurrence]
    buckets: dict[str, dict[Decimal, dict[str, list[_Occurrence]]]] = {}
    for path, text in sources.items():
        for line_no, line in _visible_lines(text, strip_tex_comments=(path.suffix.lower() == ".tex")):
            for m in _UNIT_PATTERN.finditer(line):
                if _DECADE_RE.match(m.group(0).strip()):
                    continue
                num_str, raw_unit = m.groups()
                unit = _normalize_unit(raw_unit)
                category, factor = _UNIT_FACTORS[unit]
                try:
                    canonical = Decimal(num_str) * factor
                except InvalidOperation:
                    continue
                buckets.setdefault(category, {}).setdefault(canonical, {}).setdefault(unit, []).append(
                    _Occurrence(path, line_no, m.group(0))
                )

    violations: list[dict[str, Any]] = []
    for category, scalar_map in buckets.items():
        base_unit = "m" if category == "length" else "s"
        for canonical, unit_map in scalar_map.items():
            if len(unit_map) < 2:
                continue
            counts = ", ".join(f"{u}={len(items)}" for u, items in sorted(unit_map.items()))
            evidence = [occ.label() for _, items in sorted(unit_map.items()) for occ in items[:3]]
            violations.append(
                {
                    "rule": "EQUIVALENT_UNIT_VARIANT",
                    "category": category,
                    "canonical_value": f"{canonical} {base_unit}",
                    "units": sorted(unit_map.keys()),
                    "message": f"equivalent {category} {canonical} {base_unit} mixes units: {counts}",
                    "evidence": evidence,
                }
            )
    return violations


def run_consistency_sweep(*, files: list[Path], strict: bool = False) -> dict[str, Any]:
    if not files:
        raise ExtInputError("Specify at least one file via --files")

    sources: dict[Path, str] = {}
    for path in files:
        sources[path] = read_utf8_text(path)

    violations: list[dict[str, Any]] = []
    violations.extend(_check_term_groups(sources))
    num_violations, warnings = _check_numeric_precision_and_rounding(sources)
    violations.extend(num_violations)
    violations.extend(_check_equivalent_units(sources))

    return build_result(
        violations=violations,
        warnings=warnings,
        strict=strict,
        files_checked=len(files),
        files=[str(p) for p in files],
    )
