# Antigravity 科研编排机制迁移计划 v3

日期：2026-12-05  
上游：`https://github.com/Robin9989Law/llm-research`  
上游 revision：`623493843eeed568a43cdb65c0037907dafc8dc0`  
当前版本：`llm-research-dsh@1.0.0` → 目标 `1.1.0`  
用户裁定：`EXPLORE_SMALL_N` 采用上游“探索先测后评”，不要求前置 gate。

## 1. 迁移范围

### 1.1 角色与自动识别

- `start` 后 lead 自动成为 coordinator。
- coordinator 只负责代码实现（可直接写代码或派编码子 agent）、任务调度和用户沟通；严禁在本会话评审、盲审、签 gate 或代替 reviewer/gpu 执行审查/实验。主上下文保持轻量，重型检索/排查/跑测优先下沉。
- reviewer 主上下文只负责消息路由、派发全新零先验子会话、汇总报告、维护 `reviews/*.md`、签发 gate；每个交付物/复审必须新派 fresh `subagent`，禁止复用旧子会话、禁止 `subagent_fork`、禁止主上下文亲自读码/跑测。
- gpu 主上下文只负责 verify（当该车道需要时）、派发实验子 agent、汇总结果；具体同步、0-GPU Pre-Sync、冒烟/全量、回拉与核验全部由子 agent 执行。
- 动态角色提示只使用当前 DSH 支持的 `systemPrompt.section((context) => ...)`，从 `context.scope` 保守解析 Session id（先 `scope.session.id`，再 `scope.id`），不读取不存在的 `context.agent`。
- orchestrator 维护 durable run 的同步派生角色缓存：激活时 `initializeRoleCache()` 完整重建，存储不可读则激活 fail closed；start intent 落库后立即缓存；recover/status/start 返回前刷新。缓存不得覆盖 durable mapping。
- 未知 Session 不显示角色身份；closed run 只显示历史角色和“无执行权”；starting/degraded 不显示执行授权。provider 保持同步，不在回调中异步读 storage。

### 1.2 科研流程与签发

- 迁移六步闭环：立题 → GO_PLAN → 实验循环 → 数据整理 → 可视化 → 写作/返修。
- 迁移四问实质签发：Q1 数据/产物真实性；Q2 基线/参数等价；Q3 EXACT/NARROWER；Q4 主动证伪（file:line 或 SHA-256）。
- gate 新增可选 `review` 审计结构；正式评审由 prompt/资源要求填写，但旧调用保持兼容。`review` 为 strict object，所有字符串按 Unicode code points 计数，禁止 `null`、未知字段和额外默认值：

  | 字段 | 类型 | 必填 | 枚举/上限 |
  |---|---|---|---|
  | `stage` | string | 是 | `0_PLAN \| 1_CODE \| 3_SMOKE \| 4_CLOSEOUT` |
  | `lane` | string | 是 | `FAST_LOCAL \| EXPLORE_SMALL_N \| LIGHT_POST_CHECK \| FULL_BLIND_GATE` |
  | `findings` | array | 是 | 0–20 项，有序列表；顺序参与 hash |
  | `findings[].id` | string | 是 | 1–128 |
  | `findings[].severity` | string | 是 | `P0 \| P1 \| P2` |
  | `findings[].origin` | string | 是 | `prior_open \| regression \| missed_p0 \| non_blocking` |
  | `findings[].fileLine` | string | 是 | 1–512 |
  | `findings[].counterexample` | string | 是 | 1–2,000 |
  | `userRuling` | object | 否 | strict；提供时下列三项均必填 |
  | `userRuling.userQuote` | string | 是 | 1–2,000 |
  | `userRuling.scopeLocked` | string | 是 | 1–2,000 |
  | `userRuling.requiredClaimDisclosure` | string | 是 | 1–2,000 |
  | `deadlock` | object | 否 | strict；提供时下列字段均必填 |
  | `deadlock.findingId` | string | 是 | 1–128 |
  | `deadlock.consecutiveStopFixRounds` | integer | 是 | 固定为 `2` |
  | `deadlock.frozen` | boolean | 是 | 固定为 `true` |
  | `deadlock.gpuHold` | boolean | 是 | 固定为 `true` |
  | `deadlock.coreDisagreement` | string | 是 | 1–2,000 |
  | `deadlock.evidence` | string | 是 | 1–4,000 |
  | `deadlock.impactBoundary` | string | 是 | 1–2,000 |
  | `deadlock.resolutionPath` | string | 是 | `0-compute \| conditional-narrower \| user-ruling` |

