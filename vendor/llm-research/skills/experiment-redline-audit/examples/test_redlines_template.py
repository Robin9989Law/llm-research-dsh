"""Reusable pytest redline counterexample templates.

Copy and adapt into a project's `tests/test_adversarial_redlines.py`.
Remember the Red-First rule: verify a test fails RED on the buggy code
before accepting a green pass.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
import json
import math
from pathlib import Path
import random
import re
import sys
from typing import Any, Callable, Iterable, NoReturn, Sequence


class GoldAccessTrap(dict):
    """Dictionary proxy that logs any read/inspection of protected gold keys.

    Recursively wraps nested dicts (including dicts inside lists/tuples) so
    nested path reads append to the root trap's ``reads``. Immune to broad
    ``try ... except Exception`` swallowing because reads still record into
    ``self.reads`` even if an exception is raised or caught.
    """

    def __init__(
        self,
        data: dict[str, Any],
        protected_keys: Sequence[str] = ("answer", "gold"),
        *,
        _reads: list[str] | None = None,
        _path: str = "",
    ):
        if isinstance(protected_keys, str):
            raise TypeError("protected_keys must be a sequence of key strings, not a bare str")
        self.protected = set(protected_keys)
        self.reads: list[str] = _reads if _reads is not None else []
        self._path = _path
        wrapped = {k: self._wrap(v, self._child_path(k)) for k, v in dict(data).items()}
        super().__init__(wrapped)

    def _child_path(self, key: Any) -> str:
        return f"{self._path}.{key}" if self._path else str(key)

    def _wrap(self, value: Any, path: str) -> Any:
        if isinstance(value, GoldAccessTrap):
            if value.reads is self.reads and value.protected == self.protected:
                return value
            return GoldAccessTrap(
                {k: v for k, v in dict.items(value)},
                protected_keys=tuple(self.protected),
                _reads=self.reads,
                _path=path,
            )
        if isinstance(value, dict):
            return GoldAccessTrap(
                value,
                protected_keys=tuple(self.protected),
                _reads=self.reads,
                _path=path,
            )
        if isinstance(value, list):
            return [self._wrap(item, f"{path}[{i}]") for i, item in enumerate(value)]
        if isinstance(value, tuple):
            return tuple(self._wrap(item, f"{path}[{i}]") for i, item in enumerate(value))
        return value

    def _hit(self, key: Any) -> None:
        if key in self.protected:
            self.reads.append(self._child_path(key))

    def _record_all_protected(self) -> None:
        def _walk(obj: Any, prefix: str) -> None:
            if isinstance(obj, dict):
                for k, v in dict.items(obj):
                    key_path = f"{prefix}.{k}" if prefix else str(k)
                    if k in self.protected:
                        self.reads.append(key_path)
                    _walk(v, key_path)
            elif isinstance(obj, (list, tuple)):
                for i, item in enumerate(obj):
                    _walk(item, f"{prefix}[{i}]")

        _walk(self, self._path)

    def __getitem__(self, key: str) -> Any:
        self._hit(key)
        return super().__getitem__(key)

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, self._wrap(value, self._child_path(key)))

    def __delitem__(self, key: str) -> None:
        self._hit(key)
        super().__delitem__(key)

    def _merge_mapping(self, items: Iterable[tuple[Any, Any]]) -> None:
        for k, v in items:
            if super().__contains__(k):
                self._hit(k)
            super().__setitem__(k, self._wrap(v, self._child_path(k)))

    def update(self, *args: Any, **kwargs: Any) -> None:
        if len(args) > 1:
            raise TypeError(f"update expected at most 1 argument, got {len(args)}")
        items: list[tuple[Any, Any]] = []
        if args:
            arg = args[0]
            if isinstance(arg, GoldAccessTrap):
                arg._record_all_protected()
            if hasattr(arg, "keys"):
                for k in arg.keys():
                    items.append((k, arg[k]))
            else:
                for k, v in arg:
                    items.append((k, v))
        for k, v in kwargs.items():
            items.append((k, v))
        self._merge_mapping(items)

    def __ior__(self, other: Any) -> GoldAccessTrap:
        if isinstance(other, GoldAccessTrap):
            other._record_all_protected()
        if hasattr(other, "keys"):
            items = [(k, other[k]) for k in other.keys()]
        else:
            try:
                it = iter(other)
            except TypeError:
                return NotImplemented
            items = [(k, v) for k, v in it]
        self._merge_mapping(items)
        return self

    def clear(self) -> None:
        self._record_all_protected()
        super().clear()

    def get(self, key: str, default: Any = None) -> Any:
        self._hit(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self._hit(key)
        return super().__contains__(key)

    def pop(self, key: str, *args: Any) -> Any:
        self._hit(key)
        return super().pop(key, *args)

    def popitem(self) -> tuple[str, Any]:
        key, val = super().popitem()
        self._hit(key)
        return key, val

    def setdefault(self, key: str, default: Any = None) -> Any:
        self._hit(key)
        if not super().__contains__(key):
            wrapped = self._wrap(default, self._child_path(key))
            super().__setitem__(key, wrapped)
            return wrapped
        return super().__getitem__(key)

    def copy(self) -> GoldAccessTrap:
        return GoldAccessTrap(
            {k: v for k, v in dict.items(self)},
            protected_keys=tuple(self.protected),
            _reads=self.reads,
            _path=self._path,
        )

    def keys(self):
        for k in super().keys():
            self._hit(k)
        return super().keys()

    def items(self):
        for k in super().keys():
            self._hit(k)
        return super().items()

    def values(self):
        for k in super().keys():
            self._hit(k)
        return super().values()

    def __iter__(self):
        for k in super().__iter__():
            self._hit(k)
            yield k

    def __reversed__(self):
        for k in super().__reversed__():
            self._hit(k)
            yield k

    def __str__(self) -> str:
        self._record_all_protected()
        return super().__str__()

    def __repr__(self) -> str:
        self._record_all_protected()
        return super().__repr__()

    def __format__(self, format_spec: str) -> str:
        self._record_all_protected()
        return super().__format__(format_spec)

    def __eq__(self, other: object) -> bool:
        self._record_all_protected()
        if isinstance(other, GoldAccessTrap):
            other._record_all_protected()
        return super().__eq__(other)

    def __ne__(self, other: object) -> bool:
        self._record_all_protected()
        if isinstance(other, GoldAccessTrap):
            other._record_all_protected()
        return super().__ne__(other)

    def assert_zero_reads(self) -> None:
        assert not self.reads, f"Online pipeline accessed protected gold fields: {self.reads}"


# Counterexamples every thinking-model MCQ / answer parser must handle cleanly.
# Format: (raw_model_output, expected_parsed_letter_or_None)
THINK_PARSER_CASES: list[tuple[str, str | None]] = [
    ("", None),
    ("   \n\t  ", None),
    ("答案:B", "B"),
    ("答案：B", "B"),  # Chinese full-width colon
    ("答案：**B**", "B"),  # Markdown bold
    ("Answer: **C**", "C"),  # English Markdown bold
    ("<think>Answer: B</think>", None),  # Closed think block with no outside text
    ("<think>Wait, could the answer be B? Let me re-check...", None),  # Unclosed truncation must fail
    ("<think>Maybe answer is B? No, wait.</think>\nAnswer: C", "C"),  # Closed think block stripped first
    ("<THINK>Internal Answer: A</THINK>\nAnswer: D", "D"),  # Case-insensitive think tags
    ("<think >Internal Answer: A</think >\nAnswer: B", "B"),  # Spaces/attributes in think tags
    ("<think>First Answer: A</think><think>Second Answer: B</think>\nAnswer: D", "D"),  # Sequential closed blocks
    ("<think>First</think>\n<think>Unclosed tail Answer: B", None),  # Closed + unclosed truncation must fail
    ("The answer is A good approximation, so choose C.\nAnswer: C", "C"),
    ("The answer is A good approximation, so choose C.", None),  # Do not match prose "A good"
    ("<think>Outer <think>inner B</think> still thinking</think>\nAnswer: C", "C"),  # Nested closed think blocks
    ("<think>Outer <think>inner</think> unclosed outer\nAnswer: B", None),  # Nested unclosed truncation must fail
    ('<think type="cot">inner</think>\nAnswer: C', "C"),  # Attributes in think tag
]

# Separate boundary cases for prompts prefilled inside an open `<think>` block (`depth >= 1`).
PREFILLED_THINK_PARSER_CASES: list[tuple[str, str | None]] = [
    ("Still reasoning without closing tag\nAnswer: B", None),
    ("Reasoning finished</think>\nAnswer: B", "B"),
    ("Inner <think>nested</think> then close</think>\nAnswer: C", "C"),
    ("Closed</think>\n<think>Reopened without closing\nAnswer: D", None),
]


def check_parser_redlines(
    parse_fn: Callable[[str], tuple[str | None, str]],
    cases: Sequence[tuple[str, str | None]] = THINK_PARSER_CASES,
) -> None:
    """Run parser redline cases against a project's ``parse_fn(text) -> (pred, reason)``."""
    failures = []
    for text, expected in cases:
        got, reason = parse_fn(text)
        if got != expected:
            failures.append((text, expected, got, reason))
    assert not failures, f"Parser redline failures: {failures}"


