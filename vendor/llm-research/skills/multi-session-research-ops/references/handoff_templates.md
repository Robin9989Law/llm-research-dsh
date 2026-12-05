# Multi-Session Handoff Templates

Concise, ready-to-send bootstrap commands and message templates for
`multi-session-research-ops`. Replace bracketed placeholders (`<project_name>`,
`<reviewer_session_id>`, `<gpu_session_id>`, `<commit_sha>`, `<smoke_seed>`,
`<eval_seed>`) before sending. Never embed raw secrets, tokens, or unverified claims.

---

## (0) New Project 3-Session Bootstrap (`@skill:conversations`)

Run from the **current main window** (`$ANTIGRAVITY_CONVERSATION_ID`, running on
**Hydrogen High** / `gemini-4-hydrogen-high`). If the window belongs to a
project (`$ANTIGRAVITY_PROJECT_ID` is non-empty), include
`"projectId": "$ANTIGRAVITY_PROJECT_ID"` in `ListConversations` /
`CreateConversation`; otherwise omit `"projectId"` (never pass `""`). If the
sandbox blocks `http://$ANTIGRAVITY_LS_ADDRESS`, rerun only the `curl` call
outside the sandbox.

**[MANDATORY ARCHIVE ON NEW SESSION]**: Whenever spinning up or switching to a
new session via `CreateConversation` (single-window replacement or full
rotation across Coordinator / Blind Reviewer / GPU Runner), once the new session
confirms takeover and the retired old window is idle/closed out, you MUST
immediately call `UpdateConversation` with `"archived": true` on every retired
old session (per `@skill:conversations`). Leaving retired sessions unarchived
in the active list or calling `DeleteConversation` is strictly forbidden.

### Step 1–2: Check Existing Peers & Optional Main-Window Tagging

```bash
set -euo pipefail

# 1. Check existing conversations in this project to avoid duplicating peers
PAYLOAD=$(python3 -c '
import json, os
payload = {"pageSize": 20, "includeArchived": False}
pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
if pid:
    payload["projectId"] = pid
print(json.dumps(payload, ensure_ascii=False))
')
curl -sS -X POST \
  "http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/ListConversations" \
  -H "Content-Type: application/json" \
  -H "Connect-Protocol-Version: 1" \
  -H "x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN" \
  -d "$PAYLOAD"

# 2. Optional: label current main window as Coordinator Hub
PAYLOAD=$(PROJECT_NAME='<project_name>' python3 -c '
import json, os
payload = {
    "conversationId": os.environ["ANTIGRAVITY_CONVERSATION_ID"],
    "annotations": {
        "title": os.environ["PROJECT_NAME"] + " | Coordinator Hub",
        "tags": ["research-coordinator"],
    },
}
print(json.dumps(payload, ensure_ascii=False))
')
curl -sS -X POST \
  "http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/UpdateConversation" \
  -H "Content-Type: application/json" \
  -H "Connect-Protocol-Version: 1" \
  -H "x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN" \
  -d "$PAYLOAD"
```

### Step 3a: Spawn `评审会话 (Blind Reviewer)`

