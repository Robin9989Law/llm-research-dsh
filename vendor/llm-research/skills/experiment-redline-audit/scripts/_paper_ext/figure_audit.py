"""SVG layout/security audit, PDF content-stream font audit, and Python figure linter.

Adapted from Yuan1z0825/nature-skills (commit 3f036d8, Apache-2.0):
  - ``skills/nature-figure/scripts/audit_svg_schematic.py``
  - ``skills/nature-figure/scripts/audit_pdf_text.py``
  - ``skills/nature-figure/scripts/validate_figure.py`` (incorporates ideas from
    the Apache-2.0 ``academic-figure-skill`` QA workflow)

Modifications for ``audit_paper.py``:
  - Fixed missing ``import math`` in SVG ``rotate(...)`` matrix calculation.
  - Unified ``violations`` (FAIL) and ``warnings`` (WARN / ``--strict`` FAIL)
    output schemas using pure Python stdlib.
  - Tuned Python ``fig-lint`` rules to separate hard redlines (syntax error,
    jet/rainbow/hsv colormaps, explicit low DPI < 300, explicit non-editable
    vector fonttype) from warnings (missing fonttype rcParams on savefig,
    PNG-only export, missing uncertainty encoding, unguarded np.interp,
    unlogged .dropna()/.sample(), unanchored rotation, white-box bbox masks).
"""

from __future__ import annotations

import ast
import math
import re
import zlib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from _paper_ext import ExtInputError, build_result, read_raw_bytes, read_utf8_text

# ---------------------------------------------------------------------------
# Subcommand 2: svg-layout-check
# ---------------------------------------------------------------------------

_PT_PER_UNIT: dict[str, float | None] = {
    "pt": 1.0,
    "px": 0.75,
    "mm": 72.0 / 25.4,
    "cm": 72.0 / 2.54,
    "in": 72.0,
    "": None,
}
_SVG_NUM_RE_SRC = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?"
_SVG_LENGTH_RE = re.compile(rf"^\s*({_SVG_NUM_RE_SRC})\s*(pt|px|mm|cm|in)?\s*$")
_SVG_TRANSFORM_RE = re.compile(r"(translate|scale|rotate|matrix)\s*\(([^)]*)\)")
_SVG_FORBIDDEN = {
    "script": "violation",
    "foreignObject": "violation",
    "linearGradient": "warning",
    "radialGradient": "warning",
    "filter": "warning",
}
_Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _validate_positive_finite(val: float, name: str) -> float:
    if isinstance(val, bool) or not math.isfinite(val) or val <= 0.0:
        raise ExtInputError(f"{name} must be a positive finite number, got {val!r}")
    return float(val)


def _svg_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _svg_parse_length(value: str | None) -> tuple[float, str] | None:
    match = _SVG_LENGTH_RE.match(value or "")
    return (float(match.group(1)), match.group(2) or "") if match else None


def _svg_style_value(element: ET.Element, name: str) -> str | None:
    style = element.get("style") or ""
    for part in style.split(";"):
        key, _, value = part.partition(":")
        if key.strip() == name:
            return value.strip()
    return element.get(name)


def _svg_multiply(first: _Matrix, second: _Matrix) -> _Matrix:
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _svg_transform_matrix(element: ET.Element) -> _Matrix:
    result = _IDENTITY
    for kind, args in _SVG_TRANSFORM_RE.findall(element.get("transform") or ""):
        nums = [float(v) for v in re.findall(_SVG_NUM_RE_SRC, args)]
        if kind == "translate" and nums:
            local_m: _Matrix = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif kind == "scale" and nums:
            local_m = (nums[0], 0.0, 0.0, nums[1] if len(nums) > 1 else nums[0], 0.0, 0.0)
        elif kind == "rotate" and nums:
            angle = math.radians(nums[0])
            cos_v, sin_v = math.cos(angle), math.sin(angle)
            local_m = (cos_v, sin_v, -sin_v, cos_v, 0.0, 0.0)
            if len(nums) >= 3:
                shift: _Matrix = (1.0, 0.0, 0.0, 1.0, nums[1], nums[2])
                back: _Matrix = (1.0, 0.0, 0.0, 1.0, -nums[1], -nums[2])
                local_m = _svg_multiply(_svg_multiply(shift, local_m), back)
        elif kind == "matrix" and len(nums) >= 6:
            local_m = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
        else:
            continue
        result = _svg_multiply(result, local_m)
    return result


def _svg_matrix_scale(matrix: _Matrix) -> float:
    return abs(matrix[0] * matrix[3] - matrix[1] * matrix[2]) ** 0.5


def _svg_first_number(value: str | None) -> float | None:
    found = re.findall(_SVG_NUM_RE_SRC, value or "")
    return float(found[0]) if found else None