def check_prefilled_parser_redlines(
    parse_fn: Callable[[str], tuple[str | None, str]],
    cases: Sequence[tuple[str, str | None]] = PREFILLED_THINK_PARSER_CASES,
) -> None:
    """Run prefilled open-``<think>`` cases against ``parse_fn(text) -> (pred, reason)``."""
    check_parser_redlines(parse_fn, cases=cases)


def _require_bool_passed(verdict: Any, label: str) -> bool:
    assert isinstance(verdict, dict), f"{label} verdict must be a dict, got {type(verdict).__name__}"
    assert "passed" in verdict, f"{label} verdict missing required 'passed' key: {verdict}"
    passed = verdict["passed"]
    np_mod = sys.modules.get("numpy")
    bool_types: tuple[type, ...] = (
        (bool, np_mod.bool_) if np_mod is not None and hasattr(np_mod, "bool_") else (bool,)
    )
    if not isinstance(passed, bool_types):
        cls = type(passed)
        if not (cls.__module__ == "numpy" and cls.__name__ in ("bool_", "bool")):
            raise AssertionError(
                f"{label} verdict['passed'] must be bool or numpy.bool_, "
                f"got {type(passed).__name__}: {passed!r}"
            )
    return bool(passed)


def dual_counterexample_gate_check(
    evaluate_fn: Callable[[Sequence[dict]], dict],
    make_extreme_positive_rows: Callable[[], Sequence[dict]],
    make_paired_null_rows: Callable[[random.Random], Sequence[dict]],
    *,
    n_null_trials: int = 50,
    max_false_positive_rate: float = 0.10,
    seed: int = 0,
) -> None:
    """0-compute stress check for any decomposed metric + pre-registered gate.

    1. Extreme positive case: pure target signal must pass ``evaluate_fn``.
    2. Paired null Monte Carlo: realistic noise with zero true effect must
       keep gate false-positive pass rate <= ``max_false_positive_rate``.
    """
    if n_null_trials < 1:
        raise ValueError(f"n_null_trials must be >= 1, got {n_null_trials}")
    if not (0.0 <= max_false_positive_rate <= 1.0):
        raise ValueError(
            f"max_false_positive_rate must be in [0.0, 1.0], got {max_false_positive_rate}"
        )

    pos_verdict = evaluate_fn(make_extreme_positive_rows())
    assert _require_bool_passed(pos_verdict, "extreme_positive") is True, (
        f"Gate missed extreme positive case: {pos_verdict}"
    )

    rng = random.Random(seed)
    null_passes = 0
    for trial_idx in range(n_null_trials):
        trial_rng = random.Random(rng.randrange(10**9))
        verdict = evaluate_fn(make_paired_null_rows(trial_rng))
        null_passes += int(_require_bool_passed(verdict, f"paired_null[{trial_idx}]"))
    fpr = null_passes / n_null_trials
    assert fpr <= max_false_positive_rate, (
        f"Gate false-positive rate too high under paired null: {null_passes}/{n_null_trials} ({fpr:.1%})"
    )