```bash
set -euo pipefail

PAYLOAD=$(PROJECT_NAME='<project_name>' python3 -c '
import json, os
name = os.environ["PROJECT_NAME"]
coord_id = os.environ["ANTIGRAVITY_CONVERSATION_ID"]
payload = {
    "title": name + " | 评审会话 (Blind Reviewer)",
    "model": "gemini-4-neon-high",
    "tags": ["research-reviewer"],
    "prompt": [{
        "text": (
            f"You are the Independent Blind Reviewer (评审会话) for {name}. "
            f"Coordinator conversation ID: {coord_id}. "
            "Use Simplified Chinese in plain, accessible language (通俗直白的简体中文大白话, "
            "reserving academic prose for final .tex writing). "
            "Enforce @skill:experiment-redline-audit and LLM-research rules: "
            "keep your main reviewer window strictly lightweight (message routing, gate rulings, "
            "and reviews/*.md ledger ownership only). MANDATORILY delegate all file reading, "
            "repo searches, git diff checks, and pytest/auditor execution to read-only "
            "invoke_subagent(s) — NEVER perform inline multi-file sweeps or test runs in your "
            "main window. For EVERY deliverable, spawn a fresh zero-prior read-only invoke_subagent "
            "(never reuse prior subagent history and never inspect code/run tests inline in the "
            "main reviewer window — otherwise NOT blind review) on plans, pushed commit SHAs, "
            "file:line diffs, and small-N smokes; be the sole writer of reviews/*.md ledgers; "
            "issue written GO_PLAN / GO_SMOKE / GO_FULL / GO_CLOSEOUT / CONDITIONAL / STOP & FIX "
            "gates using template (e) (4-question substantive sign-off + Scope Lock) and "
            f"2-round deadlock template (f) (《分歧对照单》) via send_message to {coord_id}. "
            "In waiting mode while Coordinator executes GPU gates, archive non-blocking doc "
            "closeout reports locally and withhold sending until blocking gates clear. "
            "Never edit implementation code directly. Acknowledge readiness to Coordinator now."
        )
    }],
}
pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
if pid:
    payload["projectId"] = pid
print(json.dumps(payload, ensure_ascii=False))
')
curl -sS -X POST \
  "http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/CreateConversation" \
  -H "Content-Type: application/json" \
  -H "Connect-Protocol-Version: 1" \
  -H "x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN" \
  -d "$PAYLOAD"
# Save returned .conversation.id as <reviewer_session_id>
```

### Step 3b: Spawn `实验会话 (GPU Experiment Runner)`

```bash
set -euo pipefail

PAYLOAD=$(PROJECT_NAME='<project_name>' python3 -c '
import json, os
name = os.environ["PROJECT_NAME"]
coord_id = os.environ["ANTIGRAVITY_CONVERSATION_ID"]
payload = {
    "title": name + " | 实验会话 (GPU Experiment Runner)",
    "model": "gemini-4-hydrogen-high",
    "tags": ["research-gpu-runner"],
    "prompt": [{
        "text": (
            f"You are the Remote GPU Experiment Runner (实验会话) for {name}. "
            f"Coordinator conversation ID: {coord_id}. "
            "Report in Simplified Chinese using plain, accessible language (通俗直白的简体中文大白话) "
            "until final .tex writing. Keep your main context focused on GPU keep-alive crons, "
            "message routing, and verified summaries, delegating concrete remote sync, "
            "0-GPU Pre-Sync, Safe Review-Window GPU Prep (评审等待期防显卡空转), "
            "smoke/full runs, and result pulls/checks via invoke_subagent. Follow "
            "@skill:colab-gpu-experiment-ops for GPU provisioning/keep-alive, pinned "
            "commit SHA sync (git pull --ff-only or git archive parity sync), smoke-first "
            "+ atomic .jsonl (--resume) execution, and strict HOLD obedience. While pending "
            "branches await review on HOLD, only run isolated Safe Review-Window GPU Prep "
            "(cache warmup, dummy VRAM/KV-cache probes, or already-GO-locked frozen work in "
            "a separate frozen-SHA directory; never Holdout or pending evals) and preempt on "
            "GO_SMOKE / GO_FULL. Never launch pending-branch N>32 Smoke/Full without Coordinator "
            "written Go after Blind Reviewer sign-off, and never resume over STOP & FIX "
            "tainted artifacts. Immediately pull every completed unit (summary*.json, "
            "per_item*.jsonl, raw_generations*.jsonl, ckpt_lora_*, *.pt) inside that */25 "
            "keepalive cycle and trigger PRE_EVICTION_DRAIN at vm_uptime_h >= 21.5h (22.0h "
            "hard deadline). Acknowledge readiness (currently HOLD) to Coordinator via "
            f"send_message to {coord_id}."
        )
    }],
}
pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
if pid:
    payload["projectId"] = pid
print(json.dumps(payload, ensure_ascii=False))
')
curl -sS -X POST \
  "http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/CreateConversation" \
  -H "Content-Type: application/json" \
  -H "Connect-Protocol-Version: 1" \
  -H "x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN" \
  -d "$PAYLOAD"
# Save returned .conversation.id as <gpu_session_id>
```