- `review` 规范化后 canonical JSON 的 UTF-8 字节数不得超过 64 KiB；该预算加上既有 gate 文本预算后仍远低于 delivery envelope 1,000,000 上限。findings 保持输入顺序，不按 id 排序；optional 字段缺省时省略，不补 `null`/`{}`。Non-Blocking Note 用 `severity=P2, origin=non_blocking` 表示。
- `review` 缺省时完全从 canonical payload 省略，旧 gate hash 不变；`review:null`、`review:{}`、未知字段、超限或非法枚举全部拒绝。提供时全部内容进入 payload hash/envelope。
- 完整 stage×decision 矩阵：GO_PLAN→`{0_PLAN}`；GO_SMOKE→`{1_CODE,3_SMOKE}`；GO_FULL→`{3_SMOKE}`；GO_CLOSEOUT→`{4_CLOSEOUT}`；CONDITIONAL/STOP & FIX/HOLD→`{0_PLAN,1_CODE,3_SMOKE,4_CLOSEOUT}`。
- 完整 lane×decision 矩阵：GO_PLAN→`{FULL_BLIND_GATE}`；GO_SMOKE→`{FULL_BLIND_GATE,EXPLORE_SMALL_N}`；GO_FULL→`{FULL_BLIND_GATE}`；GO_CLOSEOUT/CONDITIONAL/STOP & FIX/HOLD→全部四车道。`review` 缺省时不执行 stage/lane 组合校验。
- 迁移复审锁范围：只阻断原项未关闭、本次 diff 新回归、漏检存量 P0；P2/非回归偏好记 Non-Blocking Note。
- 迁移两轮僵局熔断与 User Ruling 诚信红线。

### 1.3 四档车道与探索策略

- `FAST_LOCAL`：纯 UI/文案/非核心单测，本地闭环，不涉及 GPU verify。
- `LIGHT_POST_CHECK`：边界明确的小补丁，0-compute 自检后复核，不涉及 GPU verify。
- `EXPLORE_SMALL_N`：按用户裁定恢复上游“先测后评”。仅限闲置测试卡、非 Holdout、`N<=32`、隔离目录与探索种子；严禁覆盖冻结基线、复用 `STOP & FIX` 污染目录、接触 Holdout；校验 0 NaN/Inf；探索数值禁入冻结正文。此车道不需要前置 GO gate，但仍必须由 gpu 子 agent 执行，并在汇报中明确标为探索性。
- `FULL_BLIND_GATE`：核心架构、防泄露、正式大样本 `N>32` 主跑与统计口径改动，必须 reviewer 签发最新 `GO_SMOKE/GO_FULL`，lead forward，gpu durable verify valid 后才执行。
- `N>32` 扩样本或形成正式结论必须从探索车道升级为 `FULL_BLIND_GATE`。

### 1.4 GPU 与实验机制

- 迁移四状态：HOLD → 0-GPU Pre-Sync/Safe Review-Window Prep → Smoke → Full。
- 迁移 `input_fingerprint`、Holdout 隔离、`<=0.88*VRAM`、原子 JSONL/`--resume`、单格完成即回拉、`*/25` 保活、21.5h 开始撤离/22h 硬死线。
- 明确这些是 gpu 子 agent 的工作规程；DSH 插件本身不执行真实 GPU 任务、不创建定时任务、不持有凭据。
- `EXPLORE_SMALL_N` 的免前置 gate 是 prompt/工作流策略，不是工具级硬隔离；插件无法核实真实 N、Holdout 或卡型。

### 1.5 交接、语言与规则

- 默认简体中文大白话，正式 `.tex` 才切学术表达；三成关键数据在前、七成白话解释在后。
- `reviews/*.md` 只有 reviewer 可写；coordinator/编码子 agent 只写 `*_response.md`。
- 跨会话/子任务只传 commit SHA、file:line、实测命令与计数，不粘贴全文/长日志。
- 主上下文接近约 150k token 时使用 DSH `/compact` 或新 Session 接力；新 Session 确认接管后使用 DSH 原生归档，不删除历史。

## 2. 资源 manifest、寻址与预算

资源放在包内 `docs/antigravity/`，通过 `fileURLToPath(new URL('../docs/antigravity/', import.meta.url))` 从包根解析为绝对路径；prompt 注入具体路径，不依赖项目 cwd。

| 资源 | 来源 | 主要读者 | 预算 |
|---|---|---|---|
| `multi-session-research-ops.md` | 上游 SKILL 适配 | coordinator/reviewer/gpu | <=180 行，<=16 KiB |
| `handoff-templates.md` | 上游 handoff 适配 | 三角色按需 | <=240 行，<=20 KiB |
| `gpu-experiment-ops.md` | 上游 Colab skill 适配 | gpu + 实验子 agent | <=180 行，<=16 KiB |
| `epistemic-discipline.md` | 上游 global rule 适配 | 三角色 | <=40 行，<=4 KiB |
| `research-redlines.md` | 上游 rules/AGENTS 与 redline 要点适配 | coordinator/reviewer | <=180 行，<=16 KiB |
| `workspace-layout.md` | 上游 layout 适配 | coordinator | <=80 行，<=8 KiB |
| `licenses/nature-skills-MIT-notices.txt` | 上游完整 MIT notice | 分发必带 | 原文全文 |