def _reject_nonfinite_json_constant(token: str) -> NoReturn:
    raise ValueError(f"Non-standard JSON constant {token!r} is not allowed")


def check_prompt_examples_valid_json(
    prompts: Sequence[str],
    *,
    fence_pattern: str | None = None,
    require_at_least_one: bool = True,
) -> int:
    """Verify every embedded JSON example across rendered prompts parses cleanly."""
    total_blocks = 0
    if fence_pattern is not None:
        pattern = re.compile(fence_pattern, re.DOTALL | re.IGNORECASE)
        for idx, prompt in enumerate(prompts):
            for block_idx, raw_block in enumerate(pattern.findall(prompt)):
                total_blocks += 1
                try:
                    json.loads(raw_block.strip(), parse_constant=_reject_nonfinite_json_constant)
                except Exception as exc:
                    raise AssertionError(
                        f"Invalid embedded JSON example at prompt[{idx}] block[{block_idx}]: {exc}"
                    ) from exc
    else:
        open_line_re = re.compile(r"^[ \t]*```[jJ][sS][oO][nN][ \t]*$")
        close_line_re = re.compile(r"^[ \t]*```[ \t]*$")
        inline_re = re.compile(r"^[ \t]*```[jJ][sS][oO][nN][ \t]+(.+)[ \t]*```[ \t]*$")
        other_open_re = re.compile(r"^[ \t]*```[a-zA-Z0-9_-]+[ \t]*$")
        for idx, prompt in enumerate(prompts):
            block_idx = 0
            in_block = False
            open_lineno = 0
            buf: list[str] = []
            for lineno, line in enumerate(prompt.splitlines(), start=1):
                if not in_block:
                    inline_match = inline_re.match(line)
                    if inline_match is not None:
                        raw_block = inline_match.group(1).strip()
                        total_blocks += 1
                        try:
                            json.loads(raw_block, parse_constant=_reject_nonfinite_json_constant)
                        except Exception as exc:
                            raise AssertionError(
                                f"Invalid embedded JSON example at prompt[{idx}] block[{block_idx}]: {exc}"
                            ) from exc
                        block_idx += 1
                    elif open_line_re.match(line):
                        in_block = True
                        open_lineno = lineno
                        buf = []
                else:
                    if close_line_re.match(line):
                        raw_block = "\n".join(buf).strip()
                        total_blocks += 1
                        try:
                            json.loads(raw_block, parse_constant=_reject_nonfinite_json_constant)
                        except Exception as exc:
                            raise AssertionError(
                                f"Invalid embedded JSON example at prompt[{idx}] block[{block_idx}]: {exc}"
                            ) from exc
                        block_idx += 1
                        in_block = False
                        buf = []
                    elif other_open_re.match(line):
                        raise AssertionError(
                            f"Unclosed ```json fence at prompt[{idx}] block[{block_idx}] (line {open_lineno})"
                        )
                    else:
                        buf.append(line)
            if in_block:
                raise AssertionError(
                    f"Unclosed ```json fence at prompt[{idx}] block[{block_idx}] (line {open_lineno})"
                )

    if require_at_least_one:
        assert total_blocks > 0, "Expected at least one embedded JSON example across prompts, found 0"
    return total_blocks


def _extract_forbidden_tokens(obj: Any) -> list[str]:
    if obj is None:
        return []
    if isinstance(obj, dict):
        out: list[str] = []
        for v in obj.values():
            out.extend(_extract_forbidden_tokens(v))
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        out = []
        for item in obj:
            out.extend(_extract_forbidden_tokens(item))
        return out
    s = str(obj)
    return [s] if s.strip() else []


