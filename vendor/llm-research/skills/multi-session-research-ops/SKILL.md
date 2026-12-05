---
name: multi-session-research-ops
description: >-
  编排主控、独立盲审与 GPU 执行三会话闭环科研：支持一键更换全部新会话平滑接力、send_message 门禁审查、四档分流（含探索小样本先测后评）、HOLD/STOP & FIX 止损恢复与省 Token 锚点交接。
---

# 三会话闭环科研编排

用于统筹协调 **主控会话**、**编码子智能体**、**独立盲审会话** 与 **远程 GPU 执行会话** 的标准操作协议，确保“零自审放行、零未审烧卡”。

各门禁模板见 [references/handoff_templates.md](./references/handoff_templates.md)；目录结构可选参考 [references/recommended_workspace_layout.md](./references/recommended_workspace_layout.md)。

## 0. 新项目三会话启动流程（`@skill:conversations`）

启动新科研项目时，将当前主窗口设为主控会话，并通过 `ConversationService`（`http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/<Method>`，携带请求头 `x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN`、`Content-Type: application/json`、`Connect-Protocol-Version: 1`）拉起两个独立同行会话：

1. **先查重再去创建（`ListConversations`）**：在创建同行会话前，当 `$ANTIGRAVITY_PROJECT_ID` 非空时携带 `"projectId": "$ANTIGRAVITY_PROJECT_ID"` 调用 `ListConversations`（独立窗口不传 `projectId`；固定传 `"includeArchived": false`），避免恢复项目时重复拉起评审或实验标签页。
2. **锁定主控窗口（`$ANTIGRAVITY_CONVERSATION_ID`）**：立即将当前主窗口定为 **轻量化消息收发与总调度枢纽**（专职收发 `send_message`、跟踪门禁、通过 `invoke_subagent` 派发干活子智能体并向用户大白话答疑，禁止在主上下文亲自承接重型读写排查），默认使用 **Hydrogen High**（`gemini-4-hydrogen-high`；若当前处于其他模型，开跑前提示用户在界面右上角切回该模型）。可选通过 `UpdateConversation` 设置 `title` 与 `tags` 便于识别。
3. **拉起两个同行会话（`CreateConversation`）**：调用 `CreateConversation`，传入 `"projectId": "$ANTIGRAVITY_PROJECT_ID"`（非空时）、`title`、`model`、`tags` 及包含主控 `$ANTIGRAVITY_CONVERSATION_ID` 的初始 `prompt`（`[{"text": "..."}]`），并记下返回的两个 `conversation.id`：
   - **独立盲审会话（`评审会话`）**：使用 `"model": "gemini-4-neon-high"`（**Neon High**）；负责对抗式 `LLM-research` 审查、维护 `reviews/` 台账以及签发 `STOP & FIX` / `GO` 门禁（主窗口极轻，每个交付物必须新派 `1` 个全新零先验只读 `invoke_subagent` 评审，严禁复用旧子智能体或主窗亲自读码跑测）。
   - **远程 GPU 执行会话（`实验会话`）**：使用 `"model": "gemini-4-hydrogen-high"`（**Hydrogen High**）；负责显卡申请与保活（`@skill:colab-gpu-experiment-ops`）、干净 `commit SHA` 同步、先冒烟后全量与原子 `.jsonl` 续跑，并严格服从 `HOLD` 指令。
4. **沙盒重放规则**：若终端沙盒拦截本地回环请求（出现连接被拒、`"Port ... not allowed for HTTP"` 或 HTTP 403），仅针对该 `curl` 命令在沙盒外重跑一次。
5. **新开/单换会话必立即归档老会话（硬性红线）**：遵循 `@skill:conversations` API，**凡开启新会话（无论主控、独立盲审还是 GPU 执行窗口，单换或全换皆同），只要新会话已 `CreateConversation` 启动并确认接管（且老窗口已空闲/收口），必须立即调用 `UpdateConversation` 设置 `"archived": true` 归档对应全部已退役老会话**（严禁把退役老对话继续留在活跃列表，也严禁使用 `DeleteConversation` 删除转录）。

### 一键更换全部新会话接力协议（用户指令：`"更换所有会话"` / `"全部换新会话"`）

当用户在新主控窗口发出 **“更换所有会话”** 时，主控禁大量读仓或手写总结，按以下 `5` 步接管：

