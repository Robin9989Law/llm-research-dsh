"""CrossRef DOI verification and offline fixture checker for BibTeX entries.

Adapted from the Yuan1z0825/nature-skills (commit 3f036d8, Apache-2.0)
``nature-ref-verifier`` workflow. Modified for zero-dependency pure Python stdlib
execution in ``audit_paper.py``: adds deterministic offline fixture support,
LaTeX brace/accent normalization, and strict vs. warning severity grading
(HTTP 404 / title or first-author mismatch / >=2-year diff as violations;
1-year Early Access drift as warnings; entries without DOI skipped).
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from _paper_ext import ExtInputError, read_utf8_text

_DOI_PREFIX_RE = re.compile(
    r"^(?:https?://(?:dx\.)?doi\.org/|(?:dx\.)?doi\.org/|doi:\s*)",
    re.IGNORECASE,
)
_ACCENT_CMD_BRACED_RE = re.compile(r"\\([\"'`^~vcH=.urkbt])\{([^{}]*)\}")
_ACCENT_CMD_BARE_RE = re.compile(r"\\([\"'`^~])([A-Za-z])")
_TEXT_CMD_RE = re.compile(r"\\(?:emph|textbf|textit|textrm|text|mathrm|mathit|mathbf)\{([^{}]*)\}")
_SPECIAL_LATEX_REPLACEMENTS = (
    (r"\ss", "ss"),
    (r"\ae", "ae"),
    (r"\AE", "AE"),
    (r"\oe", "oe"),
    (r"\OE", "OE"),
    (r"\aa", "a"),
    (r"\AA", "A"),
    (r"\o", "o"),
    (r"\O", "O"),
    (r"\l", "l"),
    (r"\L", "L"),
    (r"\&", "&"),
    (r"\%", "%"),
    (r"\_", "_"),
    (r"\$", "$"),
    (r"\#", "#"),
    ("---", " "),
    ("--", " "),
)
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "towards",
        "toward",
        "using",
        "via",
        "with",
    }
)
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")


def _reject_nonfinite_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def normalize_doi(raw: str) -> str:
    """Strip URL/scheme prefixes and whitespace from a DOI string."""
    cleaned = raw.strip()
    while True:
        updated = _DOI_PREFIX_RE.sub("", cleaned).strip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def clean_latex_text(raw: str) -> str:
    """Strip BibTeX braces and LaTeX accent escapes, folding diacritics to ASCII base."""
    s = raw
    for src, dst in _SPECIAL_LATEX_REPLACEMENTS:
        s = s.replace(src, dst)
    s = re.sub(r"\\([ij])(?![A-Za-z])", r"\1", s)
    for _ in range(3):
        s = _ACCENT_CMD_BRACED_RE.sub(r"\2", s)
        s = _ACCENT_CMD_BARE_RE.sub(r"\2", s)
        s = _TEXT_CMD_RE.sub(r"\1", s)
    s = s.replace("{", "").replace("}", "")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return " ".join(s.split())


def _tokenize_title(raw: str) -> list[str]:
    cleaned = clean_latex_text(raw).lower()
    return re.findall(r"[a-z0-9]+", cleaned)


def _titles_match(bib_title: str, cr_titles: list[str]) -> tuple[bool, float]:
    cr_raw = " ".join(str(t) for t in cr_titles if t)
    bib_all = _tokenize_title(bib_title)
    cr_all = _tokenize_title(cr_raw)
    if not bib_all or not cr_all:
        return True, 1.0

    bib_content = [tok for tok in bib_all if tok not in _STOPWORDS]
    cr_content = [tok for tok in cr_all if tok not in _STOPWORDS]
    set_a = set(bib_content) if bib_content and cr_content else set(bib_all)
    set_b = set(cr_content) if bib_content and cr_content else set(cr_all)

    inter = len(set_a & set_b)
    union = len(set_a | set_b)
    jaccard = inter / union if union else 0.0
    overlap_min = inter / min(len(set_a), len(set_b))
    matched = not (jaccard < 0.35 or (jaccard < 0.50 and overlap_min < 0.75))
    return matched, round(jaccard, 4)


def _split_top_level_and(author_field: str) -> list[str]:
    """Split BibTeX author list on top-level `and` outside braces."""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    i = 0
    n = len(author_field)
    while i < n:
        ch = author_field[i]
        if ch == "\\":
            buf.append(author_field[i : i + 2])
            i += 2
            continue
        if ch == "{":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "}":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if depth == 0 and author_field[i : i + 3].lower() == "and":
            prev_ok = i == 0 or author_field[i - 1].isspace()
            next_idx = i + 3
            next_ok = next_idx < n and author_field[next_idx].isspace()
            if prev_ok and next_ok:
                part = "".join(buf).strip()
                if part:
                    parts.append(part)
                buf = []
                i = next_idx
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_bib_first_author_surname(author_field: str) -> str:
    authors = _split_top_level_and(author_field)
    if not authors:
        return ""
    first = authors[0].strip()
    # Split on top-level comma (Last, First)
    depth = 0
    comma_idx = -1
    for idx, ch in enumerate(first):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            comma_idx = idx
            break
    if comma_idx >= 0:
        return clean_latex_text(first[:comma_idx]).strip()
    cleaned = clean_latex_text(first)
    tokens = cleaned.split()
    return tokens[-1] if tokens else ""


def _surname_tokens(raw: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", clean_latex_text(raw).lower())


def _authors_match(bib_author_field: str, cr_authors: list[dict[str, Any]]) -> tuple[bool, str, str]:
    bib_surname = _extract_bib_first_author_surname(bib_author_field)
    bib_toks = _surname_tokens(bib_surname)
    if not bib_toks or not cr_authors:
        return True, bib_surname, ""

    first_cr = cr_authors[0] if isinstance(cr_authors[0], dict) else {}
    cr_raw = str(first_cr.get("family") or first_cr.get("name") or "").strip()
    cr_toks = _surname_tokens(cr_raw)
    if not cr_toks:
        return True, bib_surname, cr_raw

    matched = (bib_toks == cr_toks) or (bib_toks[-1] == cr_toks[-1])
    return matched, bib_surname, cr_raw


def _extract_bib_year(fields: dict[str, str]) -> int | None:
    for key in ("year", "date"):
        val = fields.get(key, "")
        m = _YEAR_RE.search(val)
        if m:
            return int(m.group(1))
    return None


def _extract_crossref_years(msg: dict[str, Any]) -> list[int]:
    years: list[int] = []
    for key in ("issued", "published", "published-print", "published-online", "created"):
        node = msg.get(key)
        if isinstance(node, dict):
            parts = node.get("date-parts")
            if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
                yr = parts[0][0]
                if isinstance(yr, int) and not isinstance(yr, bool):
                    if yr not in years:
                        years.append(yr)
        if key == "published-online" and years:
            # Prefer publication dates over `created` metadata timestamp when available.
            break
    return years


def _load_offline_fixture(path: Path) -> dict[str, Any]:
    raw = read_utf8_text(path)
    try:
        data = json.loads(raw, parse_constant=_reject_nonfinite_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ExtInputError(f"Malformed offline fixture JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ExtInputError(f"Offline fixture JSON in {path} must be a top-level object")

    normalized: dict[str, Any] = {}
    for k, v in data.items():
        if not isinstance(k, str):
            continue
        norm_k = normalize_doi(k).lower()
        normalized[norm_k] = v
    return normalized


def _fetch_crossref_work(norm_doi: str, *, timeout: float) -> tuple[int, dict[str, Any]]:
    quoted = urllib.parse.quote(norm_doi, safe="/")
    url = f"https://api.crossref.org/works/{quoted}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "llm-research-audit-paper/1.0 (mailto:research@example.org)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return 404, {}
        raise ExtInputError(f"CrossRef HTTP {exc.code} for DOI {norm_doi!r}: {exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ExtInputError(f"CrossRef network error for DOI {norm_doi!r}: {exc}") from exc

    try:
        parsed = json.loads(body, parse_constant=_reject_nonfinite_json_constant)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ExtInputError(f"Invalid CrossRef JSON response for DOI {norm_doi!r}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ExtInputError(f"CrossRef response for DOI {norm_doi!r} is not a JSON object")
    return status, parsed


def _validate_crossref_payload(
    norm_doi: str,
    payload: dict[str, Any],
    *,
    default_status: int = 200,
    allow_404: bool = False,
) -> int:
    err_val = payload.get("error")
    if err_val is not None and err_val != "" and err_val is not False:
        raise ExtInputError(f"CrossRef error for DOI {norm_doi!r}: {err_val!r}")

    if "status" not in payload:
        return default_status

    raw_status = payload["status"]
    if isinstance(raw_status, bool):
        raise ExtInputError(f"Invalid CrossRef status for DOI {norm_doi!r}: {raw_status!r}")
    if isinstance(raw_status, int):
        if raw_status == 200:
            return 200
        if allow_404 and raw_status == 404:
            return 404
        raise ExtInputError(f"Invalid CrossRef status for DOI {norm_doi!r}: {raw_status!r}")
    if isinstance(raw_status, str):
        if raw_status.strip().lower() == "ok":
            return 200
        raise ExtInputError(f"Invalid CrossRef status for DOI {norm_doi!r}: {raw_status!r}")
    raise ExtInputError(f"Invalid CrossRef status for DOI {norm_doi!r}: {raw_status!r}")


def verify_bib_dois(
    entries: dict[str, dict[str, str]],
    *,
    timeout: float = 10.0,
    offline_fixture: Path | None = None,
) -> dict[str, Any]:
    """Verify BibTeX entries carrying a `doi` field against CrossRef or an offline fixture."""
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0.0:
        raise ExtInputError(f"--timeout must be a positive finite number, got {timeout!r}")

    fixture_map = _load_offline_fixture(offline_fixture) if offline_fixture is not None else None

    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    skipped_no_doi: list[str] = []
    doi_results: list[dict[str, Any]] = []
    checked_dois = 0

    for key, fields in entries.items():
        raw_doi = fields.get("doi", "").strip()
        if not raw_doi:
            skipped_no_doi.append(key)
            continue

        norm_doi = normalize_doi(raw_doi)
        if not norm_doi:
            checked_dois += 1
            violations.append(
                {
                    "rule": "doi_invalid_format",
                    "key": key,
                    "raw_doi": raw_doi,
                    "detail": f"DOI field {raw_doi!r} is empty after stripping URL/scheme prefix",
                }
            )
            doi_results.append(
                {"key": key, "doi": "", "raw_doi": raw_doi, "status": None, "matched": False}
            )
            continue

        checked_dois += 1
        if fixture_map is not None:
            record = fixture_map.get(norm_doi.lower())
            if record is None:
                status, payload = 404, {}
            elif not isinstance(record, dict):
                raise ExtInputError(f"Invalid fixture entry for DOI {norm_doi!r}: expected object")
            else:
                status = _validate_crossref_payload(norm_doi, record, default_status=200, allow_404=True)
                payload = record
        else:
            status, payload = _fetch_crossref_work(norm_doi, timeout=timeout)
            if status != 404:
                status = _validate_crossref_payload(
                    norm_doi, payload, default_status=status, allow_404=False
                )

        if status == 404:
            violations.append(
                {
                    "rule": "doi_not_found",
                    "key": key,
                    "doi": norm_doi,
                    "detail": f"DOI {norm_doi!r} returned HTTP 404",
                }
            )
            doi_results.append({"key": key, "doi": norm_doi, "status": 404, "matched": False})
            continue

        msg = payload.get("message", payload)
        if not isinstance(msg, dict):
            raise ExtInputError(f"Malformed CrossRef payload for DOI {norm_doi!r}")

        entry_ok = True
        cr_titles = msg.get("title") if isinstance(msg.get("title"), list) else []
        bib_title = fields.get("title", "")
        if bib_title and cr_titles:
            title_ok, jaccard = _titles_match(bib_title, cr_titles)
            if not title_ok:
                entry_ok = False
                violations.append(
                    {
                        "rule": "doi_title_mismatch",
                        "key": key,
                        "doi": norm_doi,
                        "bib_title": clean_latex_text(bib_title),
                        "crossref_title": clean_latex_text(str(cr_titles[0])),
                        "token_jaccard": jaccard,
                    }
                )

        cr_authors = msg.get("author") if isinstance(msg.get("author"), list) else []
        bib_author = fields.get("author") or fields.get("editor") or ""
        if bib_author and cr_authors:
            author_ok, bib_surname, cr_surname = _authors_match(bib_author, cr_authors)
            if not author_ok:
                entry_ok = False
                violations.append(
                    {
                        "rule": "doi_author_mismatch",
                        "key": key,
                        "doi": norm_doi,
                        "bib_first_author": bib_surname,
                        "crossref_first_author": cr_surname,
                    }
                )

        bib_year = _extract_bib_year(fields)
        cr_years = _extract_crossref_years(msg)
        if bib_year is not None and cr_years and bib_year not in cr_years:
            nearest_year = min(cr_years, key=lambda y: abs(y - bib_year))
            diff = abs(bib_year - nearest_year)
            if diff >= 2:
                entry_ok = False
                violations.append(
                    {
                        "rule": "doi_year_mismatch",
                        "key": key,
                        "doi": norm_doi,
                        "bib_year": bib_year,
                        "crossref_years": cr_years,
                        "year_diff": diff,
                    }
                )
            elif diff == 1:
                warnings.append(
                    {
                        "rule": "doi_year_off_by_one",
                        "key": key,
                        "doi": norm_doi,
                        "bib_year": bib_year,
                        "crossref_years": cr_years,
                        "year_diff": 1,
                    }
                )

        doi_results.append({"key": key, "doi": norm_doi, "status": status, "matched": entry_ok})

    return {
        "checked_dois": checked_dois,
        "skipped_no_doi": skipped_no_doi,
        "doi_violations": violations,
        "doi_warnings": warnings,
        "doi_results": doi_results,
    }
