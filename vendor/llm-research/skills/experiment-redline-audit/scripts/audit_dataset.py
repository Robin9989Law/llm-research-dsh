#!/usr/bin/env python3
"""Zero-dependency dataset redline auditor for JSONL splits and parallel corpora.

Checks:
  1. Single-file integrity (--input): malformed JSON, duplicate IDs, normalized
     text duplicates, label balance, and sparse-stratum warnings.
  2. Cross-split leakage (--splits): ID overlap and normalized text overlap
     across any pair of split files.
  3. Parallel corpus alignment (--parallel SRC TGT): missing/duplicate ID
     suffixes, missing pairs, and answer label mismatches after stripping the
     leading "<dataset>/" ID prefix.
  4. Append-only Holdout Access Ledger (--record-holdout / --check-holdout):
     records dataset SHA-256 access by run_kind and refuses confirmatory reuse
     (confirm / final_eval) if the same SHA-256 was previously accessed in
     explore / smoke / tune (HOLDOUT_CONTAMINATION).

Exits with code 1 if any redline violation is found (malformed JSON, missing/null/duplicate
IDs, cross-split overlap, missing parallel pairs, parallel label mismatches, or
holdout contamination).
Sparse strata emit warnings without hard-failing.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EXPLORE_RUN_KINDS = frozenset({"explore", "smoke", "tune"})
CONFIRMATORY_RUN_KINDS = frozenset({"confirm", "final_eval"})
ALLOWED_RUN_KINDS = EXPLORE_RUN_KINDS | CONFIRMATORY_RUN_KINDS
DEFAULT_HOLDOUT_LEDGER = Path(".research/holdout_access.jsonl")


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def _id_suffix(item_id: str) -> str:
    return item_id.split("/", 1)[1] if "/" in item_id else item_id


def _reject_nonfinite_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def _extract_id(row: dict, id_field: str) -> str | None:
    """Return non-empty string ID or None when missing, null, invalid type, or blank."""
    val = row.get(id_field)
    if val is None or isinstance(val, (bool, dict, list)):
        return None
    s = str(val).strip()
    return s if s else None


def _is_missing_label(row: dict, label_field: str) -> bool:
    if label_field not in row:
        return True
    val = row[label_field]
    if val is None:
        return True
    if isinstance(val, str) and not val.strip():
        return True
    return False


def _labels_equal(a: Any, b: Any) -> bool:
    """Deep equality distinguishing bool vs int at any nesting depth."""
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a.keys()) != set(b.keys()):
            return False
        return all(_labels_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if type(a) is not type(b) or len(a) != len(b):
            return False
        return all(_labels_equal(x, y) for x, y in zip(a, b))
    return a == b


def _load_jsonl(path: Path) -> tuple[list[dict], list[tuple[int, str]]]:
    rows: list[dict] = []
    errors: list[tuple[int, str]] = []
    with path.open(encoding="utf-8-sig") as f:
        for lineno, line in enumerate(f, start=1):
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw, parse_constant=_reject_nonfinite_json_constant)
                if not isinstance(obj, dict):
                    errors.append((lineno, "JSON line is not an object"))
                else:
                    rows.append(obj)
            except (json.JSONDecodeError, ValueError) as exc:
                if isinstance(exc, json.JSONDecodeError):
                    errors.append((lineno, f"JSONDecodeError: {exc.msg}"))
                else:
                    errors.append((lineno, f"JSONError: {exc}"))
    return rows, errors


def audit_single(
    path: Path,
    *,
    id_field: str,
    text_field: str,
    label_field: str,
    stratum_field: str | None,
    min_stratum_frac: float,
) -> dict:
    rows, errors = _load_jsonl(path)
    ids = [uid for r in rows if (uid := _extract_id(r, id_field)) is not None]
    missing_id = len(rows) - len(ids)
    id_counts = Counter(ids)
    dup_ids = {k: v for k, v in id_counts.items() if v > 1}

    texts = [
        norm_t
        for r in rows
        if text_field in r and r[text_field] is not None and (norm_t := _norm_text(str(r[text_field])))
    ]
    dup_texts = sum(v - 1 for v in Counter(texts).values() if v > 1)

    labels = Counter(
        str(r[label_field])
        for r in rows
        if not _is_missing_label(r, label_field)
    )
    max_label_dev = 0.0
    if labels:
        uniform = sum(labels.values()) / len(labels)
        max_label_dev = max(abs(c - uniform) / sum(labels.values()) for c in labels.values())

    warnings: list[str] = []
    if rows and not texts:
        warnings.append(
            f"all {len(rows)} rows lack non-empty `{text_field}` (verify --text-field)"
        )
    if rows and not labels:
        warnings.append(
            f"all {len(rows)} rows lack non-blank `{label_field}` (verify --label-field)"
        )
    if len(labels) == 1:
        only_label = next(iter(labels))
        warnings.append(
            f"single-class dataset: all {labels[only_label]} labeled rows have `{label_field}={only_label}`"
        )
    if dup_texts > 0:
        warnings.append(f"{dup_texts} normalized duplicate `{text_field}` values within {path.name}")
    strata: dict[str, int] = {}
    if stratum_field:
        st_counts = Counter(str(r[stratum_field]) for r in rows if stratum_field in r and r[stratum_field] is not None)
        strata = dict(st_counts)
        if st_counts and rows:
            for k, c in sorted(st_counts.items()):
                frac = c / len(rows)
                if frac < min_stratum_frac:
                    warnings.append(
                        f"sparse stratum `{stratum_field}={k}`: {c}/{len(rows)} ({frac:.1%} < {min_stratum_frac:.1%})"
                    )

    empty_file = len(rows) == 0
    hard_fail = bool(errors or missing_id or dup_ids or empty_file)
    return {
        "file": str(path),
        "n_rows": len(rows),
        "empty_file": empty_file,
        "n_unique_ids": len(id_counts),
        "n_duplicate_ids": len(dup_ids),
        "n_duplicate_id_rows": len(ids) - len(id_counts),
        "duplicate_ids_sample": sorted(dup_ids)[:10],
        "missing_id_rows": missing_id,
        "n_malformed_json_lines": len(errors),
        "malformed_json_lines": errors[:10],
        "duplicate_text_rows": dup_texts,
        "label_distribution": dict(labels),
        "max_label_dev_from_uniform": round(max_label_dev, 4),
        "strata": strata,
        "warnings": warnings,
        "passed": not hard_fail,
    }


def audit_splits(paths: list[Path], *, id_field: str, text_field: str) -> dict:
    loaded: list[tuple[Path, set[str], set[str], list[tuple[int, str]]]] = []
    malformed: dict[str, list[tuple[int, str]]] = {}
    malformed_counts: dict[str, int] = {}
    missing_id_rows: dict[str, int] = {}
    empty_splits: list[str] = []
    empty_text_splits: list[str] = []

    for p in paths:
        rows, errs = _load_jsonl(p)
        if errs:
            malformed[str(p)] = errs[:10]
            malformed_counts[str(p)] = len(errs)
        if len(rows) == 0:
            empty_splits.append(str(p))

        extracted = [_extract_id(r, id_field) for r in rows]
        missing_cnt = sum(1 for uid in extracted if uid is None)
        if missing_cnt > 0:
            missing_id_rows[str(p)] = missing_cnt
        ids = {uid for uid in extracted if uid is not None}

        texts: set[str] = set()
        for r in rows:
            val = r.get(text_field)
            if val is not None:
                norm_t = _norm_text(str(val))
                if norm_t:
                    texts.add(norm_t)
        if rows and not texts:
            empty_text_splits.append(str(p))

        loaded.append((p, ids, texts, errs))

    overlaps = []
    for i in range(len(loaded)):
        for j in range(i + 1, len(loaded)):
            p1, ids1, txt1, _ = loaded[i]
            p2, ids2, txt2, _ = loaded[j]
            id_ov = sorted(ids1 & ids2)
            txt_ov = sorted(txt1 & txt2)
            if id_ov or txt_ov:
                overlaps.append({
                    "pair": [str(p1), str(p2)],
                    "n_id_overlap": len(id_ov),
                    "id_overlap_sample": id_ov[:10],
                    "n_text_overlap": len(txt_ov),
                })

    insufficient_splits = len(paths) < 2
    hard_fail = bool(
        insufficient_splits
        or malformed
        or missing_id_rows
        or empty_splits
        or empty_text_splits
        or overlaps
    )
    return {
        "splits": [str(p) for p in paths],
        "n_splits": len(paths),
        "insufficient_splits": insufficient_splits,
        "empty_splits": empty_splits,
        "empty_text_splits": empty_text_splits,
        "n_malformed_total": sum(malformed_counts.values()),
        "malformed_counts": malformed_counts,
        "malformed": malformed,
        "n_missing_id_rows": sum(missing_id_rows.values()),
        "missing_id_rows": missing_id_rows,
        "overlaps": overlaps,
        "passed": not hard_fail,
    }


def _index_parallel_rows(
    rows: list[dict],
    *,
    id_field: str,
) -> tuple[dict[str, dict], int, int, list[str]]:
    """Index rows by ID suffix while tracking missing IDs, empty suffixes, and duplicate suffixes."""
    indexed: dict[str, dict] = {}
    missing_ids = 0
    empty_suffixes = 0
    duplicates: list[str] = []
    for row in rows:
        uid = _extract_id(row, id_field)
        if uid is None:
            missing_ids += 1
            continue
        suffix = _id_suffix(uid).strip()
        if not suffix:
            empty_suffixes += 1
            continue
        if suffix in indexed:
            duplicates.append(suffix)
        else:
            indexed[suffix] = row
    return indexed, missing_ids, empty_suffixes, sorted(set(duplicates))


def audit_parallel(
    src_path: Path,
    tgt_path: Path,
    *,
    id_field: str,
    label_field: str,
) -> dict:
    src_rows, src_errs = _load_jsonl(src_path)
    tgt_rows, tgt_errs = _load_jsonl(tgt_path)

    src_map, src_missing, src_empty_suffix, src_dups = _index_parallel_rows(src_rows, id_field=id_field)
    tgt_map, tgt_missing, tgt_empty_suffix, tgt_dups = _index_parallel_rows(tgt_rows, id_field=id_field)

    src_missing_labels = sum(1 for r in src_rows if _is_missing_label(r, label_field))
    tgt_missing_labels = sum(1 for r in tgt_rows if _is_missing_label(r, label_field))

    missing_in_tgt = sorted(set(src_map) - set(tgt_map))
    missing_in_src = sorted(set(tgt_map) - set(src_map))
    common = sorted(set(src_map) & set(tgt_map))
    mismatches = []
    for k in common:
        if _is_missing_label(src_map[k], label_field) or _is_missing_label(tgt_map[k], label_field):
            continue
        a = src_map[k][label_field]
        b = tgt_map[k][label_field]
        if not _labels_equal(a, b):
            mismatches.append({"id_suffix": k, "src": a, "tgt": b})

    empty_file = len(src_rows) == 0 or len(tgt_rows) == 0
    hard_fail = bool(
        empty_file
        or src_errs
        or tgt_errs
        or src_missing
        or tgt_missing
        or src_empty_suffix
        or tgt_empty_suffix
        or src_missing_labels
        or tgt_missing_labels
        or src_dups
        or tgt_dups
        or missing_in_tgt
        or missing_in_src
        or mismatches
    )
    return {
        "src": str(src_path),
        "tgt": str(tgt_path),
        "n_src_rows": len(src_rows),
        "n_tgt_rows": len(tgt_rows),
        "empty_file": empty_file,
        "n_common": len(common),
        "src_missing_id_rows": src_missing,
        "tgt_missing_id_rows": tgt_missing,
        "src_empty_id_suffix_rows": src_empty_suffix,
        "tgt_empty_id_suffix_rows": tgt_empty_suffix,
        "src_missing_label_rows": src_missing_labels,
        "tgt_missing_label_rows": tgt_missing_labels,
        "n_src_duplicate_id_suffixes": len(src_dups),
        "n_tgt_duplicate_id_suffixes": len(tgt_dups),
        "src_duplicate_id_suffixes": src_dups[:10],
        "tgt_duplicate_id_suffixes": tgt_dups[:10],
        "missing_in_tgt": len(missing_in_tgt),
        "missing_in_src": len(missing_in_src),
        "n_label_mismatches": len(mismatches),
        "mismatch_sample": mismatches[:10],
        "n_malformed_src": len(src_errs),
        "n_malformed_tgt": len(tgt_errs),
        "malformed": {"src": src_errs[:10], "tgt": tgt_errs[:10]},
        "passed": not hard_fail,
    }


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _load_holdout_ledger(ledger_path: Path) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    if not ledger_path.exists():
        return [], []
    rows, errors = _load_jsonl(ledger_path)
    valid_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        sha = row.get("dataset_sha256")
        rk = row.get("run_kind")
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.lower()):
            errors.append((idx, "Invalid or missing dataset_sha256 in ledger"))
            continue
        if rk not in ALLOWED_RUN_KINDS:
            errors.append((idx, f"Invalid run_kind in ledger: {rk!r}"))
            continue
        norm_row = dict(row)
        norm_row["dataset_sha256"] = sha.lower()
        valid_rows.append(norm_row)
    return valid_rows, errors


def check_or_record_holdout(
    *,
    ledger_path: Path,
    dataset_sha256: str,
    split: str,
    run_kind: str,
    note: str,
    record: bool,
) -> dict[str, Any]:
    """Check (and optionally append to) the append-only holdout access ledger."""
    norm_sha = dataset_sha256.strip().lower()
    if not SHA256_RE.fullmatch(norm_sha):
        return {
            "ledger": str(ledger_path),
            "dataset_sha256": dataset_sha256,
            "run_kind": run_kind,
            "status": "INVALID_DATASET_SHA256",
            "recorded": False,
            "passed": False,
        }
    if run_kind not in ALLOWED_RUN_KINDS:
        return {
            "ledger": str(ledger_path),
            "dataset_sha256": norm_sha,
            "run_kind": run_kind,
            "status": "INVALID_RUN_KIND",
            "recorded": False,
            "passed": False,
        }

    existing, ledger_errors = _load_holdout_ledger(ledger_path)
    if ledger_errors:
        return {
            "ledger": str(ledger_path),
            "dataset_sha256": norm_sha,
            "run_kind": run_kind,
            "status": "MALFORMED_LEDGER",
            "ledger_errors": ledger_errors[:10],
            "recorded": False,
            "passed": False,
        }

    prior_explore = [
        entry
        for entry in existing
        if entry["dataset_sha256"] == norm_sha and entry["run_kind"] in EXPLORE_RUN_KINDS
    ]
    if run_kind in CONFIRMATORY_RUN_KINDS and prior_explore:
        return {
            "ledger": str(ledger_path),
            "dataset_sha256": norm_sha,
            "split": split,
            "run_kind": run_kind,
            "status": "HOLDOUT_CONTAMINATION",
            "prior_exploratory_count": len(prior_explore),
            "prior_exploratory_sample": prior_explore[:5],
            "recorded": False,
            "passed": False,
        }

    entry = {
        "dataset_sha256": norm_sha,
        "split": split,
        "run_kind": run_kind,
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "note": note,
    }
    if record:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return {
        "ledger": str(ledger_path),
        "dataset_sha256": norm_sha,
        "split": split,
        "run_kind": run_kind,
        "status": "RECORDED" if record else "CLEAN",
        "prior_exploratory_count": len(prior_explore),
        "recorded": record,
        "entry": entry if record else None,
        "passed": True,
    }


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, description="Audit JSONL datasets for scientific redlines.")
    ap.add_argument("--input", type=Path, help="Single JSONL file to audit.")
    ap.add_argument("--splits", nargs="+", type=Path, help="Split JSONL files to check for cross-split leakage.")
    ap.add_argument("--parallel", nargs=2, type=Path, metavar=("SRC", "TGT"), help="Parallel JSONL pair to align-check.")
    ap.add_argument("--id-field", default="id")
    ap.add_argument("--text-field", default="question")
    ap.add_argument("--label-field", default="answer")
    ap.add_argument("--stratum-field", default="difficulty")
    ap.add_argument("--min-stratum-frac", type=float, default=0.05)
    ap.add_argument("--record-holdout", action="store_true", help="Append a holdout access record to the ledger.")
    ap.add_argument("--check-holdout", action="store_true", help="Check holdout ledger for contamination without appending.")
    ap.add_argument("--holdout-ledger", type=Path, default=DEFAULT_HOLDOUT_LEDGER, help="Holdout ledger JSONL path.")
    ap.add_argument("--dataset-file", type=Path, help="Dataset file whose SHA-256 is recorded/checked.")
    ap.add_argument("--dataset-sha256", help="Explicit 64-char hex dataset SHA-256.")
    ap.add_argument("--split", default="", help="Dataset split name (e.g., dev, test, holdout).")
    ap.add_argument(
        "--run-kind",
        choices=sorted(ALLOWED_RUN_KINDS),
        help="Run kind: explore | smoke | tune | confirm | final_eval.",
    )
    ap.add_argument("--note", default="", help="Optional note for the holdout ledger entry.")
    ap.add_argument("--json", action="store_true", help="Print machine-readable JSON summary.")
    args = ap.parse_args()

    if not any([args.input, args.splits, args.parallel, args.record_holdout, args.check_holdout]):
        ap.error("specify at least one of --input, --splits, --parallel, --record-holdout, or --check-holdout")
    if args.record_holdout and args.check_holdout:
        ap.error("--record-holdout and --check-holdout are mutually exclusive")
    if args.record_holdout or args.check_holdout:
        if not args.dataset_file and not args.dataset_sha256:
            ap.error("--record-holdout/--check-holdout requires --dataset-file or --dataset-sha256")
        if args.record_holdout:
            if not args.split.strip():
                ap.error("--record-holdout requires non-empty --split")
            if not args.run_kind:
                ap.error("--record-holdout requires --run-kind")

    report: dict = {"passed": True}
    try:
        if args.input:
            res = audit_single(
                args.input,
                id_field=args.id_field,
                text_field=args.text_field,
                label_field=args.label_field,
                stratum_field=args.stratum_field or None,
                min_stratum_frac=args.min_stratum_frac,
            )
            report["single"] = res
            report["passed"] = report["passed"] and res["passed"]
        if args.splits:
            res = audit_splits(args.splits, id_field=args.id_field, text_field=args.text_field)
            report["splits"] = res
            report["passed"] = report["passed"] and res["passed"]
        if args.parallel:
            res = audit_parallel(
                args.parallel[0],
                args.parallel[1],
                id_field=args.id_field,
                label_field=args.label_field,
            )
            report["parallel"] = res
            report["passed"] = report["passed"] and res["passed"]
        if args.record_holdout or args.check_holdout:
            sha = args.dataset_sha256.strip().lower() if args.dataset_sha256 else ""
            if args.dataset_file:
                file_sha = _compute_file_sha256(args.dataset_file)
                if sha and sha != file_sha:
                    res = {
                        "ledger": str(args.holdout_ledger),
                        "dataset_sha256": sha,
                        "file_sha256": file_sha,
                        "status": "DATASET_SHA256_MISMATCH",
                        "recorded": False,
                        "passed": False,
                    }
                else:
                    sha = file_sha
                    res = check_or_record_holdout(
                        ledger_path=args.holdout_ledger,
                        dataset_sha256=sha,
                        split=args.split.strip() or "holdout",
                        run_kind=args.run_kind or "confirm",
                        note=args.note,
                        record=args.record_holdout,
                    )
            else:
                res = check_or_record_holdout(
                    ledger_path=args.holdout_ledger,
                    dataset_sha256=sha,
                    split=args.split.strip() or "holdout",
                    run_kind=args.run_kind or "confirm",
                    note=args.note,
                    record=args.record_holdout,
                )
            report["holdout"] = res
            report["passed"] = report["passed"] and res["passed"]
    except OSError as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        if args.json:
            print(json.dumps({"passed": False, "error": err_msg}, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {err_msg}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        if "single" in report:
            s = report["single"]
            status = "PASS" if s["passed"] else "FAIL"
            print(
                f"[{status}] {s['file']}: rows={s['n_rows']}, unique_ids={s['n_unique_ids']}, "
                f"dup_id_rows={s['n_duplicate_id_rows']}, missing_ids={s['missing_id_rows']}, "
                f"malformed={s['n_malformed_json_lines']}, empty_file={s['empty_file']}"
            )
            print(f"  labels={s['label_distribution']} (max_dev={s['max_label_dev_from_uniform']:.1%})")
            for w in s["warnings"]:
                print(f"  WARNING: {w}")
        if "splits" in report:
            sp = report["splits"]
            status = "PASS" if sp["passed"] else "FAIL"
            print(
                f"[{status}] cross-split leakage check ({sp['n_splits']} files): "
                f"insufficient_splits={sp['insufficient_splits']}, "
                f"empty_splits={len(sp['empty_splits'])}, empty_text_splits={len(sp['empty_text_splits'])}, "
                f"missing_ids={sp['n_missing_id_rows']}, malformed={sp['n_malformed_total']}, "
                f"overlaps={sp['overlaps']}"
            )
        if "parallel" in report:
            pa = report["parallel"]
            status = "PASS" if pa["passed"] else "FAIL"
            print(
                f"[{status}] parallel alignment: common={pa['n_common']}, "
                f"rows=(src:{pa['n_src_rows']}, tgt:{pa['n_tgt_rows']}), "
                f"missing_tgt={pa['missing_in_tgt']}, missing_src={pa['missing_in_src']}, "
                f"label_mismatches={pa['n_label_mismatches']}, "
                f"missing_labels=(src:{pa['src_missing_label_rows']}, tgt:{pa['tgt_missing_label_rows']}), "
                f"dup_suffixes=(src:{pa['n_src_duplicate_id_suffixes']}, tgt:{pa['n_tgt_duplicate_id_suffixes']}), "
                f"empty_suffixes=(src:{pa['src_empty_id_suffix_rows']}, tgt:{pa['tgt_empty_id_suffix_rows']}), "
                f"missing_ids=(src:{pa['src_missing_id_rows']}, tgt:{pa['tgt_missing_id_rows']}), "
                f"malformed=(src:{pa['n_malformed_src']}, tgt:{pa['n_malformed_tgt']})"
            )
        if "holdout" in report:
            ho = report["holdout"]
            status = "PASS" if ho["passed"] else "FAIL"
            print(
                f"[{status}] holdout ledger ({ho['status']}): sha256={ho['dataset_sha256']}, "
                f"run_kind={ho.get('run_kind', '')}, recorded={ho.get('recorded', False)}, "
                f"ledger={ho['ledger']}"
            )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