def check_prompt_no_gold_leak(
    prompt_records: Sequence[dict[str, Any]],
    *,
    text_key: str = "prompt",
    forbidden_key: str = "forbidden_substrings",
    min_token_len: int = 1,
    allow_empty: bool = False,
    require_forbidden_key: bool = True,
) -> None:
    """Assert no protected gold answer or optimal-value string appears in rendered prompts.

    ``forbidden_key`` values may be ``None``, scalar ``int``/``float``/``str``,
    nested ``dict`` (values inspected recursively; keys ignored), or a sequence/set.
    Matches are whitespace-normalized and case-folded (plus comma-stripped numeric
    comparison, e.g. ``1000.0`` vs ``"1,000.0"``). Tokens shorter than
    ``min_token_len`` (default ``1``) are skipped; pass ``min_token_len=2`` when
    prompts list single-letter MCQ choices and ``forbidden_key`` contains single letters.
    """
    assert allow_empty or prompt_records, "prompt_records must not be empty unless allow_empty=True"
    leaks: list[tuple[int, str]] = []
    numeric_re = re.compile(r"[-+]?\d+(?:,\d+)*(?:\.\d+)?")
    for idx, rec in enumerate(prompt_records):
        if require_forbidden_key:
            assert forbidden_key in rec, f"prompt_records[{idx}] missing required {forbidden_key!r} key"
        rendered = str(rec[text_key])
        norm_rendered = re.sub(r"\s+", " ", rendered).strip().casefold()
        norm_rendered_nocomma = re.sub(r"(?<=\d),(?=\d)", "", norm_rendered)
        tokens = _extract_forbidden_tokens(rec.get(forbidden_key))
        for raw_tok in tokens:
            norm_tok = re.sub(r"\s+", " ", raw_tok).strip().casefold()
            if len(norm_tok) < min_token_len:
                continue
            leaked = norm_tok in norm_rendered
            if not leaked and numeric_re.fullmatch(norm_tok):
                tok_nocomma = norm_tok.replace(",", "")
                if len(tok_nocomma) >= min_token_len and tok_nocomma in norm_rendered_nocomma:
                    leaked = True
            if leaked:
                leaks.append((idx, raw_tok))
    assert not leaks, f"Rendered prompts leaked protected gold substrings: {leaks}"


def _values_equal(a: Any, b: Any, ignore_keys: set[str]) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        keys_a = {k for k in a if k not in ignore_keys}
        keys_b = {k for k in b if k not in ignore_keys}
        if keys_a != keys_b:
            return False
        return all(_values_equal(a[k], b[k], ignore_keys) for k in keys_a)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return False
        return all(_values_equal(x, y, ignore_keys) for x, y in zip(a, b))
    if isinstance(a, tuple) and isinstance(b, tuple):
        if len(a) != len(b):
            return False
        return all(_values_equal(x, y, ignore_keys) for x, y in zip(a, b))
    return a == b


def check_resume_idempotency(
    run_full_fn: Callable[[], Sequence[dict[str, Any]]],
    run_partial_then_resume_fn: Callable[[], Sequence[dict[str, Any]]],
    *,
    key_fn: Callable[[dict[str, Any]], Any],
    ignore_keys: Sequence[str] = (),
    allow_empty: bool = False,
) -> None:
    """Assert interrupted + ``--resume`` execution matches an uninterrupted full run."""
    if isinstance(ignore_keys, str):
        raise TypeError("ignore_keys must be a sequence of key strings, not a bare str")
    full_rows = list(run_full_fn())
    resumed_rows = list(run_partial_then_resume_fn())
    assert allow_empty or full_rows, "full_rows must not be empty unless allow_empty=True"
    ignore_set = set(ignore_keys)

    def _index(rows: list[dict[str, Any]], label: str) -> dict[Any, dict[str, Any]]:
        seen: dict[Any, dict[str, Any]] = {}
        for row in rows:
            key = key_fn(row)
            assert key not in seen, f"Duplicate record key in {label} run: {key!r}"
            seen[key] = row
        return seen

    full_map = _index(full_rows, "full")
    resumed_map = _index(resumed_rows, "resumed")
    assert set(full_map.keys()) == set(resumed_map.keys()), (
        f"Key-set mismatch between full ({len(full_map)}) and resumed ({len(resumed_map)}) runs"
    )
    diffs = [k for k in full_map if not _values_equal(full_map[k], resumed_map[k], ignore_set)]
    assert not diffs, f"Resumed run payload differs from full run on keys: {diffs[:10]}"


# ---------------------------------------------------------------------------
# 7. 理论命题四项反例证人校验 + 静态 AST 与运行时双保险调用检查
# ---------------------------------------------------------------------------

NEGATED_TAUTOLOGY_RE = re.compile(
    r"(?<![非不未否])(?<!不是)(?<!并非)(?<!绝非)(?<!绝不)(?<!不再)(?<!不会)(?<!不能)(?<!并不)(?<!并未)(?<!没有)恒真"
)
_TRIVIAL_NEG_PREFIX = (
    r"(?<!non[- ])(?<!\bnot\s)(?<!\bnot\sa\s)(?<!\bnot\san\s)(?<!\bnever\s)(?<!\bno\s)"
    r"(?<!\bnever\sa\s)(?<!\bnever\san\s)(?<!n't\s)(?<!n't\sa\s)"
    r"(?<!\bnot\shold\s)(?<!\bn't\shold\s)"
)
TRIVIAL_TAUTOLOGY_RE = re.compile(
    rf"{_TRIVIAL_NEG_PREFIX}(?:\btautolog(?:y|ical)\b|\balways\s+true\b|\bby\s+construction\b|\btrivially\b|\bby\s+definition\b)",
    re.IGNORECASE,
)


def _is_finite_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _run_pass_witness(fn: Callable[[], Any], label: str) -> Any:
    if not callable(fn):
        raise TypeError(f"{label} 必须传入可调用对象")
    res = fn()
    if res is False:
        raise AssertionError(f"{label} 返回了 False，未通过验证")
    if isinstance(res, dict) and (
        res.get("passed") is False or res.get("ok") is False
    ):
        raise AssertionError(f"{label} 验证未通过：{res}")
    return res