---

## (a) Coding Subagent Dispatch Brief (`invoke_subagent`)

```text
Role: <concise_role_e.g._Redline_Patch_Implementer>
Workspace: <repo_path>

Scope & Boundaries:
- Target files: <file_paths_or_modules>
- Do NOT modify: <frozen_files_or_unrelated_tests>
- Root cause / spec: <1-3_lines_linking_to_doc_or_review_item>

Adversarial RED->GREEN Acceptance Criteria:
1. Add/update deterministic counterexample test `<test_file>::<test_name>` that
   FAILS before the fix (proving the exact bug/leak/truncation mode is caught)
   and PASSES after the fix.
2. <Additional functional or manifest-invariance criterion>

Required 0-GPU Verification Commands (run AFTER final edit):
- `<venv>/bin/pytest -v`
- `<venv>/bin/python <script> --dry-run-scan-only --seed <smoke_seed>`
- `<venv>/bin/python <script> --cpu-mock-smoke`

Return:
- Exact changed `file:line` summary, full pass/fail counts from post-edit runs,
  and whether working tree is clean/committed (`<commit_sha>`).
```

---

## (b) Reviewer `commit SHA` Submission (`send_message` -> `<reviewer_session_id>`)

```text
[GATE AUDIT REQUEST] Stage <0_PLAN|1_CODE|3_SMOKE|4_CLOSEOUT> — Commit/Doc `<commit_sha_or_doc>` on `<branch>`

Target Protocol / Review Item: `<docs/...>` / `<reviews/...>`
Pinned Commit SHA: `<commit_sha>` (pushed to `origin/<branch>`; or `N/A` for Stage-0 `GO_PLAN`)

Changed `file:line` Map:
- `<path/to/code.py>:<Lstart>-<Lend>` — <what changed and why>
- `<path/to/test_redlines.py>:<Lstart>-<Lend>` — <RED->GREEN adversarial test>
- `<reviews/YYYY-MM-DD_*_response.md>:<Lstart>-<Lend>` — <remediation ledger>

Post-Edit 0-GPU Verified Checks:
- `pytest`: `<passed>/<total> passed` (exact command: `<cmd>`)
- `--dry-run-scan-only --seed <smoke_seed>`: `PASS` (`0` leaks / `0` syntax errors)
- `eval_manifest.set_sha256`: `<sha256_or_prefix>`
- `content_manifest.set_sha256`: `<sha256_or_prefix>`

Requested Decision:
- For EVERY deliverable, spawn a fresh zero-prior read-only `invoke_subagent` (never reuse
  prior subagent history and never inspect code/run tests inline in the main reviewer window
  — otherwise NOT blind review) to audit `<commit_sha_or_doc>` directly against code & outputs
  in plain, accessible Simplified Chinese (通俗直白的简体中文大白话) and reply using template `(e)` (4-question
  substantive sign-off `Q1`–`Q4` + Scope Lock) with written verdict
  (`GO_PLAN` / `GO_SMOKE` / `GO_FULL` / `GO_CLOSEOUT` / `CONDITIONAL`) or `STOP & FIX`
  (or template `(f)` `《分歧对照单》` if a 2-round deadlock triggers).
```

---

## (c) GPU Executor Four-State Dispatch (`send_message` -> `<gpu_session_id>`)

### State 1: `HOLD` (Freeze GPU Spend)

```text
[STATE: HOLD] Do NOT launch or resume any GPU training/eval jobs.
Reason: <awaiting_reviewer_signoff_or_STOP_AND_FIX>
Actions allowed while on HOLD:
- Keep healthy runtime/keepalive alive (no paid benchmark compute).
- If tainted outputs exist from `<old_commit_sha>`, quarantine them to
  `<outputs_dir>/archive_<reason>/` — never overwrite or `--resume` over them.
```