- `package.json` 的 `files` 增加 `docs/antigravity`；manifest 测试断言所有资源、MIT notice、相对链接与 tarball 内容。
- role × stage 矩阵：coordinator 读 workspace-layout + epistemic + redlines；reviewer 按 0/1/3/4 阶段读 multi-session + handoff + redlines；gpu 按 HOLD/Prep/Smoke/Full 读 multi-session + handoff + gpu-ops。每次最多读取一份阶段资源，单次读取 <=200 行或 <=20 KiB，超出用锚点摘要。
- 三角色 system prompt 角色指令合计 <=8 KiB；详细规程不重复塞入 prompt，只注入绝对路径与阶段索引。
- token 预算采用保守估算 `estimatedTokens = ceil(UTF8Bytes / 2)`（覆盖中英混排，实际模型 tokenizer 可能不同）：首轮角色注入估算 <=4,096 tokens，单阶段资源读取估算 <=10,240 tokens；验收时记录实际 usage，超出估算预算即收紧资源或拆份。

## 3. DSH 映射与非目标

- Antigravity `ConversationService` → 本插件 start/send/status/recover。
- `invoke_subagent` → 盲审只用 fresh `subagent`；`subagent_fork` 仅用于非盲审且确实需要继承已完成上下文的编码/续接任务。
- `UpdateConversation archived` → DSH 原生归档；插件不删除 Session，不在本轮新增旋转工具。
- Hydrogen/Neon 固定模型 → 保持创建时复制 lead 当前模型快照，不硬编码模型。
- Colab CLI/MCP → gpu 子 agent 按可用工具执行；插件不内置执行器或密钥。
- 不新增 GPU 全工具 guard、远程硬停止、文件系统隔离、真实 GPU 执行器或右侧栏看板。角色纪律以 system prompt + bootstrap + 结构化 gate + **reviewer/gpu 主窗口 Agent-scoped tool guard** 落地；该 guard 只拦主窗口的 read/bash/terminal/run_code/workflow/fork 等重型路径，允许读取包内资源，子 agent 不受限，不构成 GPU 全工具硬隔离。

## 4. 实现要点

- 升级包版本从 1.0.0 至 1.1.0。
- `lib/prompts.js` 增加三角色完整指令、阶段资源绝对路径与探索车道口径。
- `lib/orchestrator.js` 增加同步角色缓存与 `promptForAgent(scope)`。
- `index.js` 激活时初始化缓存，注册 `({scope}) => orchestrator.promptForAgent(scope)` section。
- `lib/schema.js` / `lib/gates.js` / `lib/envelope.js` 增加 `review` 结构的规范化、schema 校验与 payload hash；旧 hash 不变。
- `index.js` gate 工具参数暴露 `review` DSL。
- 新增 `docs/antigravity/` 资源与完整 MIT notice，纳入 package files，保留上游 revision 与来源。
- 更新 README、INSTALL、locale 描述，准确披露迁移范围、探索车道裁定与限制。

## 5. 测试与验收

- 角色缓存：start 后三角色 prompt 正确；未知/closed/starting/degraded 行为；重启激活后从 durable store 重建。
- 动态 prompt：调用真实 `systemPrompt.assemble()`，使用 scope 身份验证三角色文本、未知 Session 无角色文本、closed 无执行授权。
- 缓存竞态：start/recover/status 并发、storage 不可读、旧/新 run 映射冲突；缓存不得覆盖 durable mapping。
- 盲审真实性：真实验收保留子 Session trace，证明 fresh child 没有继承 reviewer/lead 已完成对话；禁止 fork。
- gate `review`：旧黄金 hash、旧 v1 record 解析、同 gateId 重试、review 改变拒绝、未知字段/超限拒绝、envelope hash 随 review 改变但 verify 仍正确。
- 资源：真实 tarball 解包安装后每个资源存在、相对链接可解析、MIT notice 存在且 SHA-256 与上游原文一致；角色只读本阶段资源；记录首轮 prompt 实际 token 数并校验估算预算。
- 上游资源不变量：适配 `tests/test_multi_session.py` 的 fence、section、GPU 护栏、四车道、许可存在性/内容测试。
- 既有 52 个测试与安全不变量全部保持；本版共 60 个测试（新增 8 个迁移/降级用例）。
- `npm run check`、`npm run check:runtime`、真实 tarball 安装与重启验收。
- 真实新 run 验证 coordinator 动态提示、reviewer fresh 子代理盲审、gpu 子代理实验纪律与探索车道口径；不运行真实 GPU。0-GPU 演练证明 EXPLORE_SMALL_N 提示不要求前置 verify，而 N>32 无最新 gate/forward 时 verify 仍拒绝。
- 升级/回滚：升级前备份 storageDomain/run 导出；1.1.0 读取 1.0.0 v1 run/旧 gate/旧 outbox；安装失败时恢复 1.0.0 包与备份并验证旧工具可重新 open；含 `review` 的 run 降级回 1.0.0 必须 fail closed，并加入自动化测试。
- 由全新零先验评委做代码/UX/最终 GO_CLOSEOUT 评审。