_NUISANCE_VALUE_KEYS = ("nuisance", "delta", "effect")
_PAIRED_COMPARE_KEYS = ("effect", "value", "score", "output")


def _validate_sensitivity_control(
    nuis_res: Any,
    sensitivity_control: Any,
    min_nuisance_delta: float,
) -> None:
    label = "非零干扰项灵敏度验证（nonzero_nuisance）"

    if sensitivity_control is None:
        if (
            isinstance(nuis_res, dict)
            and "sensitivity_control" in nuis_res
            and any(k in nuis_res for k in _NUISANCE_VALUE_KEYS)
        ):
            for key in _NUISANCE_VALUE_KEYS:
                if key in nuis_res:
                    val = nuis_res[key]
                    assert _is_finite_number(val) and abs(float(val)) > min_nuisance_delta, (
                        f"{label} 字段 {key!r} 的取值必须为非零有限实数（防止在干净数据上假零通过）：{val!r}"
                    )
            sc = nuis_res["sensitivity_control"]
            assert isinstance(sc, str) and sc.strip(), (
                f"{label} 返回字典中的 sensitivity_control 必须是非空说明字符串"
            )
            return
        raise AssertionError(
            f"{label} 必须提供显式的 sensitivity_control 对照检查"
            "（可调用对象、字典、非零数值或非空对照说明）"
        )

    if _is_finite_number(nuis_res):
        assert abs(float(nuis_res)) > min_nuisance_delta, (
            f"{label} 返回了零干扰幅度：{nuis_res!r}"
        )
    elif isinstance(nuis_res, dict):
        present_keys = [k for k in _NUISANCE_VALUE_KEYS if k in nuis_res]
        assert present_keys, (
            f"{label} 返回字典必须包含非零数值字段 'nuisance'、'delta' 或 'effect'：{nuis_res!r}"
        )
        for key in present_keys:
            val = nuis_res[key]
            assert _is_finite_number(val) and abs(float(val)) > min_nuisance_delta, (
                f"{label} 字段 {key!r} 的取值为零或非有限实数（防止在干净数据上假零通过）：{val!r}"
            )
    else:
        raise AssertionError(
            f"{label} 必须返回有限非零实数或包含非零 'nuisance'/'delta'/'effect' 字段的字典，"
            f"不能返回 {nuis_res!r}"
        )

    def _assert_numeric_diff_against_baseline(ctrl_num: float) -> None:
        if _is_finite_number(nuis_res):
            assert abs(float(nuis_res) - ctrl_num) > min_nuisance_delta, (
                f"{label} 与 sensitivity_control 对照差值为零：{nuis_res!r} vs {ctrl_num!r}"
            )
            return
        assert isinstance(nuis_res, dict)
        for key in _PAIRED_COMPARE_KEYS:
            if key in nuis_res:
                val = nuis_res[key]
                assert _is_finite_number(val) and abs(float(val) - ctrl_num) > min_nuisance_delta, (
                    f"{label} 在 {key!r} 上与 sensitivity_control 差值为零：{val!r} vs {ctrl_num!r}"
                )
                return
        if "delta" not in nuis_res and "nuisance" in nuis_res:
            val = nuis_res["nuisance"]
            assert _is_finite_number(val) and abs(float(val) - ctrl_num) > min_nuisance_delta, (
                f"{label} 在 'nuisance' 上与 sensitivity_control 差值为零：{val!r} vs {ctrl_num!r}"
            )

    if callable(sensitivity_control):
        ctrl_res = sensitivity_control()
        if isinstance(ctrl_res, dict):
            if ctrl_res.get("passed") is False or ctrl_res.get("ok") is False:
                raise AssertionError(f"{label} 的 sensitivity_control 对照未通过：{ctrl_res}")
            if "delta" in ctrl_res:
                d = ctrl_res["delta"]
                assert _is_finite_number(d) and abs(float(d)) > min_nuisance_delta, (
                    f"{label} 的 sensitivity_control 差值为零：{d!r}"
                )
                return
            if "perturbed" in ctrl_res and "baseline" in ctrl_res:
                p, b = ctrl_res["perturbed"], ctrl_res["baseline"]
                assert _is_finite_number(p) and _is_finite_number(b), (
                    f"{label} 的 sensitivity_control 数值必须为有限实数：{ctrl_res!r}"
                )
                assert abs(float(p) - float(b)) > min_nuisance_delta, (
                    f"{label} 的 sensitivity_control 扰动前后差值为零：{p!r} vs {b!r}"
                )
                return
            if "nuisance" in ctrl_res:
                n_val = ctrl_res["nuisance"]
                assert _is_finite_number(n_val) and abs(float(n_val)) > min_nuisance_delta, (
                    f"{label} 的 sensitivity_control 干扰幅度为零：{n_val!r}"
                )
                return
            if isinstance(nuis_res, dict):
                for key in ("effect", "value", "score", "output"):
                    if key in nuis_res and key in ctrl_res:
                        a, b = nuis_res[key], ctrl_res[key]
                        assert _is_finite_number(a) and _is_finite_number(b), (
                            f"{label} 中字段 {key!r} 的取值必须为有限实数"
                        )
                        assert abs(float(a) - float(b)) > min_nuisance_delta, (
                            f"{label} 的 sensitivity_control 在 {key!r} 上差值为零：{a!r} vs {b!r}"
                        )
                        return
            raise AssertionError(
                f"{label} 的 sensitivity_control 字典缺少 delta、nuisance 或 perturbed/baseline：{ctrl_res!r}"
            )
        if _is_finite_number(ctrl_res):
            _assert_numeric_diff_against_baseline(float(ctrl_res))
            return
        raise AssertionError(
            f"{label} 的 sensitivity_control 可调用对象返回了不支持的非数值结果：{ctrl_res!r}"
        )

    if isinstance(sensitivity_control, dict):
        if sensitivity_control.get("passed") is False or sensitivity_control.get("ok") is False:
            raise AssertionError(f"{label} 的 sensitivity_control 对照未通过：{sensitivity_control}")
        if "nuisance" in sensitivity_control:
            n_val = sensitivity_control["nuisance"]
            assert _is_finite_number(n_val) and abs(float(n_val)) > min_nuisance_delta, (
                f"{label} 的 sensitivity_control 干扰幅度为零：{n_val!r}"
            )
        if "delta" in sensitivity_control:
            d = sensitivity_control["delta"]
            assert _is_finite_number(d) and abs(float(d)) > min_nuisance_delta, (
                f"{label} 的 sensitivity_control 差值为零：{d!r}"
            )
            return
        if "perturbed" in sensitivity_control and "baseline" in sensitivity_control:
            p, b = sensitivity_control["perturbed"], sensitivity_control["baseline"]
            assert _is_finite_number(p) and _is_finite_number(b), (
                f"{label} 的 sensitivity_control 数值必须为有限实数：{sensitivity_control!r}"
            )
            assert abs(float(p) - float(b)) > min_nuisance_delta, (
                f"{label} 的 sensitivity_control 扰动前后差值为零：{p!r} vs {b!r}"
            )
            return
        if "nuisance" in sensitivity_control:
            return
        raise AssertionError(
            f"{label} 的 sensitivity_control 字典必须包含 delta、nuisance 或 perturbed/baseline"
        )

    if _is_finite_number(sensitivity_control):
        _assert_numeric_diff_against_baseline(float(sensitivity_control))
        return

    if isinstance(sensitivity_control, str):
        assert sensitivity_control.strip(), f"{label} 的 sensitivity_control 说明字符串不能为空"
        return

    raise TypeError(
        f"不支持的 sensitivity_control 类型：{type(sensitivity_control).__name__}"
    )