def _svg_canvas_scale(root: ET.Element) -> tuple[float, float | None, bool, bool]:
    """Return (pt_per_user_unit, width_pt, units_known, has_width_attr)."""
    view_box = [float(n) for n in re.findall(_SVG_NUM_RE_SRC, root.get("viewBox") or "")]
    raw_width = (root.get("width") or "").strip()
    width = _svg_parse_length(raw_width)
    view_width = view_box[2] if len(view_box) == 4 and view_box[2] > 0 else None
    if width and _PT_PER_UNIT.get(width[1]):
        factor = _PT_PER_UNIT[width[1]] or 1.0
        width_pt = width[0] * factor
        return (width_pt / view_width if view_width else factor), width_pt, True, True
    if view_width:
        return 1.0, view_width, False, bool(raw_width)
    return 1.0, None, False, bool(raw_width)


def _audit_single_svg(
    svg_path: Path,
    *,
    max_width_mm: float,
    min_font_pt: float,
    max_font_pt: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    data = read_raw_bytes(svg_path)
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    fstr = str(svg_path)

    if not data.strip():
        raise ExtInputError(f"Empty SVG XML in {svg_path}")

    lower_data = data.lower()
    if b"<!doctype" in lower_data or b"<!entity" in lower_data:
        violations.append(
            {
                "file": fstr,
                "rule": "svg_dtd_or_entity",
                "detail": "DTD or entity declarations are forbidden in SVG",
            }
        )
        return violations, warnings, {"file": fstr, "auditable": False}

    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ExtInputError(f"Malformed SVG XML in {svg_path}: {exc}") from exc

    if _svg_local(root.tag) != "svg":
        violations.append(
            {"file": fstr, "rule": "invalid_svg_root", "detail": f"Root tag is <{_svg_local(root.tag)}>, expected <svg>"}
        )
        return violations, warnings, {"file": fstr, "auditable": False}

    unit_scale, width_pt, units_known, has_width_attr = _svg_canvas_scale(root)
    if not has_width_attr:
        warnings.append(
            {"file": fstr, "rule": "svg_missing_width", "detail": "Missing width attribute on <svg>"}
        )
    elif not units_known:
        warnings.append(
            {
                "file": fstr,
                "rule": "svg_missing_length_units",
                "detail": "SVG width lacks a physical unit (pt/mm/cm/in/px); assuming 1 user unit = 1 pt",
            }
        )

    width_mm = (width_pt * 25.4 / 72.0) if width_pt is not None else None
    if width_mm is None:
        warnings.append(
            {"file": fstr, "rule": "svg_unknown_canvas_size", "detail": "No width or viewBox; final physical size unknown"}
        )
    elif width_mm > max_width_mm + 1e-4:
        violations.append(
            {
                "file": fstr,
                "rule": "svg_width_exceeds_max",
                "width_mm": round(width_mm, 3),
                "max_width_mm": max_width_mm,
                "detail": f"Canvas width {width_mm:.2f} mm exceeds max {max_width_mm:g} mm",
            }
        )

    view_box = [float(n) for n in re.findall(_SVG_NUM_RE_SRC, root.get("viewBox") or "")]
    sizes: list[float] = []
    text_count = 0

    def check_text(
        element: ET.Element,
        label: str,
        matrix: _Matrix,
        font_size: float | None,
        *,
        anchor: bool,
        anchor_xy: tuple[float, float] | None = None,
    ) -> None:
        nonlocal text_count
        text_count += 1
        snippet = label[:40]
        if font_size is None:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "svg_missing_font_size",
                    "text": snippet,
                    "detail": f"font-size not set for {snippet!r}",
                }
            )
        else:
            effective = font_size * _svg_matrix_scale(matrix) * unit_scale
            sizes.append(effective)
            if effective < min_font_pt - 1e-6:
                violations.append(
                    {
                        "file": fstr,
                        "rule": "svg_font_too_small",
                        "text": snippet,
                        "size_pt": round(effective, 4),
                        "min_font_pt": min_font_pt,
                    }
                )
            elif effective > max_font_pt + 1e-6:
                warnings.append(
                    {
                        "file": fstr,
                        "rule": "svg_font_too_large",
                        "text": snippet,
                        "size_pt": round(effective, 4),
                        "max_font_pt": max_font_pt,
                    }
                )

        if anchor and len(view_box) == 4:
            if anchor_xy is not None:
                x_val, y_val = anchor_xy
            else:
                x_raw = _svg_first_number(element.get("x"))
                y_raw = _svg_first_number(element.get("y"))
                x_val = x_raw if x_raw is not None else 0.0
                y_val = y_raw if y_raw is not None else 0.0
            px = matrix[0] * x_val + matrix[2] * y_val + matrix[4]
            py = matrix[1] * x_val + matrix[3] * y_val + matrix[5]
            vx, vy, vw, vh = view_box
            if not (vx - 1e-6 <= px <= vx + vw + 1e-6 and vy - 1e-6 <= py <= vy + vh + 1e-6):
                violations.append(
                    {
                        "file": fstr,
                        "rule": "svg_text_off_canvas",
                        "text": snippet,
                        "x": round(px, 3),
                        "y": round(py, 3),
                        "viewBox": view_box,
                    }
                )

    def declared_size(element: ET.Element, inherited: float | None) -> float | None:
        length = _svg_parse_length(_svg_style_value(element, "font-size"))
        if not length:
            return inherited
        unit_pt = _PT_PER_UNIT.get(length[1])
        return length[0] * (unit_pt / unit_scale if unit_pt else 1.0)

    def walk(
        element: ET.Element,
        matrix: _Matrix,
        font_size: float | None,
        parent_tag: str,
        inherited_xy: tuple[float, float] = (0.0, 0.0),
        parent_anchor_checked: bool = False,
    ) -> None:
        tag = _svg_local(element.tag)
        if tag in _SVG_FORBIDDEN:
            kind = _SVG_FORBIDDEN[tag]
            entry = {
                "file": fstr,
                "rule": "forbidden_svg_element" if kind == "violation" else "risky_svg_element",
                "tag": tag,
                "detail": f"<{tag}> is not allowed in publication schematics",
            }
            if kind == "violation":
                violations.append(entry)
            else:
                warnings.append(entry)

        for key, value in element.attrib.items():
            if _svg_local(key) == "href":
                href = value.strip()
                if href and not (href.startswith("#") or href.startswith("data:")):
                    violations.append(
                        {
                            "file": fstr,
                            "rule": "svg_external_href",
                            "href": href[:120],
                        }
                    )

        next_matrix = _svg_multiply(matrix, _svg_transform_matrix(element))
        own_size = declared_size(element, font_size)
        cur_x = _svg_first_number(element.get("x"))
        cur_y = _svg_first_number(element.get("y"))
        eff_xy = (
            cur_x if cur_x is not None else inherited_xy[0],
            cur_y if cur_y is not None else inherited_xy[1],
        )
        has_own_xy = cur_x is not None or cur_y is not None
        label = "".join(element.itertext()).strip()
        child_anchor_checked = False
        if tag == "text":
            if not label:
                warnings.append(
                    {"file": fstr, "rule": "svg_empty_text", "detail": "Empty <text> element found"}
                )
            else:
                sized_children = any(
                    _svg_local(child.tag) == "tspan" and _svg_style_value(child, "font-size")
                    for child in element.iter()
                )
                if own_size is not None or not sized_children:
                    check_text(element, label, next_matrix, own_size, anchor=True, anchor_xy=eff_xy)
                    child_anchor_checked = True
        elif tag == "tspan" and label:
            if parent_tag != "text":
                check_text(element, label, next_matrix, own_size, anchor=True, anchor_xy=eff_xy)
            elif _svg_style_value(element, "font-size"):
                should_anchor = (not parent_anchor_checked) or has_own_xy
                check_text(
                    element,
                    label,
                    next_matrix,
                    own_size,
                    anchor=should_anchor,
                    anchor_xy=eff_xy,
                )

        for child in element:
            walk(child, next_matrix, own_size, tag, eff_xy, child_anchor_checked)

    walk(root, _IDENTITY, None, "")
    if text_count == 0:
        warnings.append(
            {"file": fstr, "rule": "svg_no_text_found", "detail": "No non-empty <text> elements found"}
        )

    meta = {
        "file": fstr,
        "auditable": True,
        "width_mm": round(width_mm, 3) if width_mm is not None else None,
        "text_count": text_count,
        "min_font_pt": round(min(sizes), 4) if sizes else None,
        "max_font_pt": round(max(sizes), 4) if sizes else None,
    }
    return violations, warnings, meta


