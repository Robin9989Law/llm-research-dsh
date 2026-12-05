#!/usr/bin/env python3
"""Zero-dependency statistical redline and confirmatory auditor.

Subcommands:
  mcnemar            Exact paired McNemar binomial test (Fraction-exact alpha).
  power              Connor (1987) paired two-sided sample-size estimation.
  null-check         Balanced Rademacher sign-flip Monte Carlo + Clopper-Pearson CI.
  cluster-bootstrap  Item-clustered bootstrap CI and Phipson-Smyth (2010) p-value.

Exit code contract:
  - Inference/calculation subcommands (mcnemar, power, cluster-bootstrap):
      0 on valid calculation (even when negative),
      1 ONLY when an explicit gate flag (--require-significant, --require-beat,
        --require-non-inferior) is passed and fails,
      2 on invalid arguments, missing/malformed inputs, n_clusters < 2, or
        INCOMPLETE_MISSING_ARMS.
  - Redline audit subcommand (null-check):
      0 when passed=True,
      1 when passed=False,
      2 on invalid arguments, missing/malformed inputs, or draws < min_draws.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Any

# Peter J. Acklam's rational approximation for the inverse standard normal CDF.
_ACKLAM_A = (
    -3.969683028665376e01,
    2.209460984245205e02,
    -2.759285104469687e02,
    1.383577518672690e02,
    -3.066479806614716e01,
    2.506628277459239e00,
)
_ACKLAM_B = (
    -5.447609879822406e01,
    1.615858368580409e02,
    -1.556989798598866e02,
    6.680131188771972e01,
    -1.328068155288572e01,
)
_ACKLAM_C = (
    -7.784894002430293e-03,
    -3.223964580411365e-01,
    -2.400758277161838e00,
    -2.549732539343734e00,
    4.374664141464968e00,
    2.938163982698783e00,
)
_ACKLAM_D = (
    7.784695709041462e-03,
    3.224671290700398e-01,
    2.445134137142996e00,
    3.754408661907416e00,
)


def _reject_nonfinite_json_constant(token: str) -> None:
    raise ValueError(f"Non-standard JSON constant {token!r}")


def normal_quantile(probability: float) -> float:
    """Return Phi^{-1}(p) using Peter J. Acklam's approximation."""
    if not math.isfinite(probability) or not 0.0 < probability < 1.0:
        raise ValueError(f"Probability must be strictly between 0 and 1, got {probability!r}")
    plow = 0.02425
    if probability < plow:
        q = math.sqrt(-2.0 * math.log(probability))
        return (
            (((((_ACKLAM_C[0] * q + _ACKLAM_C[1]) * q + _ACKLAM_C[2]) * q + _ACKLAM_C[3]) * q + _ACKLAM_C[4]) * q + _ACKLAM_C[5])
            / ((((_ACKLAM_D[0] * q + _ACKLAM_D[1]) * q + _ACKLAM_D[2]) * q + _ACKLAM_D[3]) * q + 1.0)
        )
    if probability > 1.0 - plow:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        return -(
            (((((_ACKLAM_C[0] * q + _ACKLAM_C[1]) * q + _ACKLAM_C[2]) * q + _ACKLAM_C[3]) * q + _ACKLAM_C[4]) * q + _ACKLAM_C[5])
            / ((((_ACKLAM_D[0] * q + _ACKLAM_D[1]) * q + _ACKLAM_D[2]) * q + _ACKLAM_D[3]) * q + 1.0)
        )
    q = probability - 0.5
    r = q * q
    return (
        (((((_ACKLAM_A[0] * r + _ACKLAM_A[1]) * r + _ACKLAM_A[2]) * r + _ACKLAM_A[3]) * r + _ACKLAM_A[4]) * r + _ACKLAM_A[5])
        * q
        / (((((_ACKLAM_B[0] * r + _ACKLAM_B[1]) * r + _ACKLAM_B[2]) * r + _ACKLAM_B[3]) * r + _ACKLAM_B[4]) * r + 1.0)
    )


def _finite_float(raw: Any, name: str) -> float:
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be a finite number, not bool")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number: {raw!r}") from exc
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {raw!r}")
    return val


def _fraction_prob(raw: str, name: str) -> Fraction:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty")
    try:
        # Reject NaN/Inf first via float check.
        _finite_float(cleaned, name)
        frac = Fraction(cleaned)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"Invalid {name}: {raw!r}") from exc
    if not Fraction(0) < frac < Fraction(1):
        raise ValueError(f"{name} must be strictly in (0, 1), got {raw!r}")
    return frac


