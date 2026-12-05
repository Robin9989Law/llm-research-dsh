# Builder Shift-Left Preflight Checklist (0-Compute Gate)

Execute this general 8-point preflight **before** handing any ML/LLM experiment
branch to an independent reviewer. Catching deterministic defects early avoids
multi-round `STOP & FIX` rework while keeping independent review as the final launch gate.

## 1. Rendered-Prompt Zero-Leak & Schema Example Validity
- Scan **100%** of rendered prompts across every condition/split to verify **zero**
  verbatim gold answers, oracle values, or secret reference strings appear in
  model inputs (dictionary-key traps alone do not catch prompt-formatting leaks).
- Parse **100%** of embedded structured-output examples (JSON/YAML/code blocks)
  with strict parsers (`json.loads` and schema/simplex validators) so malformed
  examples never induce artificial formatting failures.
- Keep deterministic format placeholders schematic (e.g., `"<integer>"` or
  `"<float>"` as valid JSON strings inside ```` ```json ```` fences) rather than
  concrete numbers that anchor model guesses or bare unquoted tokens that fail `json.loads`.

## 2. Generator Non-Degeneracy, Dual-Oracle Parity & Chance-Null FP Cap
- For parameterized or synthetic suites, cross-verify ground-truth labels or
  optimal values using an **independent second exact solver** (e.g., numerical LP
  primal/dual vs. exact rational arithmetic or brute-force search) with strict
  duality/agreement tolerances.
- Assert split key/parameter disjointness across calibration, validation, and
  held-out test splits, and exclude trivial or myopic endpoint degeneracies.
- Stress-test the evaluator under **uniform-random** and **trivial heuristic**
  baselines in 0-compute CPU simulation so chance-null false-positive pass rates
  stay strictly bounded below pre-registered decision margins.

## 3. Thinking-Model Parser Nesting & Truncation Rejection
- Strip reasoning blocks (`<think>...</think>`) using explicit **nesting-depth
  tracking** (`depth >= 1` when starting inside a prefilled reasoning block).
- Reject unclosed outer or nested reasoning truncations (`valid = False`,
  `truncated = True`) even if partial answer syntax appears inside unfinished prose.
- Verify tolerance boundaries (strict `<` vs `<=`) and formatting variants
  (full-width punctuation, Markdown emphasis) with explicit boundary unit tests.

## 4. Constrained-GPU VRAM/KV-Cache Budget & OOM Defense
- Pre-compute per-model worst-case memory before GPU allocation:
  `model_weights + kv_cache(batch_size, max_seq_len) + workspace <= 0.88 * VRAM`.
- Set conservative per-model `batch_size`, pin execution explicitly to target
  device(s) rather than silent CPU offload, implement automatic OOM batch-size
  halving retries, and ensure callers drop references cleanly before cache cleanup.

## 5. Incremental Atomic Flush, Idempotent `--resume` & Smoke-First Slicing
- Execute sequentially across conditions/arms with **atomic per-batch `.jsonl`
  flushing** so disconnects lose at most one batch.
- Support `--split`, `--models`, and `--modes` CLI slicing to run a fast
  small-sample hardware/sanity smoke probe (~15–20 min) before full grids.
- Prove in a CPU test that interrupting mid-run and restarting with `--resume`
  yields **zero duplicate keys** and byte/metric-identical output to a full run.

## 6. Incomplete-Arm Gate & Zero-Compute Reproduction Deliverable
- When required models, conditions, or arms are missing, gate aggregators must
  return `INCOMPLETE_MISSING_ARMS` instead of silently substituting partial data
  into `GO`/`STOP` flags.
- Attach to the review handoff: exact commit SHA, full 0-compute `pytest` output,
  and deterministic `--dry-run` reproduction command.

## 7. 冒烟运行的正/负对照分区与确定性单测无望早停门槛
- **正/负对照冒烟分区**：条件适用时，将小样本冒烟探针拆分为互不重叠的两个子集——**正对照子集**（预期存在真实效应，满足 `effect >= min`）与**安慰剂/负对照子集**（预期无效应，满足 `|effect| <= max`，且 `max < min`），并在扩大到全量评测网格前直接从原始输出重新计分核验。
- **确定性单测无望早停门槛**：仅适用于**二元确定性单测或可执行通过率门槛**（`0 <= s <= n <= N`、`N >= 1`、`0 < q <= 1`，其中 `s` 为已完成 `n` 条样本中的通过数，`N` 为总样本数，`q` 为最低目标通过率）。仅当即便剩余 `N - n` 条样本全部通过也无法达到 `q` 时，即满足：
  `(s + (N - n)) / N < q`
  才允许提前止损早停。**严禁将此公式或任何中途结果用于统计假设检验（偷看 p 值早停 / p-value peeking）**；未预先注册 alpha-spending 边界时，绝不可根据中途 p 值提前终止确证性实验。

## 8. 只追加不篡改的保留集访问账本
- 每次读取数据集切分时，必须在**只追加不篡改的保留集访问账本**（默认路径 `.research/holdout_access.jsonl`，每条记录字段 `{dataset_sha256, split, run_kind, timestamp, note}`，其中 `run_kind` 取值 `explore | smoke | tune | confirm | final_eval`）中登记：
  `python3 scripts/audit_dataset.py --record-holdout --dataset-file <PATH> --split <SPLIT> --run-kind <KIND>`
- 在运行任何确证性最终评测（`confirm` / `final_eval`）前，先用 `--check-holdout` 核验干净来源：
  `python3 scripts/audit_dataset.py --check-holdout --dataset-file <PATH> --run-kind confirm`
- 同一份数据指纹（`dataset_sha256`）只要此前曾以探索/冒烟/调参模式（`explore` / `smoke` / `tune`）访问过，再用于 `confirm` 或 `final_eval` 时，脚本会直接拦截并报 `HOLDOUT_CONTAMINATION`（退出码 `1`，且**拒绝追加写入**）。