1. **识别现存会话（`ListConversations`）**：调用 `ListConversations`（规则同上），盘点现存未归档窗口，区分**待退役旧三会话**与**已手动新开（或需 `CreateConversation` 新建）的同行窗口**（评审 `gemini-4-neon-high`；GPU `gemini-4-hydrogen-high`），绝不重复拉起多余标签页。
2. **只读子智能体提取锚点（保主控极轻）**：派 `1` 个只读 `invoke_subagent` 提取最新 `commit SHA`、最近 `reviews/*.md` 裁决、`.research/`（`holdout_access.jsonl`、`precompute_manifest.json`、`anomaly_log.md`）与旧三会话末尾进度/定时 GPU 任务清单，浓缩为模板 `(h)` 回传主控。
3. **绑定并唤醒新同行（`CreateConversation` / `send_message`）**：标本窗为新主控；缺同行窗则按 `## 0.` 拉起，已有则 `send_message` 发模板 `(i)`（锁本主控 `$ANTIGRAVITY_CONVERSATION_ID`、重申 `reviews/*.md` 只读隔离与当前 `HOLD`/已批范围）。
4. **“先新后旧”平滑移交 GPU 保活与强制归档**：**必须先等新 GPU 执行会话确认接管远端卡运行态并重建 `*/25` 守护定时任务回执后**，主控才向旧会话发出退役收尾通知，提醒/协助用户停掉旧定时任务，并**必须立即调用 `UpdateConversation` 设置 `"archived": true` 归档对应全部已退役老会话**（单换或全换皆同；严禁把退役老对话继续留在活跃列表，也严禁使用 `DeleteConversation` 删除转录），严防保活真空或双控抢卡撞车。
5. **回传接管结果**：主控用“三成关键数据 ＋ 七成大白话”汇报新三会话 ID、远端显卡与门禁状态及已 `UpdateConversation`（`"archived": true`）归档的旧会话 ID。

## 1. 角色分工、产物只读保护与工作语言

- **默认工作语言与全程通俗表达**：主控、评审与实验三方的汇报、`send_message` 跨会话消息以及面向用户的总结，一律默认使用 **简体中文**。从立题讨论、方案审查、红线报错、实验汇报到给用户答疑的全流程，所有会话都必须优先使用 **通俗直白的简体中文大白话** 讲清问题与实际影响，避免向用户堆砌生僻术语或未解释的缩写，**直到最后撰写正式论文阶段** 才切换为正式学术表达。代码标识符、文件路径、命令、`Finding ID` 以及门禁标签（`GO_PLAN` / `GO_SMOKE` / `GO_FULL` / `GO_CLOSEOUT` / `CONDITIONAL` / `STOP & FIX` / `HOLD`）保留英文原样。
- **独立评审产物只读保护**：主控与编码子智能体必须把 `reviews/*.md` 视为 **只读** 文件。只有独立盲审会话有权创建或更新 `reviews/*.md` 报告；主控与编码子智能体的整改回复必须另写到独立的 `reviews/YYYY-MM-DD_*_response.md` 文件中，严禁直接修改或覆盖原始评审文件。

| 角色 | 职责范围与可用工具 | 严禁红线 |
| :--- | :--- | :--- |
| **主控会话**（主窗口） | 保持主上下文极轻：专职收发 `send_message`、跟踪门禁、通过 `invoke_subagent` 派发检索/编码/验证子智能体、汇总结论与用户答疑 | 严禁在主上下文直接干重活（代码/文献检索、多文件读写排查、多轮本地测试及编码修改一律派子智能体，主控仅作极轻量确认）；严禁自审签发门禁；严禁编造未实测指标；严禁编辑 `reviews/*.md`（回复仅写 `*_response.md`） |
| **编码子智能体**（`invoke_subagent`） | 负责落地代码修复、编写对抗式 `RED->GREEN` 单测、跑本地 CPU 检查（`pytest`、`--dry-run-scan-only`）与同步文档 | 严禁推送未验证的改动或直接触发远程 GPU 跑卡；严禁编辑 `reviews/*.md`（整改记录写到独立的 `*_response.md`） |
| **独立盲审会话**（同行会话） | 保持盲审主上下文极轻，专职消息路由、维护 `reviews/*.md`（唯一写入方）与签发门禁；每个交付物（方案/代码/冒烟/全量/大纲/论文段落）均通过 `invoke_subagent` 新派 `1` 个全新零先验只读子智能体完成独立核查 | 严禁在盲审主上下文直接承担重度读文件、全仓检索或批量跑测（具体核查、对账与验证测试必须强制经 `invoke_subagent` 派零先验只读子智能体执行）；每个交付物（方案/代码/冒烟/全量/大纲/论文段落）必须每次新派 `1` 个全新零先验只读 `invoke_subagent` 评审（严禁复用旧子智能体、严禁主窗口亲自读源码跑测，否则视为无效非盲审）；严禁直接修改实现代码；严禁未经核验 `file:line` 与实测输出就轻信作者摘要 |
| **远程 GPU 执行会话**（同行会话） | 保持主上下文轻量，只留 GPU 保活定时任务（`*/25`）、消息路由与结果汇总；具体同步、`0-GPU Pre-Sync`、冒烟/全量启动与结果回拉核验均通过 `invoke_subagent` 派发（经 `define_subagent` 定义，如 `gpu-experiment-runner`）；单格完成即全量回拉（禁攒多格），VM 满 `21.5–22h` 强制执行 `PRE_EVICTION_DRAIN` 防回收撤离 | 正式/主线及大样本（`N>32`）训练评测未收到主控转发的书面签发前严禁启动，仅允许按 §5 探索小样本快测车道在闲置测试卡隔离跑非 Holdout `N<=32` 诊断，且严禁替代正式签发；严禁在 `STOP & FIX` 污染目录上直接续跑；严禁在主上下文直接跑多步重型操作 |