### State 2: `0-GPU Pre-Sync & Safe Review-Window GPU Prep` (While Pending Branch Is on `HOLD`)

```text
[STATE: 0-GPU PRE-SYNC & SAFE REVIEW-WINDOW GPU PREP | PENDING BRANCH ON HOLD]
Pinned Target: `<commit_sha>` (reviewer audit in progress; do NOT run pending-branch Smoke/Full evals yet)
Delegate via `invoke_subagent`:
1. Archive any prior tainted outputs to `<outputs_dir>/archive_<reason>/`.
2. Sync remote code cleanly to `<commit_sha>`:
   - If remote workspace has `.git`: `git fetch origin && git checkout <branch> && git pull --ff-only` -> confirm `HEAD == <commit_sha>`.
   - If remote Colab workspace has no `.git` (e.g. `/content/<repo>`): upload/extract `git archive <commit_sha>` and verify 100% file parity (0 mismatches) against local `<commit_sha>`.
3. Run `<python_or_venv> -m pytest -q` and `--dry-run-scan-only --seed <smoke_seed>` -> verify `eval_manifest.set_sha256` & `content_manifest.set_sha256` match `<sha256>`.
4. Optional `Safe GPU-Prep` (评审等待期防显卡空转 — run ONLY if a GPU is already provisioned, keeping output dirs clean and isolated from `<commit_sha>`):
   - Allowed safe GPU tasks:
     (a) Model & tokenizer cache warmup (download weights/tokenizers into local cache);
     (b) Real VRAM / KV-cache / chat-template / throughput hardware probe on synthetic or public dummy inputs (verify peak `<= 0.88 * VRAM` and OOM batch-halving fallback);
     (c) Already-`GO`-locked, frozen decoupled upstream baseline or mapper fit (`<frozen_baseline_cmd_or_none>`, sharing zero code/input/output-dir dependency with the pending branch): MUST execute in a **separate isolated directory checked out at the `GO`-locked frozen commit SHA** (NEVER inside the same directory just synced in Step 2 to the pending unapproved `<commit_sha>`), OR only after an explicit `git diff <frozen_sha> <commit_sha>` verification proving zero shared loader/util/config changes between the frozen SHA and pending `<commit_sha>`.
     (d) Fingerprint-isolated reusable precomputation (NEVER touch Holdout or unapproved model logic): save unparsed `raw_generations.jsonl` (raw text/logprobs/tokens per `item_id` so CPU parser/scorer fixes skip GPU reruns), input-only shared caches (embeddings/FAISS indices, fixed system-prompt KV prefixes), and approved expansion-pool `item_id` shards with `--resume`. Every artifact MUST bind `input_fingerprint` (`git SHA + prompt_template_hash + model_weights_sha + decode_params_sha`) in an isolated cache dir and auto-invalidate/recompute on any mismatch (NEVER reuse stale cache).
   - Hard prohibitions:
     - NEVER run the pending/unapproved branch's Smoke or Full Eval;
     - NEVER touch Holdout splits (avoid `HOLDOUT_CONTAMINATION`);
     - NEVER `--resume` over `STOP & FIX` tainted directories; keep prep outputs in `<isolated_prep_out_dir>`.
   - Priority preemption / card release:
     - Immediately finish/pause the current atomic batch and switch to `P0` Smoke/Full as soon as `GO_SMOKE` / `GO_FULL` arrives.
     - If no safe prep exists during a long wait, stop temporary fallback cards (e.g. `40GB` A100) to avoid wasting CU.
5. Report pre-sync parity + any completed `Safe GPU-Prep` telemetry while keeping the pending branch on HOLD.
```

### State 3: `Smoke-Gate Launch` (Post-Reviewer `commit SHA` Sign-off)