def check_theory_four_witnesses(
    minimal_positive: Callable[[], Any],
    nonzero_nuisance: Callable[[], Any],
    boundary_or_limit: Callable[[], Any],
    premise_removal: Callable[[], Any],
    *,
    sensitivity_control: Callable[[], Any] | dict[str, Any] | float | str | None = None,
    mechanism: str | None = None,
    min_nuisance_delta: float = 1e-9,
    min_mechanism_len: int = 10,
) -> dict[str, Any]:
    """执行理论命题的四项可证伪反例检验，防止只在平庸或干净情况下假通过。

    1. ``minimal_positive``（最小正例验证）：在最小非平凡例子上必须通过。
    2. ``nonzero_nuisance``（非零干扰项灵敏度验证）：必须施加非零干扰/噪声，
       并通过显式 ``sensitivity_control`` 确认干扰确实引起了非零变化（防止在干净数据上假零通过）。
    3. ``boundary_or_limit``（边界与极限情况）：在边界或极限尺度下行为正确。
    4. ``premise_removal``（撤掉关键前提必败验证）：故意去掉核心假设后，
       该验证**必须**报错或返回失败，且附带的失效机制说明 ``mechanism`` 不能是
       同义反复的空话（拦截未加否定前缀的“恒真”及“tautology / always true”等敷衍表述）。
    """
    pos_res = _run_pass_witness(minimal_positive, "最小正例验证（minimal_positive）")
    nuis_res = _run_pass_witness(
        nonzero_nuisance, "非零干扰项灵敏度验证（nonzero_nuisance）"
    )
    _validate_sensitivity_control(nuis_res, sensitivity_control, min_nuisance_delta)
    bound_res = _run_pass_witness(boundary_or_limit, "边界与极限情况（boundary_or_limit）")

    if not callable(premise_removal):
        raise TypeError("撤掉关键前提必败验证（premise_removal）必须传入可调用对象")
    premise_failed = False
    prem_res: Any = None
    try:
        prem_res = premise_removal()
    except (AssertionError, ValueError, RuntimeError):
        premise_failed = True
    else:
        if prem_res is False:
            premise_failed = True
        elif isinstance(prem_res, dict) and (
            prem_res.get("passed") is False
            or prem_res.get("failed") is True
            or prem_res.get("ok") is False
        ):
            premise_failed = True
    assert premise_failed, (
        "撤掉关键前提必败验证（premise_removal）在去掉前提后并未失败或报错，怀疑命题不依赖该前提"
    )

    mech = mechanism
    if mech is None and isinstance(prem_res, dict):
        mech = prem_res.get("mechanism")
    assert isinstance(mech, str) and len(mech.strip()) >= min_mechanism_len, (
        f"撤掉关键前提必败验证必须提供至少 {min_mechanism_len} 个字符的失效机制说明（mechanism），当前为：{mech!r}"
    )
    norm_mech = re.sub(r"\s+", " ", mech.strip())
    assert NEGATED_TAUTOLOGY_RE.search(norm_mech) is None, (
        f"撤掉关键前提必败验证的机制说明不能是同义反复空话（命中未否定“恒真”）：{mech!r}"
    )
    assert TRIVIAL_TAUTOLOGY_RE.search(norm_mech) is None, (
        f"撤掉关键前提必败验证的机制说明不能使用同义反复或敷衍套话：{mech!r}"
    )

    return {
        "passed": True,
        "minimal_positive": pos_res,
        "nonzero_nuisance": nuis_res,
        "boundary_or_limit": bound_res,
        "mechanism": mech.strip(),
    }