def run_svg_layout_check(
    *,
    svg_files: list[Path],
    max_width_mm: float = 183.0,
    min_font_pt: float = 5.0,
    max_font_pt: float = 7.0,
    strict: bool = False,
) -> dict[str, Any]:
    if not svg_files:
        raise ExtInputError("Specify at least one SVG file via --svg-files")
    max_width_mm = _validate_positive_finite(max_width_mm, "--max-width-mm")
    min_font_pt = _validate_positive_finite(min_font_pt, "--min-font-pt")
    max_font_pt = _validate_positive_finite(max_font_pt, "--max-font-pt")
    if max_font_pt < min_font_pt:
        raise ExtInputError("--max-font-pt must be >= --min-font-pt")

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    file_summaries: list[dict[str, Any]] = []
    for path in svg_files:
        v, w, meta = _audit_single_svg(
            path,
            max_width_mm=max_width_mm,
            min_font_pt=min_font_pt,
            max_font_pt=max_font_pt,
        )
        violations.extend(v)
        warnings.extend(w)
        file_summaries.append(meta)

    return build_result(
        violations=violations,
        warnings=warnings,
        strict=strict,
        svg_files_checked=len(svg_files),
        files=file_summaries,
        thresholds={
            "max_width_mm": max_width_mm,
            "min_font_pt": min_font_pt,
            "max_font_pt": max_font_pt,
        },
    )