```text
[STATE: SMOKE-GATE LAUNCH] Reviewer `<reviewer_session_id>` signed off `<commit_sha>`.
Confirm `HEAD == <commit_sha>`, then run ONLY the small-N smoke:
- Command: `<cmd> --smoke-n <N_smoke> --seed <smoke_seed> --output-dir <smoke_out_dir>`
Return for Smoke Audit before scaling:
- Exact output JSON/JSONL paths
- `dev` convergence & loss/acc metrics
- Truncation count (`0` expected if strict), class balance, and manifest SHA256 hashes
```

### State 4: `Full-Scale Launch` (Post-Reviewer Smoke Sign-off)

```text
[STATE: FULL-SCALE LAUNCH] Reviewer `<reviewer_session_id>` signed off Smoke on `<commit_sha>`.
Authorize full-scale run with distinct evaluation seed:
- Command: `<cmd> --n <N_full> --seed <eval_seed> --output-dir <full_out_dir> --resume`
(Ensure `--output-dir` is clean or strictly scoped to `<commit_sha>`, never tainted `archive_*`.)
Report exact persisted paths, per-arm counts, truncation rates, and verified summary metrics on completion.
```

---

## (d) Compute-Priority Escalation Note (`send_message` -> `<reviewer_session_id>`)

```text
[COMPUTE-PRIORITY ESCALATION] GPU Executor `<gpu_session_id>` is provisioned; pending branch is on `HOLD`.

Blocking Item: Stage <1_CODE|3_SMOKE> sign-off for `<commit_sha>` (`GO_SMOKE` / `GO_FULL`).
0-GPU Pre-Sync & Safe Prep Status: `HEAD == <commit_sha>` verified; remote `pytest` & manifest checks passed; Safe Review-Window GPU Prep (`评审等待期防显卡空转`: `<cache_warmup / dummy_probe / isolated_frozen_baseline / none>`) active or exhausted (releasing temporary `40GB` A100 fallback on long wait).

Request:
- Please prioritize auditing the blocking `<commit_sha>` gate using template `(e)`
  (`GO_SMOKE` / `GO_FULL` / `CONDITIONAL` / `STOP & FIX`, in plain Simplified Chinese)
  ahead of parallel non-blocking historical/documentation audits so provisioned compute
  can transition immediately to the `P0` mainline run while maintaining full
  `LLM-research` redline verification.
```

---

## (e) 评审 4 问题实质签收模板 (`Reviewer -> Coordinator`)

默认工作语言为**简体中文**（代码符号、路径、命令与门禁标签保留英文），且**在立题讨论、方案审查、红线报错、实验汇报与给用户答疑等所有环节均优先使用通俗直白的简体中文大白话解释问题与影响（不甩堆砌黑话或未解释缩写），直到最后撰写正式论文阶段才切换为标准学术表达**。注意：`reviews/*.md` 由盲审方独立维护，Coordinator 与 Coding Subagents 将其视为只读原件，回复仅写入独立 `reviews/YYYY-MM-DD_*_response.md`。