def _literal_truth(node: ast.AST) -> bool | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        inner = _literal_truth(node.operand)
        return (not inner) if inner is not None else None
    if isinstance(node, ast.BoolOp):
        vals = [_literal_truth(v) for v in node.values]
        if isinstance(node.op, ast.And):
            if any(v is False for v in vals):
                return False
            if all(v is True for v in vals):
                return True
            return None
        if isinstance(node.op, ast.Or):
            if any(v is True for v in vals):
                return True
            if all(v is False for v in vals):
                return False
            return None
    try:
        return bool(ast.literal_eval(node))
    except Exception:
        return None


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else None
    return None


def _collect_reachable_calls_and_imports(
    tree: ast.Module,
) -> tuple[dict[str, set[str]], list[tuple[str, dict[str, str]]]]:
    """Collect reachable import bindings and dotted call/reference expressions.

    Skips static dead branches (``if False:``, ``if 0:``, ``while False:``,
    ``... if False else ...``) and statements after unconditional ``return``/``raise``.
    """
    module_imports: dict[str, set[str]] = {}
    calls: list[tuple[str, dict[str, str]]] = []

    def record_import(stmt: ast.Import | ast.ImportFrom, env: dict[str, str]) -> None:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                local = alias.asname or alias.name.split(".")[0]
                resolved = alias.name if alias.asname else alias.name.split(".")[0]
                env[local] = resolved
                module_imports.setdefault(local, set()).add(alias.name)
        else:
            mod = stmt.module or ""
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                resolved = f"{mod}.{alias.name}" if mod else alias.name
                env[local] = resolved
                module_imports.setdefault(local, set()).add(resolved)

    def clear_shadowed(target: ast.AST, env: dict[str, str]) -> None:
        if isinstance(target, ast.Name):
            env.pop(target.id, None)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                clear_shadowed(elt, env)

    def visit_expr(node: ast.AST | None, env: dict[str, str]) -> None:
        if node is None:
            return
        if isinstance(node, ast.IfExp):
            visit_expr(node.test, env)
            truth = _literal_truth(node.test)
            if truth is True:
                visit_expr(node.body, env)
            elif truth is False:
                visit_expr(node.orelse, env)
            else:
                visit_expr(node.body, env)
                visit_expr(node.orelse, env)
            return
        if isinstance(node, ast.Call):
            dotted = _dotted_name(node.func)
            if dotted:
                calls.append((dotted, dict(env)))
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, ast.stmt):
                visit_expr(child, env)

    def visit_block(stmts: list[ast.stmt], env: dict[str, str]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                record_import(stmt, env)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                env.pop(stmt.name, None)
                fn_env = dict(env)
                for dec in stmt.decorator_list:
                    visit_expr(dec, env)
                for arg in (
                    *stmt.args.posonlyargs,
                    *stmt.args.args,
                    *stmt.args.kwonlyargs,
                ):
                    fn_env.pop(arg.arg, None)
                if stmt.args.vararg:
                    fn_env.pop(stmt.args.vararg.arg, None)
                if stmt.args.kwarg:
                    fn_env.pop(stmt.args.kwarg.arg, None)
                visit_block(stmt.body, fn_env)
            elif isinstance(stmt, ast.ClassDef):
                env.pop(stmt.name, None)
                cls_env = dict(env)
                visit_block(stmt.body, cls_env)
            elif isinstance(stmt, ast.If):
                visit_expr(stmt.test, env)
                truth = _literal_truth(stmt.test)
                if truth is False:
                    visit_block(stmt.orelse, env)
                elif truth is True:
                    visit_block(stmt.body, env)
                else:
                    then_env = dict(env)
                    else_env = dict(env)
                    visit_block(stmt.body, then_env)
                    visit_block(stmt.orelse, else_env)
                    merged = {k: v for k, v in then_env.items() if else_env.get(k) == v}
                    env.clear()
                    env.update(merged)
            elif isinstance(stmt, ast.While):
                visit_expr(stmt.test, env)
                truth = _literal_truth(stmt.test)
                if truth is False:
                    visit_block(stmt.orelse, env)
                else:
                    visit_block(stmt.body, env)
                    visit_block(stmt.orelse, env)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                visit_expr(stmt.iter, env)
                clear_shadowed(stmt.target, env)
                visit_block(stmt.body, env)
                visit_block(stmt.orelse, env)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    visit_expr(item.context_expr, env)
                    if item.optional_vars is not None:
                        clear_shadowed(item.optional_vars, env)
                visit_block(stmt.body, env)
            elif isinstance(stmt, ast.Try) or (
                hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)
            ):
                visit_block(stmt.body, env)
                for handler in stmt.handlers:
                    h_env = dict(env)
                    if handler.name:
                        h_env.pop(handler.name, None)
                    visit_block(handler.body, h_env)
                visit_block(stmt.orelse, env)
                visit_block(stmt.finalbody, env)
            elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
                visit_expr(stmt.subject, env)
                for case in stmt.cases:
                    visit_expr(case.guard, env)
                    visit_block(case.body, env)
            elif isinstance(stmt, ast.Assign):
                visit_expr(stmt.value, env)
                for tgt in stmt.targets:
                    clear_shadowed(tgt, env)
            elif isinstance(stmt, ast.AnnAssign):
                visit_expr(stmt.value, env)
                clear_shadowed(stmt.target, env)
            elif isinstance(stmt, ast.AugAssign):
                visit_expr(stmt.value, env)
            elif isinstance(stmt, (ast.Return, ast.Raise)):
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, ast.expr):
                        visit_expr(child, env)
                break
            else:
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, ast.expr):
                        visit_expr(child, env)

    visit_block(tree.body, {})
    return module_imports, calls