def _load_jsonl_objects(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ValueError(f"Input file does not exist: {path}")
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8-sig") as f:
        for lineno, line in enumerate(f, start=1):
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw, parse_constant=_reject_nonfinite_json_constant)
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"{path}:{lineno}: malformed JSON ({exc})") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{lineno}: JSONL line must be an object")
            rows.append(obj)
    if not rows:
        raise ValueError(f"{path}: input JSONL is empty")
    return rows


# ---------------------------------------------------------------------------
# Subcommand 1: mcnemar
# ---------------------------------------------------------------------------


def exact_mcnemar_pvalue(b01: int, b10: int, *, alternative: str = "two-sided") -> Fraction:
    """Exact binomial McNemar p-value on discordant pairs under H0: p = 1/2."""
    if isinstance(b01, bool) or isinstance(b10, bool) or not isinstance(b01, int) or not isinstance(b10, int):
        raise ValueError("b01 and b10 must be integers")
    if b01 < 0 or b10 < 0:
        raise ValueError("b01 and b10 must be non-negative")
    n_disc = b01 + b10
    if n_disc == 0:
        return Fraction(1)
    if alternative == "two-sided":
        observed = math.comb(n_disc, b01)
        total = sum(
            weight
            for k in range(n_disc + 1)
            if (weight := math.comb(n_disc, k)) <= observed
        )
        return Fraction(total, 1 << n_disc)
    if alternative == "greater":
        total = sum(math.comb(n_disc, k) for k in range(b01, n_disc + 1))
        return Fraction(total, 1 << n_disc)
    raise ValueError(f"Unsupported alternative: {alternative!r}")


def run_mcnemar(
    *,
    b01: int | None,
    b10: int | None,
    input_path: Path | None,
    alpha_raw: str,
    n_tests: int,
    correction: str,
    alternative: str,
) -> dict[str, Any]:
    """Compute exact McNemar test from counts or paired JSONL outcomes."""
    if input_path is not None:
        if b01 is not None or b10 is not None:
            raise ValueError("Cannot combine --input with --b01/--b10")
        rows = _load_jsonl_objects(input_path)
        c01 = 0
        c10 = 0
        for idx, row in enumerate(rows, start=1):
            if "baseline_correct" not in row or "method_correct" not in row:
                raise ValueError(f"{input_path} row {idx}: missing baseline_correct or method_correct")
            base_ok = row["baseline_correct"]
            meth_ok = row["method_correct"]
            if not isinstance(base_ok, bool) or not isinstance(meth_ok, bool):
                raise ValueError(
                    f"{input_path} row {idx}: baseline_correct and method_correct must be strict booleans"
                )
            if not base_ok and meth_ok:
                c01 += 1
            elif base_ok and not meth_ok:
                c10 += 1
        b01_val, b10_val = c01, c10
    else:
        if b01 is None or b10 is None:
            raise ValueError("Must provide either --input or both --b01 and --b10")
        if b01 < 0 or b10 < 0:
            raise ValueError("--b01 and --b10 must be >= 0")
        b01_val, b10_val = b01, b10

    if n_tests < 1:
        raise ValueError("--n-tests must be >= 1")
    alpha_frac = _fraction_prob(alpha_raw, "--alpha")
    if correction == "none":
        if n_tests != 1:
            raise ValueError("--correction none requires --n-tests 1")
        alpha_adj = alpha_frac
    elif correction == "bonferroni":
        alpha_adj = alpha_frac / n_tests
    else:
        raise ValueError(f"Unsupported correction: {correction!r}")

    if not Fraction(0) < alpha_adj < Fraction(1):
        raise ValueError("Adjusted alpha must be strictly in (0, 1)")

    p_frac = exact_mcnemar_pvalue(b01_val, b10_val, alternative=alternative)
    significant = p_frac <= alpha_adj
    return {
        "significant": significant,
        "p_value": float(p_frac),
        "alpha_adjusted": float(alpha_adj),
        "b01": b01_val,
        "b10": b10_val,
        "n_discordant": b01_val + b10_val,
        "alternative": alternative,
        "correction": correction,
    }


# ---------------------------------------------------------------------------
# Subcommand 2: power (Connor 1987)
# ---------------------------------------------------------------------------