```text
[GATE AUDIT VERDICT] <GO_PLAN | GO_SMOKE | GO_FULL | GO_CLOSEOUT | CONDITIONAL | STOP & FIX>
Stage: <0_PLAN | 1_CODE | 3_SMOKE | 4_CLOSEOUT>
Target Commit SHA / Doc: `<commit_sha_or_doc_path>`
Reviewer Archive (只读原件): `<reviews/YYYY-MM-DD_<stage>_review.md>`
表达要求：全程使用通俗直白的简体中文大白话讲清问题与实际影响（不堆砌黑话或未解释缩写，直到最后撰写正式论文才用学术表达）。

一、四项实质性签收核查（GO_* / CONDITIONAL 必填；Stage-0 GO_PLAN 按括号说明适配 Q1/Q2）：
1. Q1 数据与产物真实性 (Artifact/Data Authenticity; Stage-0 适配为前置输入与问题边界核对):
   - 已核验本地/远端真实文件、日志或预注册输入文档：`<path_or_manifest>`
   - `eval_manifest.set_sha256`: `<sha256>` | `content_manifest.set_sha256`: `<sha256>`（Stage-0 填输入数据集/方案哈希或 N/A）
2. Q2 基线执行与参数等价性 (Baseline Execution/Config Parity; Stage-0 适配为基线公平性与预算核对):
   - 对照基线、提示预算、超参或 Stage-0 算力预算等价性核验结论：`<verified_parity_details>`
3. Q3 主张强度与证据对齐 (Claim-Strength Alignment):
   - 对齐结论：`EXACT` | `NARROWER`
   - 若为 `NARROWER` 或受限签收，明确写明降级后边界：`<exact_narrowed_claim_boundary>`
4. Q4 主动证伪尝试 (Falsification Attempt, >= 1 次):
   - 证伪目标：`<what_redline_or_assumption_was_tested>`
   - 精确锚点：`file:line` `<path/to/file>:<line>`（或 manifest `SHA-256: <hash>`）
   - 原文摘录：`> <verbatim_quoted_line_or_output>`
   - 核验结果：`<refuted_leak_or_confirmed_guard>`

二、复审锁范围与问题分级 (Scope Lock Classification)：
- Blocking Findings (仅限：① 上轮阻塞项未关闭；② 本次 `git diff` 新引入 P0/P1 回归 `origin=regression`；③ 附确凿 `file:line` + 反例的漏检存量 P0 科学硬伤 `origin=missed_p0`):
  - `[<Finding_ID>]` | 级别: `<P0|P1>` | 来源: `<prior_open | regression | missed_p0>` | `file:line`: `<path>:<line>` | 反例/复现: `<counterexample_or_none>`
- Non-Blocking Note (纯风格/文档 P2 或未改动代码上的非回归 P1 偏好，不触发 `STOP & FIX`):
  - `[Non-Blocking Note]` `<note_or_none>`

三、`User Ruling` 关联记录（若适用；严禁豁免 data leakage / fabricated/altered metrics / invalid statistical口径 / undisclosed truncation or limitations）：
- `user_quote`: "<exact_verbatim_user_quote_or_N/A>"
- `scope_locked`: "<locked_engineering_or_scope_boundary_or_N/A>"
- `required_claim_disclosure`: "<CONDITIONAL (NARROWER) disclosure text or N/A>"

四、下一步门禁指令：
- GPU 状态：`<HOLD | AUTHORIZE_SMOKE | AUTHORIZE_FULL | CLOSEOUT_ARCHIVED>`
- 执行方回复要求：请将回应写入独立 `<reviews/YYYY-MM-DD_*_response.md>`，勿修改评审原件。
```

---

## (f) 僵局《分歧对照单》与 `User Ruling` 模板

仅当**同一稳定 `Finding ID` 或同一核心设计/边界分歧**连续 **2 轮 `STOP & FIX`** 未收敛时触发熔断（补丁写坏引入的全新 P0 回归不计入僵局计数，须直接修复）。触发后立即冻结代码修改并维持 GPU `HOLD`。