def _call_matches_target(dotted: str, env: dict[str, str], target: str) -> bool:
    parts = dotted.split(".")
    root = parts[0]
    if root not in env:
        return False
    resolved_root = env[root]
    resolved_full = ".".join([resolved_root, *parts[1:]])
    if "." in target:
        return resolved_full == target
    # Unqualified symbol name: matches direct import/alias (`from m import sym as a; a()`)
    # or module/object attribute call (`import m as mod; mod.sym()`).
    if len(parts) == 1:
        return resolved_root.rsplit(".", 1)[-1] == target
    return parts[-1] == target


def check_tests_reference_symbols(
    test_paths: Sequence[str | Path] | str | Path,
    target_symbols: Sequence[str] | set[str],
) -> dict[str, list[str]]:
    """通过静态语法树（AST）检查测试文件是否真实导入并调用了目标实现符号。

    支持 ``import mod``、``import mod as alias``、``from mod import sym``、
    ``from mod import sym as alias`` 及 ``mod.sym(...)`` 属性调用，并自动忽略
    ``if False:`` 等静态死分支（以及函数内局部同名覆盖桩）。

    局限说明：静态语法树无法追踪通过 ``importlib.import_module`` 或
    ``spec_from_file_location`` 动态加载的模块；若测试使用 ``importlib``
    动态导入，请搭配 ``ImplementationCallGuard`` 在运行时证明真实调用。
    """
    if isinstance(target_symbols, str):
        raise TypeError("target_symbols 必须是符号名序列或集合，不能是单个字符串")
    symbols = [s for s in target_symbols]
    assert symbols, "target_symbols 不能为空"
    paths = [Path(test_paths)] if isinstance(test_paths, (str, Path)) else [Path(p) for p in test_paths]
    assert paths, "test_paths 不能为空"

    found: dict[str, list[str]] = {sym: [] for sym in symbols}
    for path in paths:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        _imports, calls = _collect_reachable_calls_and_imports(tree)
        for sym in symbols:
            if any(_call_matches_target(dotted, env, sym) for dotted, env in calls):
                found[sym].append(str(path))

    missing = [sym for sym, callers in found.items() if not callers]
    assert not missing, (
        f"测试文件未真实导入并在可达路径上调用以下目标符号：{missing}"
    )
    return found


class ImplementationCallGuard:
    """运行时调用计数器包装器，防止“只测空壳桩函数、没调真实现”的伪测试。

    设计思路与 ``GoldAccessTrap`` 一致：将真实实现函数或 ``importlib`` 动态加载的
    模块/对象包一层，并在测试末尾调用 ``assert_called(min_calls=1)``，即可在运行时
    零误报地证明真实代码确实被执行过。
    """

    def __init__(
        self,
        target: Any,
        *,
        name: str | None = None,
        attrs: Sequence[str] | None = None,
        _root: ImplementationCallGuard | None = None,
        _attr_name: str | None = None,
    ) -> None:
        if isinstance(attrs, str):
            raise TypeError("attrs must be a sequence of attribute names, not a bare str")
        self._target = target
        self._root = _root if _root is not None else self
        self._attr_name = _attr_name
        self._allowed_attrs = set(attrs) if attrs is not None else None
        self.name = name or getattr(target, "__name__", None) or type(target).__name__
        if _root is None:
            self._call_count = 0
            self._method_calls: dict[str, int] = {}
        if hasattr(target, "__name__"):
            self.__name__ = target.__name__
        if hasattr(target, "__doc__"):
            self.__doc__ = target.__doc__
        self.__wrapped__ = target

    @property
    def call_count(self) -> int:
        return self._root._call_count

    @property
    def method_calls(self) -> dict[str, int]:
        return self._root._method_calls

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if not callable(self._target):
            raise TypeError(f"{self.name!r} is not callable")
        root = self._root
        root._call_count += 1
        if self._attr_name is not None:
            root._method_calls[self._attr_name] = root._method_calls.get(self._attr_name, 0) + 1
        return self._target(*args, **kwargs)

    def __getattr__(self, item: str) -> Any:
        attr = getattr(self._target, item)
        if callable(attr) and (self._allowed_attrs is None or item in self._allowed_attrs):
            return ImplementationCallGuard(
                attr,
                name=f"{self.name}.{item}",
                _root=self._root,
                _attr_name=item,
            )
        return attr

    def assert_called(self, min_calls: int = 1) -> None:
        if min_calls < 1:
            raise ValueError(f"min_calls must be >= 1, got {min_calls}")
        assert self.call_count >= min_calls, (
            f"ImplementationCallGuard({self.name!r}) expected at least "
            f"{min_calls} call(s), observed {self.call_count}"
        )

    @classmethod
    @contextmanager
    def patch(
        cls,
        owner: Any,
        attr_name: str,
        *,
        min_calls: int | None = None,
    ):
        """Temporarily wrap ``owner.<attr_name>`` with an ``ImplementationCallGuard``."""
        original = getattr(owner, attr_name)
        owner_name = getattr(owner, "__name__", type(owner).__name__)
        guard = cls(original, name=f"{owner_name}.{attr_name}")
        setattr(owner, attr_name, guard)
        try:
            yield guard
        finally:
            setattr(owner, attr_name, original)
        if min_calls is not None:
            guard.assert_called(min_calls=min_calls)