def run_power(*, p01: float, p10: float, alpha: float, power: float) -> dict[str, Any]:
    """Compute Connor (1987) paired two-sided sample size."""
    p01_val = _finite_float(p01, "--p01")
    p10_val = _finite_float(p10, "--p10")
    alpha_val = _finite_float(alpha, "--alpha")
    power_val = _finite_float(power, "--power")

    if not 0.0 < alpha_val < 1.0:
        raise ValueError(f"--alpha must be strictly in (0, 1), got {alpha_val}")
    if not 0.5 < power_val < 1.0:
        raise ValueError(f"--power must be strictly in (0.5, 1), got {power_val}")
    if p01_val < 0.0 or p10_val < 0.0 or p01_val + p10_val > 1.0:
        raise ValueError("Require p01 >= 0, p10 >= 0, and p01 + p10 <= 1")
    if p01_val == p10_val:
        raise ValueError("p01 and p10 must differ (non-zero effect size required)")

    delta = abs(p10_val - p01_val)
    discordant = p01_val + p10_val
    variance = max(0.0, discordant - delta * delta)
    z_alpha = normal_quantile(1.0 - alpha_val / 2.0)
    z_power = normal_quantile(power_val)
    width = z_alpha * math.sqrt(discordant) + z_power * math.sqrt(variance)
    if not math.isfinite(width) or width <= 0.0:
        raise ValueError("Computed non-positive Connor width")
    required = (width * width) / (delta * delta)
    if not math.isfinite(required) or required <= 0.0:
        raise ValueError("Sample-size calculation produced invalid value")
    nearest = round(required)
    if abs(required - nearest) <= 1e-8:
        required_n = max(nearest, 1)
    else:
        required_n = max(math.ceil(required - 1e-12), 1)
    return {
        "required_n": required_n,
        "p01": p01_val,
        "p10": p10_val,
        "alpha": alpha_val,
        "power": power_val,
        "citation": "Connor (1987)",
    }


# ---------------------------------------------------------------------------
# Subcommand 3: null-check
# ---------------------------------------------------------------------------


def _binomial_cdf_le(k: int, n: int, p: float) -> float:
    """Compute P(X <= k) for X ~ Bin(n, p) in log-space to avoid overflow."""
    if k < 0:
        return 0.0
    if k >= n or p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    log_p = math.log(p)
    log_q = math.log1p(-p)
    log_n_fact = math.lgamma(n + 1)
    total = 0.0
    for j in range(k + 1):
        log_pmf = log_n_fact - math.lgamma(j + 1) - math.lgamma(n - j + 1) + j * log_p + (n - j) * log_q
        total += math.exp(log_pmf)
    return min(1.0, total)


