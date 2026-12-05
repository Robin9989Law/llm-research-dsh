# 交接模板（DSH 适配版）

来源：上游 `references/handoff_templates.md`。只传锚点，不粘贴整文件或长日志。占位符用 `<>` 标出。

## (a) coordinator → reviewer 评审请求

```text
Lane: <FAST_LOCAL | EXPLORE_SMALL_N | LIGHT_POST_CHECK | FULL_BLIND_GATE>
Stage: <0_PLAN | 1_CODE | 3_SMOKE | 4_CLOSEOUT>
Commit/Artifact: <commit SHA 或 SHA-256>
Scope: <本次唯一要审的范围>
审查问题: <一句话>
必看锚点: <file:line / 产物路径 / 命令与计数>
User Ruling（可选，必须逐字并附来源消息）: <userQuote / sourceMessageId / scopeLocked>
禁止: 不读旧评审结论形成先验；不复用旧子会话；不运行未授权实验。
输出: 新派 fresh subagent；报告 Q1-Q4 + P0/P1/P2 + Finding ID + counterexample。
```

## (b) reviewer 子代理任务

```text
你是本交付物的全新零先验只读评审。不可读取或复用旧评审结论；不可改实现、profile、DSH；只写指定评审报告。
对象: <commit SHA / 文件 / 产物>
Scope: <唯一范围>
必查: Q1 数据与产物真实性；Q2 基线与参数等价；Q3 EXACT/NARROWER；Q4 至少一次主动证伪。
复审锁: 只阻断原项未关闭、本次新回归、漏检存量 P0；P2 记 Non-Blocking Note。
输出: Finding ID / severity / origin / file:line / 反例 / 影响边界。
```

## (c) reviewer → coordinator 签发

```text
Gate: <GO_PLAN | GO_SMOKE | GO_FULL | CONDITIONAL | STOP & FIX | HOLD | GO_CLOSEOUT>
Revision: <n>
Commit: <40/64 hex；GO_SMOKE/GO_FULL 必填>
Scope: <精确授权范围>
Q1: <数据/产物真实性；GO_PLAN 适配前置输入与问题边界>
Q2: <基线/参数等价；GO_PLAN 适配基线公平与预算>
Q3: <EXACT 或 NARROWER + 具体边界>
Q4: <>=1 条主动证伪 + file:line 或 SHA-256>
review:
{
  "stage": "0_PLAN|1_CODE|3_SMOKE|4_CLOSEOUT",
  "lane": "FAST_LOCAL|EXPLORE_SMALL_N|LIGHT_POST_CHECK|FULL_BLIND_GATE",
  "findings": [
    {
      "id": "F-1",
      "severity": "P0|P1|P2",
      "origin": "prior_open|regression|missed_p0|non_blocking",
      "fileLine": "path:line",
      "counterexample": "可复现输入/时序或具体证据"
    }
  ],
  "userRuling": {
    "userQuote": "逐字用户原话",
    "scopeLocked": "锁定范围",
    "requiredClaimDisclosure": "必须披露的主张边界"
  },
  "deadlock": {
    "findingId": "F-1",
    "consecutiveStopFixRounds": 2,
    "frozen": true,
    "gpuHold": true,
    "coreDisagreement": "核心分歧",
    "evidence": "双方证据与复现输出",
    "impactBoundary": "影响边界",
    "resolutionPath": "0-compute|conditional-narrower|user-ruling"
  }
}
```

- `review` 是审计对象，不是执行授权；执行权只看 decision + lead forward + gpu verify。
- `userRuling`/`deadlock` 无事实发生就省略，不要用空占位硬填；userRuling 必须在 summary 或来源消息锚点中可定位。
- lane 矩阵：GO_PLAN→0_PLAN+FULL_BLIND_GATE；GO_SMOKE→1_CODE/3_SMOKE+FULL_BLIND_GATE/EXPLORE_SMALL_N；GO_FULL→3_SMOKE+FULL_BLIND_GATE；GO_CLOSEOUT→4_CLOSEOUT；CONDITIONAL/STOP & FIX/HOLD→全 stage/lane。计划评审使用全盲口径但不产生执行权。
- 非 HOLD 必填 Q1–Q4，每项 ≤2,000 code points；review canonical JSON ≤64 KiB。

## (d) coordinator → gpu 实验任务

```text
Lane: <EXPLORE_SMALL_N | FULL_BLIND_GATE>
State: <HOLD | 0-GPU_PREP | SMOKE | FULL>
Gate/Forward: <无，或 gateId + messageId + revision>
Commit: <SHA>
Scope: <唯一实验范围>
输入指纹: <input_fingerprint>
任务: <同步/预计算/冒烟/全量/回拉>
硬约束: 非 Holdout；隔离目录；原子 JSONL；幂等 resume；0 NaN/Inf；单格完成即回拉。
输出: 实验子 agent 报告 + 产物路径 + 实际命令与计数。
```

## (e) gpu → coordinator 实验汇报

```text
State: <HOLD | PREP | SMOKE | FULL>
Lane: <...>
Gate/Forward/verify: <gateId / messageId / valid|invalid|unknown>
Commit: <SHA>
Run ID / 输出目录: <...>
已完成: <任务与计数>
异常: <timestamp / step_or_arm / symptom / vram_or_exit / suspected_cause / action / invalidated_outputs>
远端状态: <运行/停止/未知；不得把 closeout 当停止证明>
下一步: <继续/止损/回拉/待审>
```

## (f) 两轮僵局分歧单

```text
Finding ID: <F-xx>
连续 STOP & FIX: 2
FROZEN: true
GPU HOLD: true
核心分歧: <...>
双方证据与复现输出: <file:line / 命令 / 计数 / 反例>
影响边界: <...>
三选一收口路径: <0-compute / CONDITIONAL(NARROWER) / User Ruling>
User Ruling（如需要）: user_quote=<逐字原话>; source_message_id=<来源>; scope_locked=<...>; required_claim_disclosure=<...>
映射到 gate.review: 将本分歧单的 findingId/2/true/true/coreDisagreement/evidence/impactBoundary/resolutionPath 填入 review.deadlock；userRuling 仅在逐字原话可定位时填写。
```

## (g) 新 Session 接力

```text
旧 Session: <id>
新 Session: <id>
当前 Run / Revision: <...>
Commit: <SHA>
最新 Gate / HOLD: <...>
GPU/远端状态: <...>
未完成队列: <...>
交接后首要动作: recover → 核对 status → 重建 ready → 继续。
归档: 新 Session 确认接管后使用 DSH 原生归档；不得删除历史。
```
