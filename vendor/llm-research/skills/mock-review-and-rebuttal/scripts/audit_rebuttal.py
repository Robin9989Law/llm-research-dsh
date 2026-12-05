#!/usr/bin/env python3
"""Audit LaTeX rebuttal packages for excerpt fidelity, count parity, and redline equivalence.

Attribution: Adapted from Yuan1z0825/nature-skills
(skills/nature-response/scripts/check_package_consistency.py) @ commit 3f036d8
under the Apache License, Version 2.0.

Modifications from upstream:
  - Missing or circular LaTeX \\input/\\include targets raise InputFormatError (exit 2).
  - Verifies every non-empty \\RevisedExcerpt / \\revtext excerpt verbatim against
    --manuscript after comment and whitespace normalization (no silent length skip).
  - Adds anti-empty (0 == 0) comment/response guard, --expected-comments N (>= 1),
    and --reviewer-counts R1:5,R2:3 anchor-scoped verification.
  - Compares --redline directly against --manuscript (drops redundant --clean flag)
    with document-body scoping and brace-balanced \\textcolor unwrapping.
  - Emits strict finite JSON (allow_nan=False) with 0/1/2 exit codes and --strict.

Exit codes:
  0  All checks passed (warnings allowed unless --strict).
  1  One or more violations detected (or warnings under --strict).
  2  Missing/unreadable file, circular/missing \\input, or invalid CLI arguments.
"""

from __future__ import annotations

import argparse
from bisect import bisect_right
import json
import re
import sys
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


DEFAULT_QUOTE_MACROS: tuple[str, ...] = ("RevisedExcerpt", "revtext")
COMMENT_MACROS: tuple[str, ...] = ("ReviewerComment", "reviewercomment", "comment")
RESPONSE_MACROS: tuple[str, ...] = ("AuthorResponse", "authorresponse", "response")
MARKUP_MACROS: tuple[str, ...] = ("revised", "added", "changed")
DELETION_MACROS: tuple[str, ...] = ("deletedtext", "deleted")

INPUT_PATTERN = re.compile(r"(?<!\\)((?:\\\\)*)\\(?:input|include)\s*\{([^{}]+)\}")
DOC_BEGIN_RE = re.compile(r"\\begin\s*\{\s*document\s*\}")
DOC_END_RE = re.compile(r"\\end\s*\{\s*document\s*\}")
COMMENT_LINE_KEEP_ANCHOR_RE = re.compile(
    r"(?<!\\)((?:\\\\)*)%(?!\s*REVIEWER\s*:).*$",
    flags=re.MULTILINE | re.IGNORECASE,
)
COMMENT_LINE_ALL_RE = re.compile(r"(?<!\\)((?:\\\\)*)%.*$", flags=re.MULTILINE)
REVIEWER_COMMENT_ANCHOR_RE = re.compile(
    r"^\s*%\s*REVIEWER\s*:\s*([^\r\n]+?)\s*$",
    flags=re.MULTILINE | re.IGNORECASE,
)
SECTION_HEADING_RE = re.compile(r"\\(?:sub)*section\*?\s*\{([^{}]+)\}")
REVIEWER_HEADING_ID_RE = re.compile(
    r"^\s*(?:Reviewer\s+(\d+)|R(\d+))(?:\b.*)?$",
    flags=re.IGNORECASE,
)
REVIEWER_TOKEN_RE = re.compile(
    r"^\s*(?:Reviewer\s*[-_ ]?\s*|R)(\d+)\s*$",
    flags=re.IGNORECASE,
)


class InputFormatError(Exception):
    """Raised on missing/malformed inputs, cyclic includes, or invalid CLI flags (exit 2)."""


def strip_comments(text: str, *, preserve_reviewer_anchors: bool = False) -> str:
    """Strip unescaped LaTeX % comments, optionally preserving `% REVIEWER: ...` anchors."""
    pattern = COMMENT_LINE_KEEP_ANCHOR_RE if preserve_reviewer_anchors else COMMENT_LINE_ALL_RE
    return pattern.sub(r"\1", text)