def clopper_pearson_upper(hits: int, draws: int, alpha: float) -> float:
    """Exact one-sided (1 - alpha) Clopper-Pearson upper confidence bound for hits/draws."""
    if hits >= draws:
        return 1.0
    if hits == 0:
        return 1.0 - (alpha ** (1.0 / draws))
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _binomial_cdf_le(hits, draws, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def student_t_cdf(t: float, df: int) -> float:
    """Exact Student-t CDF for integer degrees of freedom df >= 1."""
    if isinstance(df, bool) or not isinstance(df, int) or df < 1:
        raise ValueError(f"df must be an integer >= 1, got {df!r}")
    if not math.isfinite(t):
        if math.isnan(t):
            raise ValueError("t must not be NaN")
        return 1.0 if t > 0.0 else 0.0
    if t == 0.0:
        return 0.5
    if t < 0.0:
        return 1.0 - student_t_cdf(-t, df)

    root_df = math.sqrt(df)
    r = math.hypot(t, root_df)
    s = t / r
    c = root_df / r
    c2 = c * c
    if df == 1:
        a = (2.0 / math.pi) * math.atan(t)
    elif df % 2 == 1:
        theta = math.atan2(t, root_df)
        term = 1.0
        poly = 1.0
        for k in range(2, df - 1, 2):
            term *= (k / (k + 1.0)) * c2
            poly += term
        a = (2.0 / math.pi) * (theta + s * c * poly)
    else:
        term = 1.0
        poly = 1.0
        for k in range(1, df - 1, 2):
            term *= (k / (k + 1.0)) * c2
            poly += term
        a = s * poly
    return 0.5 * (1.0 + min(1.0, max(0.0, a)))


def student_t_quantile(probability: float, df: int) -> float:
    """Return Student-t quantile t_{p, df} via exact integer-df trig CDF + bisection."""
    if isinstance(df, bool) or not isinstance(df, int) or df < 1:
        raise ValueError(f"df must be an integer >= 1, got {df!r}")
    if not math.isfinite(probability) or not 0.0 < probability < 1.0:
        raise ValueError(f"Probability must be strictly between 0 and 1, got {probability!r}")
    if probability == 0.5:
        return 0.0
    if probability < 0.5:
        return -student_t_quantile(1.0 - probability, df)

    lo = 0.0
    hi = 2.0
    while student_t_cdf(hi, df) < probability and hi < 1e100:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if student_t_cdf(mid, df) < probability:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _rademacher_draw_is_hit(
    d_signed: list[float],
    *,
    t_crit: float | None = None,
    z_crit: float | None = None,
    alpha: float,
) -> bool:
    n = len(d_signed)
    if n == 0:
        return False
    # Exact check for constant vector (all elements equal), avoiding variance underflow.
    if all(x == d_signed[0] for x in d_signed):
        if d_signed[0] == 0.0:
            return False
        return (2.0 * (0.5 ** n)) <= alpha
    if n < 2:
        return False
    max_abs = max(abs(x) for x in d_signed)
    if max_abs == 0.0:
        return False
    scaled = [x / max_abs for x in d_signed]
    mean = sum(scaled) / n
    ss = sum((x - mean) * (x - mean) for x in scaled)
    if ss <= 0.0:
        if mean == 0.0:
            return False
        n_nonzero = sum(1 for x in d_signed if x != 0.0)
        return (2.0 * (0.5 ** n_nonzero)) <= alpha
    sd = math.sqrt(ss / (n - 1))
    se = sd / math.sqrt(n)
    if se == 0.0:
        return False
    if t_crit is not None:
        crit = t_crit
    elif z_crit is not None:
        crit = z_crit
    else:
        crit = student_t_quantile(1.0 - alpha / 2.0, n - 1)
    return abs(mean) / se >= crit


def run_null_check(
    *,
    input_path: Path | None,
    diffs_raw: list[float] | None,
    draws: int,
    min_draws: int,
    max_fpr: float,
    alpha: float,
    seed: int,
) -> dict[str, Any]:
    """Run fixed-seed balanced Rademacher sign-flip null check."""
    if input_path is not None and diffs_raw is not None:
        raise ValueError("Cannot combine --input with --diffs")
    if input_path is None and diffs_raw is None:
        raise ValueError("Must provide either --input or --diffs")

    if min_draws < 1:
        raise ValueError("--min-draws must be >= 1")
    if draws < 1 or draws < min_draws:
        raise ValueError(f"--draws ({draws}) must be >= --min-draws ({min_draws}) and >= 1")
    max_fpr_val = _finite_float(max_fpr, "--max-fpr")
    alpha_val = _finite_float(alpha, "--alpha")
    if not 0.0 < max_fpr_val < 1.0:
        raise ValueError(f"--max-fpr must be strictly in (0, 1), got {max_fpr_val}")
    if not 0.0 < alpha_val < 1.0:
        raise ValueError(f"--alpha must be strictly in (0, 1), got {alpha_val}")

    diffs: list[float] = []
    if input_path is not None:
        rows = _load_jsonl_objects(input_path)
        for idx, row in enumerate(rows, start=1):
            if "baseline_score" not in row or "method_score" not in row:
                raise ValueError(f"{input_path} row {idx}: missing baseline_score or method_score")
            b_score = _finite_float(row["baseline_score"], f"row {idx} baseline_score")
            m_score = _finite_float(row["method_score"], f"row {idx} method_score")
            diffs.append(m_score - b_score)
    else:
        assert diffs_raw is not None
        if not diffs_raw:
            raise ValueError("--diffs must contain at least one value")
        diffs = [_finite_float(v, "--diffs element") for v in diffs_raw]

    n = len(diffs)
    t_crit = student_t_quantile(1.0 - alpha_val / 2.0, n - 1) if n >= 2 else None
    rng = random.Random(seed)
    hits = 0
    for _ in range(draws):
        d_signed = [d if rng.randrange(2) else -d for d in diffs]
        if _rademacher_draw_is_hit(d_signed, t_crit=t_crit, alpha=alpha_val):
            hits += 1

    empirical_fpr = hits / draws
    ci_upper = clopper_pearson_upper(hits, draws, alpha_val)
    passed = (empirical_fpr <= max_fpr_val) and (ci_upper <= max_fpr_val)
    return {
        "passed": passed,
        "draws": draws,
        "hits": hits,
        "empirical_fpr": empirical_fpr,
        "ci_upper": ci_upper,
        "max_fpr": max_fpr_val,
        "seed": seed,
    }


# ---------------------------------------------------------------------------
# Subcommand 4: cluster-bootstrap
# ---------------------------------------------------------------------------


def _percentile(sorted_vals: list[float], q: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _extract_item_id(row: dict[str, Any], idx: int) -> str:
    val = row.get("item_id")
    if val is None or isinstance(val, (bool, dict, list)):
        raise ValueError(f"row {idx}: invalid or missing item_id")
    s = str(val).strip()
    if not s:
        raise ValueError(f"row {idx}: blank item_id")
    return s


def _extract_outcome(row: dict[str, Any], idx: int) -> float:
    if "score" in row and row["score"] is not None:
        return _finite_float(row["score"], f"row {idx} score")
    if "correct" in row:
        val = row["correct"]
        if not isinstance(val, bool):
            raise ValueError(f"row {idx}: correct must be a strict boolean")
        return 1.0 if val else 0.0
    raise ValueError(f"row {idx}: must contain numeric 'score' or boolean 'correct'")


def _norm_meta_field(val: Any) -> tuple[bool, str]:
    if val is None:
        return (False, "")
    if isinstance(val, (dict, list)):
        return (True, json.dumps(val, sort_keys=True, ensure_ascii=False))
    return (True, str(val).strip())


def run_cluster_bootstrap(
    *,
    input_path: Path,
    treatment: str,
    control: str,
    expected_arms_raw: str | None,
    n_boot: int,
    seed: int,
    alpha: float,
    margin: float | None,
    require_non_inferior: bool,
) -> tuple[dict[str, Any], int]:
    """Run item-clustered bootstrap; return (payload, exit_code_override_or_0)."""
    treatment_clean = treatment.strip()
    control_clean = control.strip()
    if not treatment_clean or not control_clean:
        raise ValueError("--treatment and --control must be non-empty")
    if treatment_clean == control_clean:
        raise ValueError("--treatment and --control must be distinct")
    if n_boot < 1:
        raise ValueError("--n-boot must be >= 1")
    alpha_val = _finite_float(alpha, "--alpha")
    if not 0.0 < alpha_val < 1.0:
        raise ValueError(f"--alpha must be strictly in (0, 1), got {alpha_val}")
    margin_val: float | None = None
    if margin is not None:
        margin_val = _finite_float(margin, "--non-inferiority-margin")
        if margin_val < 0.0:
            raise ValueError("--non-inferiority-margin must be >= 0")
    if require_non_inferior and margin_val is None:
        raise ValueError("--require-non-inferior requires --non-inferiority-margin")

    expected_arms: list[str] = []
    if expected_arms_raw is not None:
        expected_arms = [part.strip() for part in expected_arms_raw.split(",") if part.strip()]
        if not expected_arms:
            raise ValueError("--expected-arms must not be empty when provided")

    rows = _load_jsonl_objects(input_path)
    arm_items: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    arm_meta: dict[str, dict[str, list[tuple[tuple[bool, str], tuple[bool, str]]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for idx, row in enumerate(rows, start=1):
        item_id = _extract_item_id(row, idx)
        arm = row.get("arm")
        if not isinstance(arm, str) or not arm.strip():
            raise ValueError(f"row {idx}: missing or invalid arm")
        outcome = _extract_outcome(row, idx)
        arm_clean = arm.strip()
        arm_items[arm_clean][item_id].append(outcome)
        arm_meta[arm_clean][item_id].append(
            (_norm_meta_field(row.get("model")), _norm_meta_field(row.get("template")))
        )

    required_arms = list(dict.fromkeys([treatment_clean, control_clean, *expected_arms]))
    missing_arms = [arm for arm in required_arms if arm not in arm_items]
    if missing_arms:
        return (
            {
                "status": "INCOMPLETE_MISSING_ARMS",
                "missing_arms": missing_arms,
                "n_clusters": 0,
                "n_boot": n_boot,
                "seed": seed,
                "observed_diff": None,
                "ci_low": None,
                "ci_high": None,
                "p_value": None,
                "beat": False,
                "non_inferior": False if margin_val is not None else None,
            },
            2,
        )

    ref_arm = required_arms[0]
    ref_items = set(arm_items[ref_arm])
    mismatched_arms: list[str] = []
    for arm_name in required_arms[1:]:
        if set(arm_items[arm_name]) != ref_items:
            mismatched_arms.append(arm_name)
            continue
        for cid in ref_items:
            if len(arm_items[arm_name][cid]) != len(arm_items[ref_arm][cid]) or sorted(
                arm_meta[arm_name][cid]
            ) != sorted(arm_meta[ref_arm][cid]):
                mismatched_arms.append(arm_name)
                break
    if mismatched_arms:
        return (
            {
                "status": "INCOMPLETE_MISSING_ARMS",
                "missing_arms": [],
                "mismatched_arms": mismatched_arms,
                "n_clusters": len(ref_items),
                "n_boot": n_boot,
                "seed": seed,
                "observed_diff": None,
                "ci_low": None,
                "ci_high": None,
                "p_value": None,
                "beat": False,
                "non_inferior": False if margin_val is not None else None,
            },
            2,
        )

    cluster_ids = sorted(ref_items)
    n_clusters = len(cluster_ids)
    if n_clusters < 2:
        raise ValueError(f"Cluster bootstrap requires n_clusters >= 2, got {n_clusters}")

    cluster_diffs = [
        (sum(arm_items[treatment_clean][cid]) / len(arm_items[treatment_clean][cid]))
        - (sum(arm_items[control_clean][cid]) / len(arm_items[control_clean][cid]))
        for cid in cluster_ids
    ]
    observed_diff = sum(cluster_diffs) / n_clusters

    rng = random.Random(seed)
    boot_diffs: list[float] = []
    for _ in range(n_boot):
        draw_sum = 0.0
        for _ in range(n_clusters):
            draw_sum += cluster_diffs[rng.randrange(n_clusters)]
        boot_diffs.append(draw_sum / n_clusters)

    boot_sorted = sorted(boot_diffs)
    ci_low = _percentile(boot_sorted, alpha_val / 2.0)
    ci_high = _percentile(boot_sorted, 1.0 - alpha_val / 2.0)
    abs_obs = abs(observed_diff)
    k = sum(1 for b in boot_diffs if abs(b - observed_diff) >= abs_obs)
    p_value = (k + 1) / (n_boot + 1)
    beat = ci_low > 0.0
    non_inferior = (ci_low >= -margin_val) if margin_val is not None else None

    return (
        {
            "status": "OK",
            "n_clusters": n_clusters,
            "n_boot": n_boot,
            "seed": seed,
            "observed_diff": observed_diff,
            "ci_low": ci_low,
            "ci_high": ci_high,
            "p_value": p_value,
            "beat": beat,
            "non_inferior": non_inferior,
        },
        0,
    )


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Zero-dependency statistical redline and confirmatory auditor."
    )
    parser.add_argument("--json", action="store_true", dest="json_global", help="Emit JSON output.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # mcnemar
    p_mc = subparsers.add_parser("mcnemar", allow_abbrev=False, help="Exact paired McNemar binomial test.")
    p_mc.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_mc.add_argument(
        "--b01",
        type=int,
        default=None,
        help="Pairs where baseline wrong, method right / method wins (baseline_correct=False, method_correct=True).",
    )
    p_mc.add_argument(
        "--b10",
        type=int,
        default=None,
        help="Pairs where baseline right, method wrong / baseline wins (baseline_correct=True, method_correct=False).",
    )
    p_mc.add_argument("--input", type=Path, default=None, help="Paired JSONL (baseline_correct, method_correct).")
    p_mc.add_argument("--alpha", type=str, default="0.05", help="Decimal significance level in (0, 1).")
    p_mc.add_argument("--n-tests", type=int, default=1, help="Number of comparisons.")
    p_mc.add_argument("--correction", choices=("none", "bonferroni"), default="none")
    p_mc.add_argument(
        "--alternative",
        choices=("two-sided", "greater"),
        default="two-sided",
        help="Test direction: 'two-sided' or 'greater' (one-sided test for method wins, b01 > b10).",
    )
    p_mc.add_argument("--require-significant", action="store_true", help="Exit 1 if not significant.")

    # power
    p_pw = subparsers.add_parser("power", allow_abbrev=False, help="Connor (1987) paired two-sided sample size.")
    p_pw.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_pw.add_argument("--p01", type=float, required=True, help="Proportion where treatment wins only.")
    p_pw.add_argument("--p10", type=float, required=True, help="Proportion where baseline wins only.")
    p_pw.add_argument("--alpha", type=float, default=0.05)
    p_pw.add_argument("--power", type=float, default=0.80)

    # null-check
    p_nc = subparsers.add_parser("null-check", allow_abbrev=False, help="Balanced Rademacher sign-flip null-rate check.")
    p_nc.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_nc.add_argument("--input", type=Path, default=None, help="Paired JSONL (baseline_score, method_score).")
    p_nc.add_argument("--diffs", type=float, nargs="+", default=None, help="Paired difference values.")
    p_nc.add_argument("--draws", type=int, default=200)
    p_nc.add_argument("--min-draws", type=int, default=50)
    p_nc.add_argument("--max-fpr", type=float, default=0.10)
    p_nc.add_argument("--alpha", type=float, default=0.05)
    p_nc.add_argument("--seed", type=int, default=0)

    # cluster-bootstrap
    p_cb = subparsers.add_parser("cluster-bootstrap", allow_abbrev=False, help="Clustered bootstrap by item_id.")
    p_cb.add_argument("--json", action="store_true", dest="json_sub", help="Emit JSON output.")
    p_cb.add_argument("--input", type=Path, required=True, help="JSONL with item_id, arm, correct/score.")
    p_cb.add_argument("--treatment", type=str, required=True)
    p_cb.add_argument("--control", type=str, required=True)
    p_cb.add_argument("--expected-arms", type=str, default=None, help="Comma-separated expected arm names.")
    p_cb.add_argument("--n-boot", type=int, default=2000)
    p_cb.add_argument("--seed", type=int, default=0)
    p_cb.add_argument("--alpha", type=float, default=0.05)
    p_cb.add_argument("--non-inferiority-margin", type=float, default=None)
    gate = p_cb.add_mutually_exclusive_group()
    gate.add_argument("--require-beat", action="store_true", help="Exit 1 unless ci_low > 0.")
    gate.add_argument("--require-non-inferior", action="store_true", help="Exit 1 unless ci_low >= -margin.")

    return parser


def _emit(payload: dict[str, Any], *, use_json: bool) -> None:
    if use_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        summary = ", ".join(f"{k}={v}" for k, v in payload.items())
        print(summary)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    use_json = bool(args.json_global or getattr(args, "json_sub", False))

    try:
        if args.subcommand == "mcnemar":
            res = run_mcnemar(
                b01=args.b01,
                b10=args.b10,
                input_path=args.input,
                alpha_raw=args.alpha,
                n_tests=args.n_tests,
                correction=args.correction,
                alternative=args.alternative,
            )
            _emit(res, use_json=use_json)
            if args.require_significant and not res["significant"]:
                return 1
            return 0

        if args.subcommand == "power":
            res = run_power(p01=args.p01, p10=args.p10, alpha=args.alpha, power=args.power)
            _emit(res, use_json=use_json)
            return 0

        if args.subcommand == "null-check":
            res = run_null_check(
                input_path=args.input,
                diffs_raw=args.diffs,
                draws=args.draws,
                min_draws=args.min_draws,
                max_fpr=args.max_fpr,
                alpha=args.alpha,
                seed=args.seed,
            )
            _emit(res, use_json=use_json)
            return 0 if res["passed"] else 1

        if args.subcommand == "cluster-bootstrap":
            res, code = run_cluster_bootstrap(
                input_path=args.input,
                treatment=args.treatment,
                control=args.control,
                expected_arms_raw=args.expected_arms,
                n_boot=args.n_boot,
                seed=args.seed,
                alpha=args.alpha,
                margin=args.non_inferiority_margin,
                require_non_inferior=args.require_non_inferior,
            )
            _emit(res, use_json=use_json)
            if code != 0:
                return code
            if args.require_beat and not res["beat"]:
                return 1
            if args.require_non_inferior and not res["non_inferior"]:
                return 1
            return 0

        raise ValueError(f"Unknown subcommand: {args.subcommand}")

    except (ValueError, OSError, UnicodeError) as exc:
        if use_json:
            print(json.dumps({"error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