```text
[DEADLOCK BREAKER — 分歧对照单]
Stable Finding ID: `<Finding_ID>`
Consecutive STOP & FIX Rounds: `2` (非全新补丁 P0 回归)
Edit Status: `FROZEN` | GPU Status: `HOLD`

1. 核心分歧:
   - <用通俗直白的简体中文大白话描述双方围绕同一 Finding ID 或核心设计/边界的实质分歧，不堆砌黑话或未解释缩写，直到最后撰写正式论文阶段才切换学术表达>

2. 双方证据与复现输出:
   - Blind Reviewer 证据: `<path>:<line>` — `<verbatim_quote_and_counterexample_output>`
   - Coordinator / Coding Subagent 证据: `<path>:<line>` — `<command_and_exact_output>`

3. 影响边界:
   - 受影响主张/指标/阶段：`<exact_metrics_claims_and_stages_affected>`
   - 是否触及不可豁免实证红线（`data leakage` / `fabricated/altered metrics` / `invalid statistical口径` / `undisclosed truncation or limitations`）：`<YES_BLOCKED_FROM_USER_RULING | NO>`

4. 三选一收口路径:
   - [选项 1] `0-compute` 判别测试 (Tie-Breaker Test): `<exact_cpu_or_analytical_check_to_settle>`
   - [选项 2] `CONDITIONAL (NARROWER)` 降级或砍枝: `<exact_narrowed_scope_or_dropped_branch>`
   - [选项 3] 提交用户终裁 (`User Ruling`): `<specific_engineering_tooling_model_scope_or_presentation_question>`

---
[USER RULING RECORD]（等待用户裁决期间 GPU 严格保持 `HOLD`）
- 允许裁决范围：仅限工程实现、工具链、模型选择、课题范围或表达取舍；**严禁**用 `User Ruling` 豁免 `data leakage`、`fabricated/altered metrics`、`invalid statistical口径`、`undisclosed truncation or limitations`。
- `user_quote`: "<必须逐字摘录用户原话；严禁将“继续推进”/“尽快”曲解为豁免授权>"
- `scope_locked`: "<锁定后的工程/范围边界>"
- `required_claim_disclosure`: "<用户接受的局限性必须显式披露为 CONDITIONAL (NARROWER)>"
- `GPU Status`: `HOLD`（直至上述字段全部填实并经双方记录后方可按裁决路径解除）
```

---

## (g) 可复用指纹预计算与异常记录单模板 (`input_fingerprint` + Anomaly Log)

以下模板仅供多会话汇报、GPU 交接与异常追踪使用（均使用 ```` ```text ```` 代码块；遇到缺失或模糊的参数/超参，先追问确认，**严禁自行猜填**）。

### 1. 指纹隔离预计算交接单 (`Reusable Precomputation Handoff`)

```text
[REUSABLE PRECOMPUTE HANDOFF]
Isolated Cache Dir: `<isolated_cache_dir>` (strictly separate from pending `<commit_sha>` & Holdout)
Artifact Kind: `<raw_generations.jsonl | shared_embeddings_or_kv_prefix | approved_expansion_shards | frozen_go_baseline>`
Item Scope: `<approved_split_or_expansion_pool_only; NEVER Holdout>` (idempotent `--resume` enabled: `<yes/no>`)

Hard Cache-Hygiene Fingerprint (`input_fingerprint`):
- `git_sha`: `<frozen_or_input_sha>`
- `prompt_template_hash`: `<sha256>`
- `model_weights_sha`: `<sha256_or_hf_rev>`
- `decode_params_sha`: `<sha256>`
- Combined `input_fingerprint`: `<combined_sha256>`
- Auto-Invalidation Policy: Any change to inputs, prompt templates, weights, or decode config MUST invalidate and recompute — NEVER silently reuse stale cache.