*测试设计配合 `@skill:experiment-redline-audit`，Colab 与显存硬件执行配合 `@skill:colab-gpu-experiment-ops`。*

## 2. 六步闭环科研流转与 4 问实质性签发

评审每次签发门禁（`GO_PLAN`、`GO_SMOKE`、`GO_FULL`、`GO_CLOSEOUT` 或 `CONDITIONAL`）都必须采用 [references/handoff_templates.md](./references/handoff_templates.md) 中的模板 `(e)`，并对 **全部 4 个必答签发问题** 给出实质性核查结论：

1. **Q1 — 数据与产物真实性**：核验磁盘或锁定 `commit SHA` 上的真实产物、日志与清单哈希（处于立题/设计 `GO_PLAN` 时，Q1 适配为 **前置输入与问题边界核对**：对照原始文档核验输入数据集、问题定义与“做什么/不做什么”范围边界）。
2. **Q2 — 基线执行与参数等价性**：核验各基线是否按等价的上下文、提示预算与超参数公平跑完（处于 `GO_PLAN` 时，Q2 适配为 **基线公平性与预算核对**：核验计划中的基线设置、算力预算与对齐控制）。
3. **Q3 — 主张强度与证据对齐**：明确标注 `EXACT` 还是 `NARROWER`。凡属收窄口径或受 `User Ruling` 约束的边界，必须写明降级后的精确范围。
4. **Q4 — 主动证伪尝试**：至少记录 `>= 1` 条具体证伪核查，并给出精确的 `file:line` 与原文引用（`> ...`）或清单 `SHA-256` 哈希。

### 六步全周期流转规范（先开框架，逐关过审）

1. **Step 1 — 立题验证（主控说想法 → 评审按方法论核验）**：
   - 先按 `## 0.` 启动完整三会话闭环；用户在 **主控窗口** 说出初步研究想法，主控整理背景后转交 **独立盲审会话**。
   - **独立盲审会话** 严格启用 `@skill:research-novelty-and-framing-audit` 执行“先查后断”、近邻原文比对、六问机制边界、零数值初筛与反向证伪分析，判定是否值得推进。
2. **Step 2 — 范围与实验设计（主控定“做与不做” + 出方案 → 评审签 `GO_PLAN` → 进实验会话）**：
   - 主控先与用户敲定清晰的范围边界（**做什么、明确不做什么**），再派子智能体起草完整实验设计方案（`docs/...`）。**重型/核心改动须先就方案文档签发 `GO_PLAN` 再写代码，随后再将代码与 `0-compute` 验证**（`pytest`、`--dry-run-scan-only --seed <smoke_seed>`、`--cpu-mock-smoke`）连同干净 `commit SHA`（附 `eval_manifest.set_sha256`、`content_manifest.set_sha256`）送审预核。
   - 仅当评审针对方案与代码签发 4 问齐全的 **`GO_PLAN`**（及代码预审通过）后，才交由 **GPU 实验会话** 进入同步与上卡流程。