def _read_text(path: Path) -> str:
    if not path.is_file():
        raise InputFormatError(f"File not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise InputFormatError(f"Cannot read file {path}: {exc}") from exc


def _include_candidates(base_dir: Path | None, target: Path) -> list[Path]:
    base = target if base_dir is None else base_dir / target
    if base.suffix == ".tex":
        return [base]
    return [base.with_name(base.name + ".tex"), base]


def read_latex_project(
    path: Path,
    ancestors: tuple[Path, ...] = (),
    *,
    preserve_reviewer_anchors: bool = False,
    root_dir: Path | None = None,
) -> str:
    """Recursively read a LaTeX file and expand \\input/\\include with cycle, root, and missing checks."""
    resolved = path.resolve()
    project_root = (root_dir if root_dir is not None else resolved.parent).resolve()
    if not resolved.is_relative_to(project_root):
        raise InputFormatError(
            f"LaTeX include target {path} resolves outside project root {project_root}"
        )
    if resolved in ancestors:
        chain = " -> ".join(str(item) for item in (*ancestors, resolved))
        raise InputFormatError(f"Circular LaTeX include detected: {chain}")
    if not resolved.is_file():
        raise InputFormatError(f"File not found: {path}")

    text = strip_comments(
        _read_text(resolved),
        preserve_reviewer_anchors=preserve_reviewer_anchors,
    )
    comment_spans = [
        (m.start() + len(m.group(1)), m.end())
        for m in COMMENT_LINE_ALL_RE.finditer(text)
    ]
    comment_starts = [span[0] for span in comment_spans]

    def _in_comment(pos: int) -> bool:
        idx = bisect_right(comment_starts, pos) - 1
        return idx >= 0 and pos < comment_spans[idx][1]

    def _expand(match: re.Match[str]) -> str:
        prefix = match.group(1)
        cmd_pos = match.start() + len(prefix)
        if _in_comment(cmd_pos):
            return match.group(0)
        raw_target = match.group(2).strip()
        if not raw_target or "\\" in raw_target:
            raise InputFormatError(
                f"Invalid or dynamic LaTeX include target {raw_target!r} in {resolved}"
            )
        target = Path(raw_target)
        if target.is_absolute():
            search_roots: list[Path | None] = [None]
        else:
            search_roots = [project_root]
            if resolved.parent != project_root:
                search_roots.append(resolved.parent)

        candidates = [
            cand
            for root in search_roots
            for cand in _include_candidates(root, target)
        ]
        in_root_candidates: list[Path] = []
        escaped_candidates: list[tuple[Path, Path]] = []
        for cand in candidates:
            try:
                cand_resolved = cand.resolve()
            except (OSError, RuntimeError) as exc:
                raise InputFormatError(
                    f"Invalid LaTeX include target {raw_target!r} in {resolved}: {exc}"
                ) from exc
            if cand_resolved.is_relative_to(project_root):
                in_root_candidates.append(cand_resolved)
            else:
                escaped_candidates.append((cand, cand_resolved))

        if not in_root_candidates:
            raise InputFormatError(
                f"LaTeX include target {raw_target!r} escapes project root "
                f"{project_root} (referenced from {resolved})"
            )

        found = next((cand for cand in in_root_candidates if cand.is_file()), None)
        if found is None:
            if any(orig.is_symlink() or res.exists() for orig, res in escaped_candidates):
                raise InputFormatError(
                    f"LaTeX include target {raw_target!r} escapes project root "
                    f"{project_root} (referenced from {resolved})"
                )
            raise InputFormatError(
                f"Missing LaTeX include target {raw_target!r} (referenced from {resolved})"
            )
        return prefix + read_latex_project(
            found,
            (*ancestors, resolved),
            preserve_reviewer_anchors=preserve_reviewer_anchors,
            root_dir=project_root,
        )

    return INPUT_PATTERN.sub(_expand, text)


def extract_document_body(text: str) -> str:
    """Return content inside \\begin{document}...\\end{document} if present, else full text."""
    begin_match = DOC_BEGIN_RE.search(text)
    if begin_match is None:
        return text
    start = begin_match.end()
    end_match = DOC_END_RE.search(text, start)
    end = end_match.start() if end_match is not None else len(text)
    return text[start:end]


def matching_brace(text: str, opening: int) -> int | None:
    """Find the index of the matching '}' for '{' at `opening`, respecting escapes."""
    depth = 0
    escaped = False
    for index in range(opening, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _macro_pattern(
    macro_names: tuple[str, ...],
    *,
    allow_optional_bracket: bool = False,
) -> re.Pattern[str]:
    """Compile a regex matching unescaped LaTeX macros while preserving preceding even backslashes."""
    names = "|".join(re.escape(name) for name in macro_names)
    opt_arg = r"(?:\s*\[[^\[\]]*\])?" if allow_optional_bracket else ""
    return re.compile(rf"(?<!\\)((?:\\\\)*)\\({names}){opt_arg}\s*\{{")


def extract_macro_arguments(
    text: str,
    macro_names: tuple[str, ...],
) -> list[tuple[str, str]]:
    """Extract (macro_name, balanced_braced_argument) pairs in source order."""
    names = tuple(dict.fromkeys(macro_names))
    if not names:
        return []
    pattern = _macro_pattern(names)
    results: list[tuple[str, str]] = []
    for match in pattern.finditer(text):
        opening = match.end() - 1
        closing = matching_brace(text, opening)
        if closing is None:
            raise InputFormatError(
                f"Unclosed '{{' argument in \\{match.group(2)} macro"
            )
        results.append((match.group(2), text[opening + 1 : closing]))
    return results


def _rewrite_single_arg_macros(
    text: str,
    macro_names: tuple[str, ...],
    *,
    keep_inner: bool,
) -> str:
    names = tuple(dict.fromkeys(macro_names))
    if not names:
        return text
    pattern = _macro_pattern(names, allow_optional_bracket=True)
    while True:
        match = pattern.search(text)
        if not match:
            return text
        opening = match.end() - 1
        closing = matching_brace(text, opening)
        if closing is None:
            raise InputFormatError(
                f"Unclosed '{{' argument in \\{match.group(2)} macro"
            )
        replacement = text[opening + 1 : closing] if keep_inner else ""
        text = text[: match.start()] + match.group(1) + replacement + text[closing + 1 :]


def _strip_textcolor_and_color(text: str) -> str:
    text = _rewrite_single_arg_macros(text, ("color",), keep_inner=False)

    textcolor_re = _macro_pattern(("textcolor",), allow_optional_bracket=True)
    while True:
        match = textcolor_re.search(text)
        if not match:
            break
        first_open = match.end() - 1
        first_close = matching_brace(text, first_open)
        if first_close is None:
            raise InputFormatError("Unclosed '{' in color argument of \\textcolor macro")
        rest = text[first_close + 1 :]
        ws_len = len(rest) - len(rest.lstrip())
        second_open = first_close + 1 + ws_len
        if second_open >= len(text) or text[second_open] != "{":
            raise InputFormatError("Missing second '{...}' text argument in \\textcolor macro")
        second_close = matching_brace(text, second_open)
        if second_close is None:
            raise InputFormatError("Unclosed '{' in text argument of \\textcolor macro")
        inner = text[second_open + 1 : second_close]
        text = text[: match.start()] + match.group(1) + inner + text[second_close + 1 :]

    return text


def strip_revision_markup(text: str) -> str:
    """Remove deleted spans and unwrap added/revised/color markup in redline LaTeX."""
    text = _rewrite_single_arg_macros(text, DELETION_MACROS, keep_inner=False)
    text = _rewrite_single_arg_macros(text, MARKUP_MACROS, keep_inner=True)
    text = _strip_textcolor_and_color(text)
    return text


def normalize_ws(text: str) -> str:
    """Strip LaTeX % comments and collapse all whitespace runs to single spaces."""
    return " ".join(strip_comments(text).split())


def _normalize_reviewer_id(raw: str) -> str:
    cleaned = raw.strip()
    match = REVIEWER_TOKEN_RE.match(cleaned)
    if match:
        return f"R{int(match.group(1))}"
    return cleaned.upper()


def parse_reviewer_counts(raw: str) -> dict[str, int]:
    """Parse `--reviewer-counts R1:5,R2:3` into `{normalized_id: count}`."""
    if not raw or not raw.strip():
        raise InputFormatError("--reviewer-counts must not be empty")
    parsed: dict[str, int] = {}
    for item in raw.split(","):
        part = item.strip()
        if ":" not in part:
            raise InputFormatError(
                f"Invalid --reviewer-counts entry {part!r}; expected NAME:COUNT (e.g. R1:5)"
            )
        name_raw, count_raw = part.split(":", 1)
        if not name_raw.strip():
            raise InputFormatError(f"Empty reviewer label in --reviewer-counts: {part!r}")
        try:
            count = int(count_raw.strip())
        except ValueError as exc:
            raise InputFormatError(
                f"Non-integer count in --reviewer-counts: {part!r}"
            ) from exc
        if count < 1:
            raise InputFormatError(
                f"Reviewer comment count must be >= 1 in --reviewer-counts, got {count} for {name_raw!r}"
            )
        rid = _normalize_reviewer_id(name_raw)
        if rid in parsed:
            raise InputFormatError(f"Duplicate reviewer ID {rid!r} in --reviewer-counts")
        parsed[rid] = count
    return parsed


def _extract_reviewer_anchor_token(payload: str) -> str:
    cleaned = payload.strip()
    if not cleaned:
        return ""
    match = re.match(
        r"^((?:Reviewer\s*[-_ ]?\s*|R)\d+|\d+)(?=$|[\s:;,\.\(\)\[\]\\])",
        cleaned,
        flags=re.IGNORECASE,
    )
    if match:
        return match.group(1)
    token_match = re.match(
        r"^(Reviewer\s+[A-Za-z0-9_-]+|[^\s\\]+)",
        cleaned,
        flags=re.IGNORECASE,
    )
    return token_match.group(1) if token_match else cleaned


def _find_reviewer_anchors(text: str) -> list[tuple[int, int, str]]:
    """Find sorted `(start, end, normalized_reviewer_id)` anchors in response text."""
    anchors: list[tuple[int, int, str]] = []
    for match in REVIEWER_COMMENT_ANCHOR_RE.finditer(text):
        token = _extract_reviewer_anchor_token(match.group(1))
        if not token:
            continue
        anchors.append((match.start(), match.end(), _normalize_reviewer_id(token)))

    for match in SECTION_HEADING_RE.finditer(text):
        heading = match.group(1).strip()
        h_match = REVIEWER_HEADING_ID_RE.match(heading)
        if not h_match:
            continue
        num = h_match.group(1) or h_match.group(2)
        anchors.append((match.start(), match.end(), f"R{int(num)}"))

    anchors.sort(key=lambda item: item[0])
    return anchors


def _first_diff_context(a: str, b: str, radius: int = 40) -> str:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    a_snip = a[max(0, idx - 15) : idx + radius]
    b_snip = b[max(0, idx - 15) : idx + radius]
    return f"first mismatch at char {idx}: manuscript={a_snip!r} vs redline={b_snip!r}"


def run_audit(
    *,
    manuscript_path: Path,
    response_path: Path,
    redline_path: Path | None = None,
    expected_comments: int | None = None,
    reviewer_counts_raw: str | None = None,
    quote_macros: tuple[str, ...] = DEFAULT_QUOTE_MACROS,
    strict: bool = False,
) -> dict[str, Any]:
    """Run rebuttal package consistency checks and return strict JSON-serializable dict."""
    if expected_comments is not None and reviewer_counts_raw is not None:
        raise InputFormatError(
            "--expected-comments and --reviewer-counts cannot be combined; "
            "use --expected-comments for per-reviewer files or --reviewer-counts for combined drafts"
        )
    if expected_comments is not None and expected_comments < 1:
        raise InputFormatError(
            f"--expected-comments must be >= 1 (anti-empty guard), got {expected_comments}"
        )

    expected_by_reviewer: dict[str, int] | None = (
        parse_reviewer_counts(reviewer_counts_raw) if reviewer_counts_raw is not None else None
    )

    manuscript_raw = read_latex_project(manuscript_path)
    manuscript_body = extract_document_body(manuscript_raw)
    manuscript_norm = normalize_ws(manuscript_body)

    response_with_anchors = read_latex_project(
        response_path,
        preserve_reviewer_anchors=True,
    )
    response_body_with_anchors = extract_document_body(response_with_anchors)
    response_body = strip_comments(response_body_with_anchors, preserve_reviewer_anchors=False)

    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    # 1. Verify verbatim excerpts against revised manuscript
    excerpts = extract_macro_arguments(response_body, quote_macros)
    for idx, (macro, raw_excerpt) in enumerate(excerpts, start=1):
        norm_excerpt = normalize_ws(raw_excerpt)
        if not norm_excerpt:
            warnings.append(
                {
                    "code": "EMPTY_EXCERPT",
                    "source": str(response_path),
                    "message": f"\\{macro} excerpt #{idx} is empty after normalization.",
                }
            )
            continue
        if norm_excerpt not in manuscript_norm:
            preview = norm_excerpt[:120] + ("..." if len(norm_excerpt) > 120 else "")
            violations.append(
                {
                    "code": "QUOTE_NOT_IN_MANUSCRIPT",
                    "source": str(response_path),
                    "message": (
                        f"\\{macro} excerpt #{idx} does not appear verbatim in "
                        f"{manuscript_path}: {preview}"
                    ),
                }
            )

    # 2. Comment vs response counts (with anti-empty 0 == 0 guard)
    n_comments = len(extract_macro_arguments(response_body, COMMENT_MACROS))
    n_responses = len(extract_macro_arguments(response_body, RESPONSE_MACROS))

    if n_comments == 0:
        violations.append(
            {
                "code": "EMPTY_COMMENTS",
                "source": str(response_path),
                "message": (
                    "Found 0 reviewer comments (\\ReviewerComment / \\reviewercomment / \\comment); "
                    "0 == 0 empty responses cannot pass."
                ),
            }
        )
    if n_responses == 0:
        violations.append(
            {
                "code": "EMPTY_RESPONSES",
                "source": str(response_path),
                "message": (
                    "Found 0 author responses (\\AuthorResponse / \\authorresponse / \\response)."
                ),
            }
        )
    if n_comments != n_responses:
        violations.append(
            {
                "code": "COMMENT_RESPONSE_COUNT_MISMATCH",
                "source": str(response_path),
                "message": f"Reviewer comments ({n_comments}) != author responses ({n_responses}).",
            }
        )

    if expected_comments is not None:
        if n_comments != expected_comments or n_responses != expected_comments:
            violations.append(
                {
                    "code": "EXPECTED_COMMENT_COUNT_MISMATCH",
                    "source": str(response_path),
                    "message": (
                        f"Expected {expected_comments} comment/response pairs, "
                        f"found comments={n_comments}, responses={n_responses}."
                    ),
                }
            )

    observed_reviewers: dict[str, dict[str, int]] | None = None
    if expected_by_reviewer is not None:
        observed_reviewers = {}
        anchors = _find_reviewer_anchors(response_body_with_anchors)
        if not anchors:
            violations.append(
                {
                    "code": "MISSING_REVIEWER_ANCHOR",
                    "source": str(response_path),
                    "message": (
                        "--reviewer-counts requires explicit reviewer anchors "
                        "(\\section*{Reviewer k} or `% REVIEWER: Rk`), but none were found."
                    ),
                }
            )
        else:
            preamble_seg = strip_comments(response_body_with_anchors[: anchors[0][0]])
            orphan_c = len(extract_macro_arguments(preamble_seg, COMMENT_MACROS))
            orphan_r = len(extract_macro_arguments(preamble_seg, RESPONSE_MACROS))
            if orphan_c or orphan_r:
                violations.append(
                    {
                        "code": "UNANCHORED_COMMENTS",
                        "source": str(response_path),
                        "message": (
                            f"Found {orphan_c} comment(s) and {orphan_r} response(s) "
                            "before the first reviewer anchor."
                        ),
                    }
                )

            for i, (_start, end, rid) in enumerate(anchors):
                seg_end = anchors[i + 1][0] if i + 1 < len(anchors) else len(response_body_with_anchors)
                seg_clean = strip_comments(response_body_with_anchors[end:seg_end])
                seg_c = len(extract_macro_arguments(seg_clean, COMMENT_MACROS))
                seg_r = len(extract_macro_arguments(seg_clean, RESPONSE_MACROS))
                bucket = observed_reviewers.setdefault(rid, {"comments": 0, "responses": 0})
                bucket["comments"] += seg_c
                bucket["responses"] += seg_r

            for rid, exp_count in expected_by_reviewer.items():
                if rid not in observed_reviewers:
                    violations.append(
                        {
                            "code": "MISSING_REVIEWER_ANCHOR",
                            "source": str(response_path),
                            "message": f"Missing explicit reviewer anchor for {rid} in {response_path}.",
                        }
                    )
                    continue
                got_c = observed_reviewers[rid]["comments"]
                got_r = observed_reviewers[rid]["responses"]
                if got_c != exp_count or got_r != exp_count:
                    violations.append(
                        {
                            "code": "REVIEWER_COUNT_MISMATCH",
                            "source": str(response_path),
                            "message": (
                                f"Reviewer {rid}: expected {exp_count} comment/response pairs, "
                                f"found comments={got_c}, responses={got_r}."
                            ),
                        }
                    )

            for rid, counts in observed_reviewers.items():
                if rid not in expected_by_reviewer:
                    warnings.append(
                        {
                            "code": "UNEXPECTED_REVIEWER_ANCHOR",
                            "source": str(response_path),
                            "message": (
                                f"Found unrequested reviewer anchor {rid} "
                                f"(comments={counts['comments']}, responses={counts['responses']})."
                            ),
                        }
                    )

    # 3. Optional redline-to-manuscript equivalence check
    redline_matched: bool | None = None
    if redline_path is not None:
        redline_raw = read_latex_project(redline_path)
        redline_body = extract_document_body(redline_raw)
        redline_stripped = strip_revision_markup(redline_body)
        redline_norm = normalize_ws(redline_stripped)
        redline_matched = redline_norm == manuscript_norm
        if not redline_matched:
            violations.append(
                {
                    "code": "REDLINE_MANUSCRIPT_MISMATCH",
                    "source": f"{redline_path} <-> {manuscript_path}",
                    "message": (
                        "Redline manuscript differs from clean manuscript after stripping "
                        f"revision markup ({_first_diff_context(manuscript_norm, redline_norm)})."
                    ),
                }
            )

    passed = len(violations) == 0 and (not strict or len(warnings) == 0)
    return {
        "passed": passed,
        "strict": strict,
        "manuscript": str(manuscript_path),
        "response": str(response_path),
        "redline": str(redline_path) if redline_path is not None else None,
        "summary": {
            "n_comments": n_comments,
            "n_responses": n_responses,
            "n_excerpts": len(excerpts),
            "expected_comments": expected_comments,
            "reviewer_counts": observed_reviewers,
            "redline_matched": redline_matched,
        },
        "violations": violations,
        "warnings": warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Verify LaTeX rebuttal excerpts, comment/response parity, and redline equivalence."
    )
    parser.add_argument("--response", type=Path, required=True, help="Path to response .tex file.")
    parser.add_argument("--manuscript", type=Path, required=True, help="Path to clean revised manuscript .tex file.")
    parser.add_argument(
        "--redline",
        type=Path,
        default=None,
        help="Optional marked redline .tex file to compare against --manuscript after stripping revision macros.",
    )
    parser.add_argument(
        "--expected-comments",
        type=int,
        default=None,
        help="Expected comment/response pair count (>= 1) for single-reviewer response files.",
    )
    parser.add_argument(
        "--reviewer-counts",
        type=str,
        default=None,
        help="Comma-separated per-reviewer counts (e.g. R1:5,R2:3) for combined drafts with explicit anchors.",
    )
    parser.add_argument(
        "--quote-macro",
        action="append",
        dest="quote_macros",
        default=None,
        help="Additional quote macro name to verify verbatim against --manuscript.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures (exit 1).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit strict finite JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    quote_macros = (
        tuple(dict.fromkeys((*DEFAULT_QUOTE_MACROS, *args.quote_macros)))
        if args.quote_macros
        else DEFAULT_QUOTE_MACROS
    )

    try:
        result = run_audit(
            manuscript_path=args.manuscript,
            response_path=args.response,
            redline_path=args.redline,
            expected_comments=args.expected_comments,
            reviewer_counts_raw=args.reviewer_counts,
            quote_macros=quote_macros,
            strict=args.strict,
        )
    except InputFormatError as exc:
        if args.as_json:
            print(
                json.dumps(
                    {
                        "passed": False,
                        "violations": [],
                        "warnings": [],
                        "error": str(exc),
                    },
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    else:
        status = "PASS" if result["passed"] else "FAIL"
        summary = result["summary"]
        print(
            f"[{status}] comments={summary['n_comments']}, "
            f"responses={summary['n_responses']}, excerpts={summary['n_excerpts']}, "
            f"violations={len(result['violations'])}, warnings={len(result['warnings'])}"
        )
        for item in result["violations"]:
            print(f"  VIOLATION [{item['code']}] {item['message']}")
        for item in result["warnings"]:
            print(f"  WARNING   [{item['code']}] {item['message']}")

    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