# ---------------------------------------------------------------------------
# Subcommand 3: pdf-text-check
# ---------------------------------------------------------------------------

_PDF_STREAM_START_RE = re.compile(rb"stream\r?\n")
_PDF_TOKEN_RE = re.compile(
    rb"%[^\r\n]*"
    rb"|\((?:\\.|[^\\()])*\)"
    rb"|\("
    rb"|<<|>>|<[0-9A-Fa-f\s]*>"
    rb"|[\[\]]"
    rb"|/[^\s/<>\[\]()%]*"
    rb"|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?"
    rb"|[^\s/<>\[\]()%]+",
    re.S,
)
_PDF_NUMBER_RE = re.compile(rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?$")
_PDF_SHOW_OPS = {b"Tj", b"TJ", b"'", b'"'}
_PDF_IMAGE_SUBTYPE_RE = re.compile(rb"/Subtype\s*/Image\b")


def _scan_pdf_literal_string(buf: bytes, start: int) -> int:
    """Scan a PDF literal string starting at '(' while balancing nested parentheses."""
    i = start + 1
    n = len(buf)
    depth = 1
    while i < n and depth > 0:
        b = buf[i]
        if b == 92:  # '\\'
            i += 2
            continue
        if b == 40:  # '('
            depth += 1
        elif b == 41:  # ')'
            depth -= 1
        i += 1
    return i


def _iter_pdf_tokens(buf: bytes) -> list[tuple[int, int, bytes]]:
    tokens: list[tuple[int, int, bytes]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        match = _PDF_TOKEN_RE.search(buf, pos)
        if not match:
            break
        tok = match.group(0)
        if tok == b"(":
            end_pos = _scan_pdf_literal_string(buf, match.start())
            tokens.append((match.start(), end_pos, buf[match.start() : end_pos]))
            pos = end_pos
        else:
            tokens.append((match.start(), match.end(), tok))
            pos = match.end()
    return tokens


def _extract_stream_dictionary(header: bytes) -> bytes:
    """Return the outermost << ... >> stream dictionary immediately preceding 'stream'."""
    stack: list[int] = []
    last_dict: tuple[int, int] | None = None
    for start, end, tok in _iter_pdf_tokens(header):
        if tok.startswith(b"%"):
            continue
        if tok == b"<<":
            stack.append(start)
        elif tok == b">>" and stack:
            open_start = stack.pop()
            if not stack:
                last_dict = (open_start, end)
    if last_dict is not None:
        return header[last_dict[0] : last_dict[1]]
    if stack:
        return header[stack[0] :]
    return header


def _pdf_multiply(first: _Matrix, second: _Matrix) -> _Matrix:
    a1, b1, c1, d1, e1, f1 = first
    a2, b2, c2, d2, e2, f2 = second
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _pdf_matrix_scale(matrix: _Matrix) -> float:
    return abs(matrix[0] * matrix[3] - matrix[1] * matrix[2]) ** 0.5


def _decoded_pdf_streams(data: bytes) -> tuple[list[bytes], list[str]]:
    streams: list[bytes] = []
    decode_warnings: list[str] = []
    cursor = 0
    stream_number = 0
    while True:
        match = _PDF_STREAM_START_RE.search(data, cursor)
        if not match:
            break
        stream_number += 1
        end = data.find(b"endstream", match.end())
        if end < 0:
            decode_warnings.append(f"stream {stream_number} missing endstream marker")
            break
        payload = data[match.end() : end]
        header_start = max(cursor, match.start() - 65536)
        dictionary = _extract_stream_dictionary(data[header_start : match.start()])
        if _PDF_IMAGE_SUBTYPE_RE.search(dictionary):
            cursor = end + len(b"endstream")
            continue
        if b"/FlateDecode" in dictionary:
            try:
                payload = zlib.decompress(payload)
            except zlib.error as exc:
                decode_warnings.append(f"stream {stream_number} FlateDecode failed: {exc}")
                cursor = end + len(b"endstream")
                continue
        elif b"/Filter" in dictionary:
            decode_warnings.append(f"stream {stream_number} uses unsupported PDF filter")
            cursor = end + len(b"endstream")
            continue
        streams.append(payload)
        cursor = end + len(b"endstream")
    return streams, decode_warnings


def _scan_pdf_text_runs(stream: bytes, stream_index: int) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    operands: list[bytes] = []
    ctm = _IDENTITY
    ctm_stack: list[_Matrix] = []
    text_matrix = _IDENTITY
    font = ""
    font_size = 0.0
    char_spacing = 0.0
    word_spacing = 0.0
    last: tuple[str, float, float, float] | None = None

    for _, _, token in _iter_pdf_tokens(stream):
        if token.startswith(b"%"):
            continue
        if token.startswith(b"("):
            operands.append(b"(")
            continue
        if token[:1] in (b"/", b"[", b"]", b"<") or _PDF_NUMBER_RE.match(token):
            operands.append(token)
            continue
        op = token
        if op == b"q":
            ctm_stack.append(ctm)
        elif op == b"Q":
            if ctm_stack:
                ctm = ctm_stack.pop()
        elif op == b"cm" and len(operands) >= 6:
            try:
                vals = tuple(float(v) for v in operands[-6:])
                ctm = _pdf_multiply(vals, ctm)  # type: ignore[arg-type]
            except ValueError:
                pass
        elif op == b"BT":
            text_matrix = _IDENTITY
        elif op == b"Tm" and len(operands) >= 6:
            try:
                text_matrix = tuple(float(v) for v in operands[-6:])  # type: ignore[assignment]
            except ValueError:
                pass
        elif op == b"Tf" and len(operands) >= 2:
            try:
                font = operands[-2].lstrip(b"/").decode("ascii", errors="replace")
                font_size = float(operands[-1])
            except ValueError:
                pass
        elif op == b"Tc" and len(operands) >= 1:
            try:
                char_spacing = float(operands[-1])
            except ValueError:
                pass
        elif op == b"Tw" and len(operands) >= 1:
            try:
                word_spacing = float(operands[-1])
            except ValueError:
                pass
        elif op in _PDF_SHOW_OPS:
            size = abs(font_size) * _pdf_matrix_scale(_pdf_multiply(text_matrix, ctm))
            key = (font, round(size, 6), round(char_spacing, 6), round(word_spacing, 6))
            if size > 0 and last != key:
                runs.append(
                    {
                        "stream": stream_index,
                        "font": font,
                        "size_pt": size,
                        "char_spacing": char_spacing,
                        "word_spacing": word_spacing,
                    }
                )
                last = key
        operands.clear()
    return runs


def run_pdf_text_check(
    *,
    pdf_files: list[Path],
    min_font_pt: float = 5.0,
    max_font_pt: float = 7.0,
    check_spacing: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    if not pdf_files:
        raise ExtInputError("Specify at least one PDF file via --pdf-files")
    min_font_pt = _validate_positive_finite(min_font_pt, "--min-font-pt")
    max_font_pt = _validate_positive_finite(max_font_pt, "--max-font-pt")
    if max_font_pt < min_font_pt:
        raise ExtInputError("--max-font-pt must be >= --min-font-pt")

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    file_summaries: list[dict[str, Any]] = []

    for pdf_path in pdf_files:
        data = read_raw_bytes(pdf_path)
        if not data.startswith(b"%PDF-"):
            raise ExtInputError(f"Not a valid PDF header (%PDF-): {pdf_path}")

        fstr = str(pdf_path)
        streams, decode_warnings = _decoded_pdf_streams(data)
        for dw in decode_warnings:
            warnings.append({"file": fstr, "rule": "pdf_stream_warning", "detail": dw})

        runs: list[dict[str, Any]] = []
        for idx, stream in enumerate(streams, 1):
            runs.extend(_scan_pdf_text_runs(stream, idx))

        if not runs:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "pdf_no_text",
                    "detail": "Zero text-showing operators found (raster-only or outlined PDF)",
                }
            )
            file_summaries.append({"file": fstr, "text_run_count": 0, "min_font_pt": None, "max_font_pt": None})
            continue

        for run in runs:
            size_pt = float(run["size_pt"])
            if size_pt < min_font_pt - 1e-6:
                violations.append(
                    {
                        "file": fstr,
                        "rule": "pdf_font_too_small",
                        "stream": run["stream"],
                        "font": run["font"],
                        "size_pt": round(size_pt, 4),
                        "min_font_pt": min_font_pt,
                    }
                )
            elif size_pt > max_font_pt + 1e-6:
                warnings.append(
                    {
                        "file": fstr,
                        "rule": "pdf_font_too_large",
                        "stream": run["stream"],
                        "font": run["font"],
                        "size_pt": round(size_pt, 4),
                        "max_font_pt": max_font_pt,
                    }
                )
            if check_spacing and (
                abs(float(run["char_spacing"])) > 1e-6 or abs(float(run["word_spacing"])) > 1e-6
            ):
                warnings.append(
                    {
                        "file": fstr,
                        "rule": "pdf_abnormal_spacing",
                        "stream": run["stream"],
                        "font": run["font"],
                        "char_spacing": run["char_spacing"],
                        "word_spacing": run["word_spacing"],
                    }
                )

        sizes = [float(r["size_pt"]) for r in runs]
        file_summaries.append(
            {
                "file": fstr,
                "text_run_count": len(runs),
                "min_font_pt": round(min(sizes), 4),
                "max_font_pt": round(max(sizes), 4),
            }
        )

    return build_result(
        violations=violations,
        warnings=warnings,
        strict=strict,
        pdf_files_checked=len(pdf_files),
        files=file_summaries,
        thresholds={
            "min_font_pt": min_font_pt,
            "max_font_pt": max_font_pt,
            "check_spacing": check_spacing,
        },
    )


# ---------------------------------------------------------------------------
# Subcommand 4: fig-lint
# ---------------------------------------------------------------------------

_BAD_COLORMAPS = frozenset({"jet", "rainbow", "hsv", "gist_rainbow"})
_BAD_CMAP_PATTERNS = (
    r"(?:cmap|palette|colormap)\s*=\s*['\"](?:jet|rainbow|hsv|gist_rainbow)['\"]",
    r"(?:plt|matplotlib)\.cm\.(?:jet|rainbow|hsv|gist_rainbow)\b",
    r"(?:get_cmap|colormaps)\s*[\(\[]\s*['\"](?:jet|rainbow|hsv|gist_rainbow)['\"]",
)
_DPI_PATTERNS = (
    r"\bdpi\b\s*[:=]\s*(\d+(?:\.\d+)?)",
    r"['\"](?:savefig\.dpi|figure\.dpi|dpi)['\"]\s*[:=\]]\s*=?\s*(\d+(?:\.\d+)?)",
)
_FONT_SIZE_PATTERNS = (
    r"\b(?:fontsize|labelsize|titlesize)\b\s*[:=]\s*(\d+(?:\.\d+)?)",
    r"['\"](?:font\.size|fontsize|labelsize|titlesize|legend\.fontsize|axes\.labelsize|axes\.titlesize|xtick\.labelsize|ytick\.labelsize|figure\.titlesize|figure\.labelsize)['\"]\s*[:=\]]\s*=?\s*(\d+(?:\.\d+)?)",
)
_FONT_SIZE_KW_ARGS = frozenset({"fontsize", "labelsize", "titlesize"})
_FONT_SIZE_RC_KEYS = frozenset(
    {
        "font.size",
        "fontsize",
        "labelsize",
        "titlesize",
        "legend.fontsize",
        "axes.labelsize",
        "axes.titlesize",
        "xtick.labelsize",
        "ytick.labelsize",
        "figure.titlesize",
        "figure.labelsize",
    }
)


def _numeric_constant(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    return None


def _regex_hits(patterns: tuple[str, ...], source: str, flags: int = re.IGNORECASE) -> list[str]:
    hits: list[str] = []
    for pat in patterns:
        for m in re.finditer(pat, source, flags):
            tok = m.group(0).strip()
            if tok and tok not in hits:
                hits.append(tok)
    return hits


def _lint_python_figure(py_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    source = read_utf8_text(py_path)
    fstr = str(py_path)
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        violations.append(
            {
                "file": fstr,
                "rule": "syntax_error",
                "line": exc.lineno,
                "detail": f"Python syntax error at line {exc.lineno or '?'}: {exc.msg}",
            }
        )
        return violations, warnings

    # 1. Perceptually non-uniform colormaps (FAIL)
    cmap_hits = _regex_hits(_BAD_CMAP_PATTERNS, source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if (
                    kw.arg in {"cmap", "palette", "colormap"}
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                    and kw.value.value.lower() in _BAD_COLORMAPS
                ):
                    evidence = f"{kw.arg}={kw.value.value!r}"
                    if evidence not in cmap_hits:
                        cmap_hits.append(evidence)
    if cmap_hits:
        violations.append(
            {
                "file": fstr,
                "rule": "unsafe_colormap",
                "evidence": cmap_hits,
                "detail": "Perceptually non-uniform rainbow/jet/hsv colormap is forbidden",
            }
        )

    # 2. Hardcoded low raster DPI < 300 (FAIL) and 4. Explicit font size < 5 pt (FAIL)
    low_dpis: list[int] = []
    for pat in _DPI_PATTERNS:
        for raw_val in re.findall(pat, source, re.IGNORECASE):
            dpi_val = float(raw_val)
            if dpi_val < 300:
                ival = int(dpi_val)
                if ival not in low_dpis:
                    low_dpis.append(ival)

    font_sizes: list[float] = []
    for pat in _FONT_SIZE_PATTERNS:
        font_sizes.extend(float(v) for v in re.findall(pat, source, re.IGNORECASE))

    def _record_rc_pair(rc_key_raw: str, val_node: ast.AST, *, allow_bare_dpi: bool) -> None:
        rc_key = rc_key_raw.strip().lower()
        num_val = _numeric_constant(val_node)
        if num_val is None:
            return
        if rc_key in {"savefig.dpi", "figure.dpi"} or (allow_bare_dpi and rc_key == "dpi"):
            if num_val < 300:
                ival = int(num_val)
                if ival not in low_dpis:
                    low_dpis.append(ival)
        if rc_key in _FONT_SIZE_RC_KEYS:
            font_sizes.append(num_val)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            is_rc_call = (isinstance(node.func, ast.Attribute) and node.func.attr == "rc") or (
                isinstance(node.func, ast.Name) and node.func.id == "rc"
            )
            rc_group = (
                node.args[0].value.strip().lower()
                if is_rc_call
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                else ""
            )
            for kw in node.keywords:
                num_val = _numeric_constant(kw.value)
                if num_val is None:
                    continue
                if kw.arg == "dpi" and num_val < 300:
                    ival = int(num_val)
                    if ival not in low_dpis:
                        low_dpis.append(ival)
                elif kw.arg in _FONT_SIZE_KW_ARGS or (rc_group == "font" and kw.arg == "size"):
                    font_sizes.append(num_val)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.slice, ast.Constant)
                    and isinstance(target.slice.value, str)
                ):
                    allow_bare = "rc" in ast.dump(target.value, include_attributes=False).lower()
                    _record_rc_pair(target.slice.value, node.value, allow_bare_dpi=allow_bare)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if (
                isinstance(node.target, ast.Subscript)
                and isinstance(node.target.slice, ast.Constant)
                and isinstance(node.target.slice.value, str)
            ):
                allow_bare = "rc" in ast.dump(node.target.value, include_attributes=False).lower()
                _record_rc_pair(node.target.slice.value, node.value, allow_bare_dpi=allow_bare)
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    _record_rc_pair(k.value, v, allow_bare_dpi=False)

    if low_dpis:
        violations.append(
            {
                "file": fstr,
                "rule": "low_raster_dpi",
                "values": sorted(low_dpis),
                "detail": "Hardcoded raster DPI below 300 dpi floor",
            }
        )

    # 3. Explicit bad vector fonttype (FAIL)
    svg_fonttype_vals = re.findall(
        r"['\"]svg\.fonttype['\"]\s*[:=\]]\s*=?\s*['\"]([^'\"]+)['\"]",
        source,
        re.IGNORECASE,
    )
    svg_fonttype_vals.extend(
        re.findall(r"svg\.fonttype\s*=\s*['\"]([^'\"]+)['\"]", source, re.IGNORECASE)
    )
    bad_svg_ft = [v for v in svg_fonttype_vals if v.strip().lower() != "none"]

    pdf_fonttype_vals = re.findall(
        r"['\"]pdf\.fonttype['\"]\s*[:=\]]\s*=?\s*['\"]?([A-Za-z0-9_]+)['\"]?",
        source,
        re.IGNORECASE,
    )
    pdf_fonttype_vals.extend(
        re.findall(r"pdf\.fonttype\s*=\s*['\"]?([A-Za-z0-9_]+)['\"]?", source, re.IGNORECASE)
    )
    bad_pdf_ft = [v for v in pdf_fonttype_vals if v.strip() != "42"]

    if bad_svg_ft or bad_pdf_ft:
        violations.append(
            {
                "file": fstr,
                "rule": "bad_vector_fonttype",
                "svg_fonttype": bad_svg_ft,
                "pdf_fonttype": bad_pdf_ft,
                "detail": "Non-editable vector fonttype configured (require svg.fonttype='none' and pdf.fonttype=42)",
            }
        )

    below_floor = sorted({s for s in font_sizes if s < 5.0})
    if below_floor:
        violations.append(
            {
                "file": fstr,
                "rule": "font_size_below_floor",
                "sizes_pt": below_floor,
                "detail": "Explicit font size falls below 5 pt floor",
            }
        )

    # 5. Uncertainty encoding (WARN)
    stochastic = _regex_hits(
        (
            r"\bseed(?:s|_[A-Za-z0-9_]+)?\b",
            r"\brandom_state\b",
            r"\b(?:cv|cross_validation|validation)_folds?\b",
            r"\bfolds?\b",
            r"\bn_splits\b",
            r"\b(?:train|test|validation|data|random)_split\b",
        ),
        source,
    )
    summaries = _regex_hits((r"\bmedian\b", r"\bmean\b", r"\baverage\b"), source)
    if stochastic and summaries:
        encodings = _regex_hits(
            (r"\b(?:xerr|yerr)\s*=", r"\.errorbar\s*\(", r"\.fill_between\s*\("),
            source,
        )
        if not encodings:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "missing_uncertainty_encoding",
                    "evidence": [*stochastic, *summaries],
                    "detail": "Seed/fold aggregate detected without errorbar/fill_between/xerr/yerr",
                }
            )

    # 6. np.interp monotonicity guard (WARN)
    if re.search(r"\bnp\.interp\s*\(", source):
        guards = _regex_hits(
            (
                r"interp_(?:need_dec|monotone|strict)",
                r"np\.diff\s*\([^)]*\)\s*[><]=?\s*0",
                r"np\.argsort\s*\(",
                r"\[\s*::\s*-1\s*\]",
                r"\bsorted\s*\(",
            ),
            source,
        )
        if not guards:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "unverified_interp_monotonicity",
                    "detail": "np.interp() used without explicit monotonicity/sorting guard on xp",
                }
            )

    # 7. Unlogged .dropna() / .sample() (WARN)
    if re.search(r"\.dropna\s*\(", source):
        logged_drop = bool(
            re.search(
                r"n_before|n_after|before_count|after_count|excluded_count|dropped_count|n_dropped",
                source,
                re.IGNORECASE,
            )
        )
        if not logged_drop:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "unlogged_data_exclusion",
                    "detail": ".dropna() used without explicit before/after count tracking",
                }
            )

    if re.search(r"(?:\.sample|np\.random\.choice)\s*\(", source):
        logged_sample = bool(
            re.search(
                r"sampling_(?:reason|rationale)|sampling\s+rationale|sample_size|n_before|n_after",
                source,
                re.IGNORECASE,
            )
        )
        if not logged_sample:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "unlogged_data_sampling",
                    "detail": ".sample() / np.random.choice() used without explicit sampling rationale or count logging",
                }
            )

    # 8. Rotated text lacking rotation_mode='anchor' (WARN)
    anchored_receivers: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "set_rotation_mode" and node.args:
            arg0 = node.args[0]
            if isinstance(arg0, ast.Constant) and arg0.value == "anchor":
                anchored_receivers.add(ast.dump(node.func.value, include_attributes=False))

    unanchored: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        line = getattr(node, "lineno", "?")
        rot_kw = next((kw for kw in node.keywords if kw.arg == "rotation"), None)
        if rot_kw is not None:
            mode_kw = next((kw for kw in node.keywords if kw.arg == "rotation_mode"), None)
            anchored = (
                mode_kw is not None
                and isinstance(mode_kw.value, ast.Constant)
                and mode_kw.value.value == "anchor"
            )
            if not anchored:
                unanchored.append(f"line {line}: rotation=...")
        if isinstance(node.func, ast.Attribute) and node.func.attr == "set_rotation":
            recv = ast.dump(node.func.value, include_attributes=False)
            if recv not in anchored_receivers:
                unanchored.append(f"line {line}: set_rotation(...)")
    if unanchored:
        warnings.append(
            {
                "file": fstr,
                "rule": "unanchored_rotated_text",
                "evidence": unanchored,
                "detail": "Rotated text lacks rotation_mode='anchor'",
            }
        )

    # 9. White-box annotation masking (WARN)
    mask_hits = _regex_hits(
        (
            r"(?:LABEL|ANNOTATION)_Y\s*=\s*[-+]?\d+(?:\.\d+)?",
            r"bbox\s*=\s*dict\s*\([^)]*(?:facecolor|fc)\s*=\s*['\"](?:white|#fff(?:fff)?)['\"]",
        ),
        source,
    )
    if mask_hits:
        warnings.append(
            {
                "file": fstr,
                "rule": "annotation_white_box_mask",
                "evidence": mask_hits,
                "detail": "Opaque white bbox text mask or hardcoded annotation height detected",
            }
        )

    # 10. Export checks when savefig is present (WARN)
    has_savefig = bool(re.search(r"\.savefig\s*\(", source))
    has_png = bool(re.search(r"\.png\b", source, re.IGNORECASE))
    has_pdf = bool(re.search(r"\.pdf\b", source, re.IGNORECASE))
    has_svg = bool(re.search(r"\.svg\b", source, re.IGNORECASE))
    if has_savefig and has_png and not (has_pdf or has_svg):
        warnings.append(
            {
                "file": fstr,
                "rule": "png_without_vector_export",
                "detail": "PNG export detected without companion vector (.pdf/.svg) export",
            }
        )

    if has_savefig:
        has_svg_ft = any(v.strip().lower() == "none" for v in svg_fonttype_vals)
        has_pdf_ft = any(v.strip() == "42" for v in pdf_fonttype_vals)
        missing_ft: list[str] = []
        if has_svg and not has_svg_ft:
            missing_ft.append("svg.fonttype='none'")
        if has_pdf and not has_pdf_ft:
            missing_ft.append("pdf.fonttype=42")
        if not has_svg and not has_pdf and not (has_svg_ft or has_pdf_ft):
            missing_ft.extend(["svg.fonttype='none'", "pdf.fonttype=42"])
        if missing_ft:
            warnings.append(
                {
                    "file": fstr,
                    "rule": "missing_fonttype_rcparams",
                    "missing": missing_ft,
                    "detail": "savefig called without configuring editable vector fonttype rcParams",
                }
            )

    return violations, warnings


def run_fig_lint(*, py_files: list[Path], strict: bool = False) -> dict[str, Any]:
    if not py_files:
        raise ExtInputError("Specify at least one Python file via --py-files")

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for path in py_files:
        v, w = _lint_python_figure(path)
        violations.extend(v)
        warnings.extend(w)

    return build_result(
        violations=violations,
        warnings=warnings,
        strict=strict,
        py_files_checked=len(py_files),
        files=[str(p) for p in py_files],
    )