3. **Step 3 — 实验过程三方循环（主控 ↔ 评审 ↔ 实验）**：
   - **等待期与 `0-GPU Pre-Sync`**：待审分支保持 **`HOLD`**，先做 **`0-GPU Pre-Sync`**（`git pull --ff-only` 或 `git archive` 一致性同步，跑通远端 `pytest` 与 `--dry-run-scan-only`）。若远程显卡就绪，按 **评审等待期防显卡空转** 执行安全准备：① **缓存预热**（权重/分词器本地 `cache`）；② **硬件探针**（虚拟/公开输入测峰值显存 `<= 0.88 * VRAM`、KV-cache 与 OOM 减半，严禁碰 Holdout）；③ **已获批冻结任务**（仅限处于 `GO`-locked 冻结状态、与待审分支零依赖冲突的独立上游/基线，且 **必须在检出至 `GO`-locked 冻结 commit SHA 的独立隔离目录中执行**，或先以 `git diff <frozen_sha> <commit_sha>` 证明 loader/util/config 零共享改动）。严禁跑未批分支冒烟/全量、严禁碰 Holdout（防 `HOLDOUT_CONTAMINATION`）、严禁在 `STOP & FIX` 目录续跑；收到 `GO_SMOKE` / `GO_FULL` 后立即抢占切回 `P0` 主线，若长等无安全任务可做按 `@skill:colab-gpu-experiment-ops` 停掉临时 `40GB` `A100` 止损 `CU`。
   - **冒烟 → 修复 → 全量循环**：拿到精确 `<commit_sha>` 的书面 `GO_SMOKE` 后由实验会话跑 `--smoke-n`（在 `STOP & FIX` 后须重做 `0-GPU Pre-Sync`）；将冒烟指标、截断与均衡汇报给评审拿到 `GO_FULL` 后再授权全量跑卡（如 `--seed 202603`）。
   - **防丢与防回收硬规矩**：单格完成即于当次 `*/25` 巡检内全量回拉（禁攒多格），按 `/proc/uptime` 监控到 VM 满 `21.5–22h` 强制执行 `PRE_EVICTION_DRAIN` 防回收撤离并切换新卡 `--resume`。
4. **Step 4 — 实验数据整理（主控整理完交评审 → 审定重做与补测）**：
   - 实验跑完后，主控派子智能体结合 `audit_dataset.py` 与 `audit_stats.py`（聚类 Bootstrap、功效与缺臂检查）整理完整结果矩阵与异常日志，统一交给 **独立盲审会话**。
   - **评审** 逐项核对真实性、对比公平性与统计口径，明确拍板**哪些结果必须重做、哪些需要补测对齐、哪些予以锁定**，形成复核结论并留存 `reviews/`。
5. **Step 5 — 可视化阶段（主控出方案 → 评审过红线 → 再呈交用户审核）**：
   - 数据经评审锁定后，主控基于锁定数据提出图表可视化方案（选图型如配对差值图 / Agent 闭环图、配色、子图与图注统计口径）并跑通 `audit_paper.py` 插图检查（`fig-lint`、`svg-check`、`svg-layout-check`、`pdf-text-check`）。
   - **必须先由评审检查通过**（无误导误差棒、无彩虹色图、落纸字号与图文一致达标）后，**主控再呈交给用户最终审核拍板**。
6. **Step 6 — 写论文与投稿阶段（主控先写大纲 → 评审通过 → 逐块写、逐块评）**：
   - 正式动笔前，**主控** 先整理全文结构大纲与各节主张–证据映射送 **评审** 核查（确认 `EXACT` / `NARROWER` 边界与证据不漏项）。
   - **大纲经评审通过后**，按 `@skill:paper-writing-and-polishing` 切换正式英文学术写作，严格执行 **“逐块撰写、逐块送评审把关”**（配合 `audit_paper.py` 的 `tex-sync` / `bib-check` / `consistency-sweep` / `claim-hygiene`），全部收口后由评审签发 `GO_CLOSEOUT` 并接入 `@skill:mock-review-and-rebuttal` 做投稿前模拟审稿与返修打包。

## 3. 紧急 `HOLD`、`STOP & FIX` 止损恢复、僵局熔断与复审锁范围

一旦评审签发 `STOP & FIX`，或冒烟/执行端触发红线（`STRICT_NO_TRUNCATION_VIOLATION`、`DEV_CONVERGENCE_GATE_FAILED`、`DATA_LEAKAGE_DETECTED`、类别严重偏斜或分数异常塌缩），立即执行以下 4 步：