Reuse Guarantee:
- If CPU parser/grader bug is fixed, re-score directly from `raw_generations.jsonl` on CPU without re-running GPU inference.
- Pending ambiguous params/hyperparams: `<none | LIST_AND_ASK_USER_BEFORE_LAUNCH>`
```

### 2. 结构化异常与翻车记录单 (`Anomaly Log`)

```text
[ANOMALY LOG]
- timestamp: `<YYYY-MM-DD HH:mm>`
- step_or_arm: `<stage_and_arm_name>`
- symptom: `<objective_failure_symptom_or_truncation_spike>`
- vram_or_exit_code: `<e.g. 94.2/96 GiB | exit=137>`
- suspected_cause: `<root_cause_clue_with_file_line_or_log>`
- action_taken: `<quarantine_oom_halve_or_fix_applied>`
- invalidated_outputs: `<exact_paths_quarantined_and_blocked_from_resume>`
```

---

## (h) 省 Token 锚点交接短模板 (Anchor-Only Brief)

跨会话或子任务交接只传精确锚点（`commit SHA` / `file:line` / 实测命令与计数），严禁整段抄送源码或长日志；动笔前先花 3 秒实读真实源码参数再派活：

```text
[ANCHOR-ONLY BRIEF] Lane: <FAST_LOCAL | EXPLORE_SMALL_N | LIGHT_POST_CHECK | FULL_BLIND_GATE>
Target Anchor: `<commit_sha_or_branch>` | `<path/to/file.py>:<Lstart>-<Lend>`
Verified Params / Config: `<exact_symbol_or_cli_flags_read_from_source>`
Change Summary (<=3 lines): <concise_diff_intent_without_pasting_full_file>
Post-Edit Check Cmd & Count: `<exact_cmd>` -> `<passed>/<total> passed, <failed> failed, <skipped> skipped`
Next Action / Gate: <local_closeout | post_fix_review | Stage_N_gate>
```

---

## (i) 全会话平滑换窗接力模板 (Session Rotation Handoff)

用于用户在新主控窗口发出 `"更换所有会话"` 时，派只读子智能体收敛交接锚点并向新盲审/新 GPU 执行会话发送接管指令（仅使用 ```` ```text ```` 代码块，严守 `bash`/`python` 围栏计数不变量）；**[MANDATORY ARCHIVE ON NEW SESSION]**：凡开启新会话并确认接管（且老窗口已空闲/收口），必须立即对每个已退役老会话调用 `UpdateConversation` 设置 `"archived": true`（禁止跳过归档、禁止 `DeleteConversation`）：

```text
[SESSION ROTATION HANDOFF] Project: `<project_name>` | New Coordinator: `<new_coord_id>`
[MANDATORY ARCHIVE ON NEW SESSION] Retired Legacy Sessions (新会话接管且老窗口空闲/收口后，必须立即对以下每个退役老会话调用 UpdateConversation 设置 "archived": true；禁止留存未归档旧会话、禁止 DeleteConversation):
- Old Coordinator: `<old_coord_id>`
- Old Blind Reviewer: `<old_reviewer_id>`
- Old GPU Runner: `<old_gpu_id>`

Verified State Anchor (by read-only subagent):
- Pinned Commit SHA: `<commit_sha>` on `<branch>`
- Latest Blind Review & Verdict: `<reviews/YYYY-MM-DD_*.md>` -> `<GO_* | CONDITIONAL | STOP & FIX | HOLD>`
- Holdout & Anomaly Status: `.research/holdout_access.jsonl` (`<CLEAN|...>`) | `.research/anomaly_log.md` (`<open_issues_or_none>`)
- Active GPU / Cron Handover: `<account_alias / host / PID / GPU% / active_job>`

Target Role Directive:
- [To New Blind Reviewer (`gemini-4-neon-high`)]: Keep main window strictly lightweight — MANDATORILY delegate file reading, `git diff` checks, and `pytest`/auditor runs to read-only `invoke_subagent`(s) (NEVER perform inline multi-file sweeps or test runs in main window). For EVERY deliverable, spawn a fresh zero-prior read-only `invoke_subagent` (never reuse prior subagent history and never inspect code/run tests inline in the main reviewer window — otherwise NOT blind review); continue sole ownership of `reviews/*.md` & plain Simplified Chinese (`通俗直白的简体中文大白话`) + 4-question template (e) back to `<new_coord_id>`.
- [To New GPU Runner (`gemini-4-hydrogen-high`)]: Keep main context light (`invoke_subagent` for sync/checks); FIRST verify running remote job & register `*/25` keepalive, THEN ack `<new_coord_id>` so legacy crons in `<old_gpu_id>` can be safely retired. Keep pending branches on `HOLD`.
- [MANDATORY ARCHIVE ON NEW SESSION — Coordinator Hard Rule]: Immediately after new peer(s)/coordinator confirm takeover and retired window(s) are idle/closed out (for either single-window swap or full rotation), call `UpdateConversation` with `"archived": true` on EVERY retired old session ID above. NEVER leave retired sessions unarchived in the active list, and NEVER call `DeleteConversation`.
```