1. **立即冻结**：向 GPU 执行会话发送 **`HOLD`**，暂停所有排队中的全量任务，同时保活健康运行时与心跳。
2. **隔离污染产物**：在本地与远端同时把污染输出目录移入 `outputs/.../archive_<reason>/`；严禁覆盖或直接在污染断点上 `--resume`。
3. **子智能体 `RED->GREEN` 修复**：派编码子智能体完成三件事：(a) 把回复写进独立的 `reviews/YYYY-MM-DD_*_response.md`（保持原 `reviews/*.md` 严格只读），(b) 修复根因并补一条能复现该故障的确定性对抗 `RED->GREEN` 单测，(c) 重跑全套 `0-compute` 检查。
4. **复审闭环**：推送新 `commit SHA` -> 拿到评审复审签发 -> 重跑 `Smoke` 验证通过后再解锁全量。

### 3.1 复审锁范围

因 `STOP & FIX` 触发复审时，评审的拦截权限严格锁定在以下 3 项之内：
1. **(i) 原阻断项关闭情况**：此前提出的阻断性 `Finding ID` 是否已真正解决；
2. **(ii) 新 `git diff` 引入的回归**：本次新 `git diff` 范围内新引入的 **P0 或 P1 回归问题**；
3. **(iii) 此前漏掉的存量 P0（`origin=missed_p0`）**：新发现的、原本就存在的 **P0 级科学诚信或正确性缺陷**，必须附带精确 `file:line` 与可复现反例，并显式标记 `origin=missed_p0`。

复审中新注意到的纯代码风格/文档问题（**P2**），以及未改动代码上的非回归型偏好建议（**P1**），一律记为 `Non-Blocking Note`，严禁以此触发 `STOP & FIX`。

### 3.2 两轮僵局熔断协议

- **区分“修出新 Bug”与“设计僵局”**：补丁写坏引入的新 P0 回归不计入僵局次数。仅当 **同一个稳定 `Finding ID`**（或同一核心设计/边界取舍）经历 **连续 2 轮 `STOP & FIX`** 仍无法收敛时，才触发僵局熔断。
- **冻结改码并升级**：同一 `Finding ID` 或核心分歧第 2 轮仍未收敛时，**立即冻结代码修改**，算力保持 **`HOLD`**，并按 [references/handoff_templates.md](./references/handoff_templates.md) 模板 `(f)` 发出四要素 **《分歧对照单》**：
  1. `核心分歧`（稳定的 `Finding ID` 与核心争议点）
  2. `双方证据与复现输出`（各方 `file:line` 引证与可复现输出）
  3. `影响边界`（对主张成立性、指标与下游阶段的精确影响）
  4. `三选一收口路径`：
     - **(1) `0-compute` 判别测试**：跑一个确定性的 CPU 或解析检验直接定分止争；
     - **(2) `CONDITIONAL (NARROWER)` 降级或砍枝**：收窄主张边界，或砍掉有争议的分支；
     - **(3) 提交用户终裁**：升级交由用户做出 `User Ruling`。

### 3.3 `User Ruling` 科学诚信与原话溯源边界

- **允许裁决范围**：`User Ruling` **仅限于** 工程实现、工具链选型、模型选择、项目范围或表述取舍。
- **不可豁免的实证红线**：`User Ruling` **严禁** 用来豁免任何实证或科学诚信红线：
  - `data leakage`（数据泄露）
  - `fabricated/altered metrics`（篡改或编造指标）
  - `invalid statistical口径`（失效统计口径）
  - `undisclosed truncation or limitations`（未披露截断或局限性）
- **必填字段与 `HOLD` 不变量**：每一条 `User Ruling` 记录都必须包含：
  - `user_quote`：用户逐字原话（严禁把 `"继续推进"`、`"尽快"`、`"go ahead"` 等泛泛催促曲解成放行缺陷或跳过限制的授权）；
  - `scope_locked`：精确锁定的适用范围或选定的折中方案；
  - `required_claim_disclosure`：强制披露声明文本（凡用户同意保留的局限性，必须以 `CONDITIONAL (NARROWER)` 显式写明）。
- 等待 `User Ruling` 期间，GPU 执行会话必须始终保持 **`HOLD`**。

## 4. 算力优先调度、并行子智能体派发与等待期静默

当远程 GPU 节点已就位且待审分支处于等待评审状态（未批分支 `HOLD`）时，**不要让显卡被动空等**：从 Step 3 调起 **评审等待期防显卡空转** 任务（模型/分词器缓存预热、虚拟输入显存/KV-cache/吞吐硬件探针，或处于 `GO`-locked 冻结状态、使用独立隔离目录且零接触 Holdout 的上游资产/解耦基线），同时请评审会话 **优先签发阻塞卡点的 `commit SHA` 代码或冒烟门禁**，非阻塞事后审计报告靠后处理。一旦评审签发 `GO_SMOKE` / `GO_FULL`，待当前原子批次收尾后立即抢占切换给 `P0` 主线已批实验；若长等待期间没有安全准备工作可做，按 `@skill:colab-gpu-experiment-ops` 释放临时兜底卡（如 `40GB` A100）止损 `CU`。在主控正全力推进或疏通算力门禁期间，评审会话进入 **静默等待模式**：先把完成的非阻塞文档或收尾报告存盘在 `reviews/` 本地，等阻塞算力门禁打通后再发送，避免打断主控当前上下文。

### 优先级并行子智能体派发

- **独立任务并行派发**：当主控会话或远程 GPU 执行会话同时接到多个互不依赖的任务时，应 **并行** 发起多个 `invoke_subagent` 调用，而不是串行排队——前提是写入目标互不重叠（或通过 `Workspace: "share"` / `"branch"` 隔离，避免并发改同一个文件）。
- **明确优先级序列（执行 / 算力 / 送审）**：
  1. **P0（阻塞算力与门禁修复）**：修复 `STOP & FIX` 缺陷、执行冒烟或全量跑卡（收到 `GO_SMOKE` / `GO_FULL` 后立即平稳抢占评审等待期防显卡空转任务），或提交用于解锁已开机显卡的阻塞性 `commit SHA` 审计。
  2. **P1（预同步与评审等待期防显卡空转）**：`0-GPU Pre-Sync`、评审等待期防显卡空转任务（缓存预热、虚拟硬件显存/KV-cache 探针、处于 `GO`-locked 冻结状态的独立上游或基线运行）、环境准备与独立实验分支。
  3. **P2（非阻塞日常杂务）**：文档润色、界面/工具小修或历史台账整理（不得挤占 P0 派发，也不得打断进行中的 P0 门禁）。

## 5. 省 Token 与降往返分级流程

1. **四档车道分流（按规模与风险定审级，不搞一刀切）**：
   - **快车道（免盲审）**：纯 UI、文案整理或非核心单测，本地跑通直接闭环；
   - **探索小样本快测车道（先测后评、有问题再测）**：针对闲置测试卡的非 Holdout 小规模探索，硬上限锁定 **`N<=32`**；必须保持隔离目录与探索种子、**严禁接触或读取 Holdout（防 `HOLDOUT_CONTAMINATION`）、严禁覆盖冻结基线与复用 `STOP & FIX` 污染目录**、校验 `0 NaN/Inf` 后**直接上卡先测后评**；**探索期具体数值严禁写入冻结正文**（须在独立新样本重新验证）；任何 **`N>32`** 扩跑或正式结论，必须打包原始日志送盲审先签发 **`GO_SMOKE` / `GO_FULL`** 后解锁；
   - **轻审车道（省前审）**：边界明确小补丁，跳 Stage-0，跑通 `0-compute` 直接复核；
   - **全套双盲（必走全门禁）**：核心架构、防泄露、正式大样本（`N>32`）主跑与统计口径改动。
2. **动笔前 3 秒先摸真源码参数**：出方案或派活前，先实读目标函数签名、配置字段与真实报错行号，从源头压掉因猜错参数引发的 `REVISE_PLAN` 返工轮。
3. **三窗只管收发裁决 ＋ 只传锚点不抄全文 ＋ 轻活轻模型**：主控、独立盲审与实验三大主窗口严守轻量化收发与决策，代码排查、改动、核查与跑测一律 `invoke_subagent` 下沉子智能体（盲审每个交付物必新派零先验只读 `invoke_subagent`，严禁复用旧子智能体）；跨会话与子任务交接统一用模板 `(h)` 只传 `commit SHA` / `文件:行号` / 实测命令与计数，不粘贴整文件或长日志；只读核查优先派发轻模型；主会话接近 ~150k Token 时主动 `/compact` 或切新窗接力（开启新会话并确认接管后，必立即调用 `UpdateConversation` 设置 `"archived": true` 归档老会话，禁留未归档旧会话、禁 `DeleteConversation`）。
