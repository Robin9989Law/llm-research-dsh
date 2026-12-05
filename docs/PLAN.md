# DSH 三独立会话科研编排插件：实施计划 v6（第五轮 STOP & FIX 修订版）

> 2026-12-05 更新：用户裁定 `EXPLORE_SMALL_N` 采用上游“探索先测后评”。本文件第 43 行旧的“删除 N<=32 无门禁探索豁免”已被 `docs/PLAN_ANTIGRAVITY_PORT.md` v3 取代；安全实现仍以后者与当前代码为准。1.1.0 另新增 reviewer/gpu 主窗口 Agent-scoped tool guard（只拦主窗口，不构成 GPU 全工具隔离），本文件第 37、45、194、287 行旧的“无额外工具 guard / GPU 可直调 bash”表述由 `docs/PLAN_ANTIGRAVITY_PORT.md:106` 与当前代码取代。

日期：2026-12-05  
目标安装：DeepSeek Harness Desktop 0.2.2-rc.5  
上游项目：https://github.com/Robin9989Law/llm-research  
前次评审：`reviews/2026-12-05_plan_review_r5.md`，结论 STOP & FIX。  
用户输入：reviewer/gpu 创建时显式复制 lead 当前模型、思考强度与 preset；后续独立选择不得被 start/recover 覆盖。

## 1. 目标、形态与硬约束

交付一个可安装、禁用、移除的独立 Host 插件，实现三个真正独立的普通顶层 Session：

- 当前普通顶层 Session 成为 `lead`（主控 / coordinator）。
- 插件创建 `reviewer`（独立盲审）与 `gpu`（GPU 实验）两个普通顶层 Session。
- 三者 cwd 相同；lead 有直接 Workspace 成员关系时，三者加入同一 Workspace。
- 三者历史独立，不以 subagent/fork 关系冒充顶层会话。
- 插件按真实 caller Session 推导角色，路由消息、登记门禁、核验 GPU 授权并保存投递与恢复元数据。

全程只新增插件：不修改 DSH 源码、`app.asar`、内置 bundle、内部组成、profile 手写文件或升级文件；安装只经 `plugin_manager.install_bundle`。

本插件自身的开发继续按“主会话 coordinator → 每次全新零先验评审子会话 → GO”执行。未获 GO_PLAN 不编码或安装；旧 `lib/protocol.js` 草案整体撤回，不作为实现输入。

## 2. 可证明与不可证明的边界（NARROWER）

### 插件可以强制

- 编排工具从 `exec.agent.session.id` 与 durable mapping 推导 caller 和角色，不信模型传入的 from/sessionId。
- 只有 reviewer 能成功调用门禁签发工具。
- 只有 lead 能把当前有效 GO_SMOKE / GO_FULL 转发给 gpu。
- 新门禁立即使旧 GPU 授权失效；GPU 核验工具只信持久化门禁和投递，不信文本外观。
- prompt、storageDomain、角色映射和门禁均按本计划的持久化顺序执行并留下可恢复记录。

### 插件第一版不能宣称

- **不是 GPU 全工具硬隔离。** GPU Agent 仍可能直接调用 bash、终端、PTC 或其他工具；`verify` 和角色提示构成可审计工作流门禁，但不能封锁所有执行路径。若未来需要硬强制，必须另案设计 GPU scope 的工具 guard 和唯一受控执行入口，不在本版偷偷扩大范围。
- Session 历史独立不等于文件系统隔离；reviews/*.md 的写入边界也只是角色纪律。
- 插件 envelope 是普通 user-source prompt 中的文本，本身不是不可伪造凭证；只有 durable `verify` 结果才表示插件授权核验通过。
- prompt accepted 仅表示 inbox admission，不表示模型已读取、执行、回答或完成。
- STOP/HOLD 只表示撤销已登记并投递通知，不证明本地 turn、远程 GPU 进程或保活任务已经停止。
- reviewer/gpu 在创建时复制 lead 当刻的模型、思考强度与 preset；这是一次性快照，之后任一会话独立切换配置，不做持续同步。
- 第一版不运行真实 GPU 任务，因此只验收路由、鉴权、持久化、恢复和历史闭环，不验收远端执行或资源隔离。

第一版删除 `N<=32` 无门禁探索豁免：凡角色提示中的 GPU/实验执行，均要求先通过 `research_orchestration_verify`；但此要求仍按上一节披露为工作流约束，而非全工具安全边界。

## 3. 只使用已核实的扩展接口

- `sessionController.create({ sessionId, agentPreset, cwd } | { sessionId, agentPreset, workspaceId })`：使用插件预先生成并已持久化的角色 sessionId 与 lead 当前 preset；返回实际 id/preset 必须核对。
- `rename({ sessionId, title })`：设置角色标题；可能恢复冷 Agent。
- `prompt({ requestId, sessionId, mode, content }, signal)`：queue/steer 投递；稳定 requestId 由 Host 去重。
- `state({ sessionId }, signal)`：被动运行状态，不恢复冷 Agent。
- `wait({ sessionId, timeoutMs, afterSeq, maxMessages }, signal)`：只作 quiescence 辅助，不作单条消息完成证明。
- `list({}, signal)`：核对实际 Session header/cwd/origin/parent 线索。
- `events({ address: { kind:'session', sessionId }, ... }, signal)`：冷安全历史读取，按 requestId/messageId/工具结果对账；必要时有界向后翻页。
- `follow`：需要时核对 opening header 的 origin/parentSession/isSeeded；保持被动，不激活冷 Session。
- `ctx.tools.register(defineTool(...))`：注册模型工具，不缺省声明并发安全。
- `ctx.systemPrompt.section(...)`：简短工具发现说明，不替代角色 durable prompt。
- `ctx.storageDomain.open(...)`：插件聚合记录；不新增 Session event type。
- `ctx.workspaceRegistry.list()` 与实体的 `sessionIds/path`：按 lead 直接成员关系确定 Workspace，不按 cwd 猜。
- 目标 Workspace 实体的 `attachSession(sessionId)`：在 create 后/attach 前中断时，以同一 planned id 幂等补 attach；禁止用再次 create 探测。
- `sessionController.resolveAgent(sessionId)` 与返回 Agent 的 `model.current()/select(...)`：读取有效路由并仅在角色初始模型应用阶段复制 lead 快照，避免 `sessionController.selectModel` 后台保存全局默认模型的副作用。
- `agentPresets.presetForSession(session)`：读取含后续 preset selection 的当前 recorded preset，不只读创建 header。
- `ctx.sessionProjections.register(modelSelectionProjectionDefinition)`：只注册当前安装 `@deepseek-ai/dsh-agent` 主入口明确导出的 modelSelection definition，保留 await 后取得的 handle；在初始模型应用的实际写入点，以 `handle.stateOf(targetAgent.session)` 同步读取 live `pending/lastUsed`。该共享 key 读取会推进到 Session 当前 committed cursor，不是固定历史 cut。
- `ctx.agents.turnBoundaryOf(targetAgent.session)`：在同一最终同步片段读取 live turn/step boundary。`turnBoundaryProjectionDefinition` 没有从 dsh-agent 主入口作运行时导出，禁止从主入口导入它，也禁止深度导入 DSH 内部源码来绕过公开服务。不得用固定历史 cut、已废弃的 `sessionProjections.stateOf(session, key)` 或新调 `Session.snapshotEvents` 代替上述最终围栏。

插件 `inject` 至少声明 `tools/systemPrompt/sessionController/storageDomain/workspaceRegistry/agentPresets/sessionProjections/agents`。storage open 与 modelSelection projection 注册未完成前工具不可执行；激活失败 fail closed。直接导入的 zod 与 `@deepseek-ai/dsh-agent` 在插件 manifest 声明运行时依赖（当前基线分别为 4.6.6、0.2.2-rc.5）；DSH shipped packages 按 bundle 规则解析。

## 4. 工具面（六个）

1. `research_orchestration_start`：创建或恢复当前 lead 的三角色 run。
2. `research_orchestration_send`：新消息发送，或按已有 messageId 重试同一 outbox 项。
3. `research_orchestration_gate`：reviewer 签发门禁，支持同 gateId 幂等重试。
4. `research_orchestration_verify`：gpu 核验 messageId + gateId + commit + scope 是否仍构成有效授权。
5. `research_orchestration_recover`：对账 pending/unknown outbox、恢复 start、核验角色 ack/ready。
6. `research_orchestration_status`：只读角色、run、当前授权、outbox、最近门禁与投递。

agent-less、origin=subagent、未知 Session、同 Session 多个 active run 冲突均 fail closed。身份只来自 `exec.agent` 和 durable mapping。工具不接受可覆盖 caller/from 的参数。

recover 权限：只有 lead 可续办 start 和恢复整个 run 的 outbox；reviewer/gpu 只能重试自己作为 from 的 delivery，或执行针对自己 ack 的 ready 对账。status 对三成员公开同一 run 的有界编排元数据，不开放其他 run。send/gate/verify/recover 的结果显式携带 messageId/requestId/inReplyTo/gateId/revision，供后续双侧事件关联，不能从自由文本猜测。

新 send/gate/verify 原则上只在 active 运行态允许。starting 仅允许 lead start/recover、成员 status，以及 reviewer/gpu 针对本角色 bootstrapMessageId 的受限 ack（inReplyTo 必须精确匹配，其他 kind 拒绝）；这样角色即使立即回执也不会被初始化竞态挡住。degraded/closed 不允许新授权，closed 的 recover 仅限历史对账、ready 对账以及不含执行权的 gate_decision/revocation 通知，绝不再投递 gate_forward。

## 5. start：可恢复创建与 Workspace 规则

### 5.1 身份与互斥

- lead 必须是有 cwd 的普通顶层 Session。
- 同一 lead 同时最多一个 starting/active/degraded run；closed run 不影响下一项目。
- 插件以 lead sessionId 持有进程内互斥锁，串行化完整 start/recover；所有 run 更新再经 storageDomain 单写链。
- caller 已作为 reviewer/gpu 属于其他活动 run 时拒绝成为 lead。

### 5.2 Workspace

以 `workspaceRegistry.list()` 中 `workspace.sessionIds.includes(leadId)` 查直接成员：

- 0 个：后续 `create({ sessionId, cwd })`，不虚构 Workspace。
- 1 个：规范化 realpath 后必须等于 lead cwd，再 `create({ sessionId, workspaceId })`。
- 多个或路径不一致：失败且不创建角色，返回精确冲突，不任取第一项。

### 5.3 消除孤儿窗口的创建顺序

1. 先读取并完整校验 lead 模型/preset 快照；provider/model 必须非空，preset 必须是非空 string。任一项缺失或为 null 时，在 create、run intent 等一切副作用前失败，明确报告本版不支持 preset-free lead，不得省略 agentPreset 让 Host 套用默认 preset。校验通过后才持久化 `status:'starting'` 的 run intent，包括该快照。
2. intent 中预先生成并保存 reviewer/gpu 的 `session-${randomUUID()}`、角色阶段 `planned` 与 runId；后续所有重试只使用这些 id。
3. 每个角色先通过 list/events/follow 检查 planned id 是否已存在。只有证明它不存在，才以该 id 调 create；存在性无法判定时进入 degraded，不用 create 探测。
4. planned id 已存在时，分别核验实际 id、cwd、origin/parent/isSeeded、目标 Workspace 直接成员和本 run 可恢复阶段。已有 turn、seed/parent/subagent、cwd/Workspace 不匹配或无法证明为本插件预分配角色时 fail closed，不改名、不注入 bootstrap、不另建。
5. 将 `planned → created → attached → model-applied → renamed → bootstrap-pending → ...` 分阶段持久化。lead 有 Workspace 而 planned id 已 created 未 attached 时，只对同 id 调目标 `workspace.attachSession(S)`，再重新读取 `W.sessionIds.includes(S)`；失败则 degraded。**任何恢复路径都不得再次 create 来补 attach 或探测状态。**
6. create 返回不同 id、目标身份冲突、attach 失败或无法安全认领时，记录 degraded 和实际 id/错误，停止自动再建，返回人工处理信息。返回不同 id 本身可能已产生新 Session，必须如实记录，不能当作无副作用。
7. create/attach/model/rename/bootstrap 任一步失败都保留 planned id 与阶段，recover 从该阶段继续，不另起一套角色；active 前必须证明所需 Workspace 直接成员关系已经成立。

这改变了 v1“省略 sessionId”的调用设计，但仍创建普通顶层 Session；真实验收必须证明 origin/parentSession/isSeeded，而不能只看 id。

planned-existing 按持久化阶段机械处理，不要求 created-unattached 提前满足 attached 条件：

| durable 阶段与实际证据 | 恢复动作 |
|---|---|
| planned + id 已存在但归属无法证明 | degraded，不 create、不改名 |
| created + 普通身份/cwd 符合 + 尚未 attach | 同 id attach，再核验直接成员 |
| created + 已 attach | 不 create，核验后推进 |
| 任意阶段已有无法解释的 turn、seed/parent/subagent、cwd/Workspace/preset 不符 | 不动目标 Session，不额外 mint，degraded |

### 5.4 状态

- `starting`：角色或 bootstrap 尚未完成，可由 lead start/recover 继续。
- `active`：三角色记录完整；不代表角色已经 ready。
- `degraded`：出现身份、attach、存储或部分创建不确定性；仅 status/recover 和明确安全操作可用，禁止盲目新建或新授权。
- `closed`：GO_CLOSEOUT 后关闭；只允许 status、受限 recover 历史对账和非授权通知，不允许新 send/gate/verify 或 gate_forward 续投。

### 5.5 与 lead 一致的模型/preset 快照

- start 在 lead 互斥锁内直接以 `leadAgent.model.current()` 读取完整有效 provider/model/reasoningEffort；该 API 会覆盖 pending/lastUsed/options 的真实顺序，不能自行简化成只读 options。缺完整 provider/model 时 fail closed。
- 当前 preset 用 `agentPresets.presetForSession(leadAgent.session)` 或等价 projection 读取，包含 blank 阶段之后的 preset selection，不只读创建 header。provider/model/preset 全部通过第 5.3 节的非空校验后，才允许持久化 run intent 或产生其他副作用。
- reviewer/gpu create 显式传该 agentPreset；初始模型应用阶段通过窄化后的 `resolveAgent` 结果取得目标 Agent，再 `agent.model.select` 写入同一份快照。直接 select 只追加目标 Session 的 model/selection，不调用会后台保存全局默认选择的 `sessionController.selectModel`。
- 每个角色记录 modelAppliedAt 与初始模型证据 seq。两角色使用同一份创建时快照；lead 之后切换模型/preset 不持续同步。preset id 一致不承诺复制 lead 已保留的旧 composition revision。
- **model/selection 与 run modelAppliedAt 不是同一事务。** start/recover 在任何补做 select 前，先读取目标 Session 的有界 durable 模型选择历史，而不是只看 run 阶段：
  1. 已有初始 M，说明 select 实际已 durable，只补 modelAppliedAt/证据 seq，不再写 M；初始 M 之后又有独立选择 N 时保留 N，绝不回写 M；
  2. 没有 M 却存在无法解释的其他选择、已有无法解释的 turn，或历史无法有界判定，进入 degraded，不覆盖独立选择，也不伪称创建时复制成功；
  3. 只有固定历史 cut 内无任何 recorded selection 且没有无法解释的 turn，才成为“可能补写 M”的候选；旧 cut 本身绝不是实际写入时的充分条件。
- **所有候选补写路径（初次 start 与 recover）必须有实际写入点的同步最终围栏。** 在 `resolveAgent` 取得 live Agent 后、实际 `agent.model.select(M)` 前，于同一个 Host JavaScript 同步执行片段内依次完成：
  1. 用已注册的 modelSelection handle 同步读取目标 Session 当前 live projection，直接要求 `pending === null && lastUsed === null`；不能用 `model.current()` 代替，因为无 recorded selection 时它会回退到 Agent options。用公开同步 `ctx.agents.turnBoundaryOf(targetAgent.session)` 要求 `lastTurn === 0`，且 openTurnStartSeq、lastStepStartSeq、lastStepBoundary 均为 null；
  2. 若历史尚未证明初始 M，而最终围栏看到任何 pending/lastUsed 选择或 turn/step boundary，则不得写 M，保留现场并进入 degraded；即使 live 选择恰好等于 M，也不能在 durable 历史未证明时伪称初始应用成功，只能重新有界对账，仍无法证明则 degraded；
  3. 仅当上述 live 状态仍全部为空时，才在同一同步片段立即调用 `agent.model.select(M)`。最终检查与 select 之间不得存在 `await`、异步 I/O、事件订阅等待或任何会让出 Host 执行权的步骤；select 抛错则保留错误并进入 degraded，不写 modelAppliedAt。
- 此围栏利用 Host 单线程同步语义，阻止“固定空 cut 读取尚未返回时用户选择 N，continuation 随后按旧页写 M”的覆盖：continuation 的最终 live 检查会看到 N 并拒绝写入。它不阻止 M 成功写入之后用户再独立选择 N，也不要求 GUI/其他 Host 调用者获取插件锁；之后的 N 按上述 durable 历史规则保留。
- preset recover 不持续重设 preset。若初始 header/事件证明创建时快照 M 已应用，之后当前 preset N 属于独立选择，则保留 N；若当前不符且无法证明初始 M 曾应用，进入 degraded，不回滚、不伪造成功。
- 现有评审子 agent 仍按 DSH spawn 默认继承创建时主会话配置，无需修改 profile。

## 6. 消息类型与服务层合法组合

| kind | 允许的 from → to | gate payload | 执行权 | 产生方式 |
|---|---|---|---|---|
| `message` | 任意角色 → 同 run 另一角色 | 禁止 | 无 | send |
| `review_request` | lead → reviewer | 禁止 | 无 | send |
| `handoff` | 任意角色 → 同 run 另一角色 | 禁止 | 无 | send |
| `ack` | reviewer/gpu → lead | 禁止；必须有 inReplyTo | 无 | send |
| `gate_forward` | lead → gpu | 当前有效 GO_SMOKE/GO_FULL，插件读取 | 仅可进一步 verify | send |
| `gate_decision` | reviewer → lead | 新门禁快照 | 不直接授权 GPU | 内部 outbox |
| `revocation` | reviewer → gpu | 被撤销/取代的门禁信息 | 撤销，不授权 | 内部 outbox，steer |

普通 message/handoff 文本即使伪造 gate JSON 也没有授权效力。service 在持久化前校验 kind/from/to/gate/inReplyTo 组合；protocol 纯函数不承担鉴权。未知 role 显式抛错，不默认成 lead。

revocation 使用 steer；其他任务型投递默认 queue。steer 仍只表示下一 step 输入，不证明远程任务已停。

## 7. 门禁 revision、撤销与转发

每个 run 保存单调 `revision`，每个 gate 保存不可变 `revision/gateId/payloadHash`。

- reviewer 每次新签发使 revision +1。
- **只有最新 revision 且 decision 为 GO_SMOKE 或 GO_FULL 的 gate 才可能产生 GPU 授权。**
- 任意后续门禁（包括 GO_PLAN、CONDITIONAL、GO_CLOSEOUT、STOP & FIX、HOLD，或另一份 GO）都使此前 GPU 授权失效。
- GO_PLAN / GO_CLOSEOUT / CONDITIONAL / STOP & FIX / HOLD 永远不能 gate_forward。
- GO_SMOKE 只允许其 scope 内冒烟；GO_FULL 只允许其 scope 内全量；二者必须绑定完整 40/64 位 hex commit SHA。
- 所有签发要求 scope、summary、至少一条 evidence；非 HOLD 要求 Q1–Q4。CONDITIONAL 不产生执行权。
- 同 gateId + 同 payload 重试返回原门禁并续传通知；同 gateId + 异 payload 拒绝。
- GO_CLOSEOUT 撤销所有授权并将 run 置为 closed。

每个 gate 与其自动 `gate_decision` / 必要 `revocation` pending outbox 在同一个 run record update 中落库。除 lead 通知外，只要新 gate 取代既有执行授权，或 decision 为 STOP & FIX/HOLD，就向 gpu 写 revocation outbox。新 GO 不直接通知 GPU 执行，仍须 lead 显式 gate_forward。

同一 revision 更新还要使所有尚未 accepted 的旧 `gate_forward` 标记 `supersededAt`：pending 直接转为 terminal superseded；unknown 保留投递不确定性但标记授权已撤销，之后只允许历史对账，不得再次 prompt。已 accepted 的旧 forward 也记录 supersededAt 供 verify 拒绝，不伪改它已经入箱的事实。

gate 签发、gate_forward 首发/重试、verify 与 recover 共用同一 per-run 授权互斥锁，覆盖“重新读取 latest revision/run state → 检查 → prompt admission → 更新 outbox”的完整区间。因而若新 revision 先落库，旧 forward 绝不会再 admission；若旧 forward 先完成 admission，则后续 revision 落库并投递 revocation。此线性化不扩张为远程任务已停止的保证。

## 8. GPU durable verify

`research_orchestration_verify` 只接受当前 run 的 gpu caller，参数为 `messageId/gateId/commitSha/scope`。必须同时满足：

1. gate 存在且为 run 最新 revision，decision 是 GO_SMOKE/GO_FULL。
2. gate 的 commit/scope 与调用参数精确一致。
3. messageId 对应 durable outbox：from=lead、to=当前 gpu、kind=gate_forward、gateId 相同、状态 accepted。
4. 在 gpu 目标历史中找到同一 requestId，且 envelope 哈希与持久化内容一致；有界翻页仍无法判定时返回 `unknown`，不返回 valid。
5. run 非 closed/degraded，门禁未被后续 revision 撤销。

返回 `valid | invalid | unknown` 及原因、revision、gateId、messageId；不返回永久 token。之后任何新门禁都会使再次 verify 失败。手工 envelope、普通 message、重放旧 messageId、旧 commit/scope 均不能通过。

本工具只提供可审计授权判断；GPU 角色提示要求所有实验执行前先调用它。没有额外工具 guard 时，不把该提示包装成技术硬强制。

## 9. Durable outbox、幂等与历史对账

每条 delivery 在 prompt 前先持久化：

- messageId、稳定 requestId、runId、from/to sessionId 与 role、kind；
- 原始有界文本、可选 gateId/inReplyTo、canonical envelope SHA-256；
- `deliveryState=pending|accepted|unknown|superseded`、`createdAt`、目标 mode；另以 `authorizationState=current|superseded` / supersededAt 表示授权续投是否终止。unknown+superseded 因此能同时表示“是否入箱不确定”和“绝不再 prompt”，不混成一种状态。

随后：

- prompt 返回 accepted，或历史对账同时找到目标 Session、requestId、预期消息类型与 canonical envelope hash 后，才标 `accepted/acceptedAt`。只有 requestId 而内容不一致时进入 degraded，不能认领。
- prompt 已尝试但结果不确定、进程崩溃或 accepted 后元数据写失败，标/保留 `unknown`，不能一律当未发送。
- recover 先按 requestId + envelope hash 有界读取目标历史；找到则对账 accepted。预算耗尽且 hasMore 仍未排除时保留 unknown，不把“本轮未看到”写成确定未发送。
- **每一次首次 prompt、messageId 重试和 recover 重试之前，都在 per-run 授权锁内重新检查 delivery 的 gateId/revision 与当前 run 状态。** gate_forward 只有仍为最新 revision、decision 为 GO_SMOKE/GO_FULL、run active 且未 superseded 时才可 prompt；否则 terminal superseded，不再进入 gpu inbox。closed run 同样禁止其续投。
- 对已 superseded 的 unknown gate_forward 只做历史对账，不再 prompt。revocation/gate_decision 属非授权通知，可按自身 revision 内容续传；其文本明确所指 revision，不能冒充当前执行授权。
- 只有在目标历史有界排除 requestId 且 delivery 仍具备当前授权时，才用相同目标、requestId 和原始 envelope 重试。Host 对同 requestId 去重，但 Host 去重不能代替插件的 revision 与内容检查。
- send 传已有 messageId 时只允许重试该调用者可见的同 run outbox，不允许修改目标/kind/text/gate；过期 gate_forward 返回 superseded，不 prompt。
- gate 持久化成功但通知失败时返回 `gatePersisted:true` 和各 delivery 状态；recover 续传，不重复签发。
- unknown-state 后 storage 读写必须停止并执行 close/reopen，不能在 quarantine 中原地盲目重试。

accepted 永远不写成 completed；远程停止、模型回答和科研任务完成均需另外证据。

## 10. bootstrap、ack 与 ready 分离

角色记录分别保存：

- `bootstrapAcceptedAt`：初始 prompt 已被目标 inbox 接受。
- `ackMessageId/ackAcceptedAt`：角色实际调用 send(kind=ack, inReplyTo=bootstrapMessageId) 且 lead inbox 接受。
- `readyAt`：recover 已在角色历史看到对应 send 工具结果，并在 lead 历史看到同 requestId，完成双侧关联后才写入。

start/accepted 本身不设置 ready。wait 返回 idle 也不单独设置 ready。status 展示各时间戳，避免把“已投递”包装成“已就位”。

## 11. storageDomain 生命周期与保留不变量

- 单个 runs 聚合表避免跨表事务；record 使用 zod schema、显式 version 与兼容策略。
- effect-owned async close；所有 storage 操作经生命周期锁串行。初始 already-open 不抢其他 owner 的 handle，激活 fail closed。
- unknown-state 进入 quarantine：停止读写、close、重新 open，再对账 pending/unknown outbox；重开期间工具 fail closed。
- 不原地 mutate 存储对象，所有更新用 put/update。
- 文本最多 12,000 Unicode code points；evidence 最多 20 条、每条 2,000；分页对账有明确页数/事件上限。
- gates 全部保留；最多 200 份，已有 199 份时仅允许最后一份 GO_CLOSEOUT，不删除撤销依据；closeout 后开新 run。
- deliveries 总硬上限 500 条，其中普通 send/gate_forward/gate/ack 及其自动通知最多使用 498 条；每次准入都把自己本次全部必要 outbox 计入，并始终保留第 499、500 两个 closeout 专用槽。普通元数据只淘汰最老 accepted 且非 gate_forward/gate_decision/revocation/ack 的记录。
- **容量判定、必要淘汰、run 状态复查与本次全部 outbox 追加必须位于同一个 run record `storageDomain.update` 的同步纯 transform 内。** 不得先在 update 外读取旧计数或 active 状态再分别写入；两个并发普通操作因此只能在单写链中分别基于前一提交结果准入。普通 send 仅允许 active，或 starting 中符合第 4 节本角色 bootstrap ack 例外；若 closeout 先提交，后排队的 send transform 必须拒绝，不能凭 update 外的 active 预准入迟到入库。recover 只更新已有 delivery，不新分配记录，也不通过删除受保护记录释放空间。
- GO_CLOSEOUT 是唯一能使用两个保留槽的操作；其 gate_decision 与可能需要的 gpu revocation 必须与新 revision、run closed、旧 forward superseded 在同一个 run update 落库，最多两条，绝不允许普通操作借用。由此即使 498 条全为受保护记录，closeout 仍能撤销旧 GO 并关闭 run。
- pending/unknown、所有 gate 相关投递、当前授权和最新撤销永不淘汰；普通容量不足时拒绝新消息并提示 recover，不破坏安全不变量。recover 不会通过删除受保护记录释放空间；普通槽满时唯一安全退出是 reviewer closeout 后新建 run，两个专用槽保证该退出可达。
- 被裁普通消息全文仍可从 Session 历史获得；status 不承诺恢复已裁元数据。

## 12. 测试与真实验收矩阵

### 12.1 纯 Node / domain 测试

1. start 预分配 id、并发互斥、重入不双建；create/rename/attach/model/bootstrap/run update 各阶段失败可恢复或明确 degraded。
2. Workspace 0/1/多匹配、路径不一致、返回不同 sessionId、计划 id 已存在等分支；精确注入 create 后/attach 前崩溃、attach durable 后响应前崩溃、attach 明确失败、planned id 已有 turn，断言不再次 create、不额外 mint，active 前直接成员关系成立。
3. 三角色普通顶层身份、同 cwd、同一直接 Workspace；不继承 lead 历史。
4. agent-less/subagent/未知/冲突 mapping 全拒绝；from/sessionId/gate 内容参数伪造无效。
5. lead/gpu 不能签 gate；reviewer→gpu/gpu→lead 不能 gate_forward；所有 kind 合法组合逐项覆盖。
6. 缺 evidence/Q1–Q4/commit、非法 hex、scope/commit 不匹配均拒绝。
7. GO_PLAN/GO_CLOSEOUT/CONDITIONAL/STOP/HOLD 不能转发；任何后续 revision 使旧 GO verify/forward 失败；GO_PLAN 不解除 GPU block。
8. 覆盖 `pending GO → STOP/HOLD/GO_PLAN/新 GO/closeout → recover`、`unknown GO → 后续 revision → 同 messageId 重试` 及 gate/forward 并发线性化；过期 forward terminal superseded，revocation 仍可续传。
9. 手工 envelope、普通 message 内嵌 gate、重放旧 messageId 均不能 verify；所有 outbox 对账同时要求 requestId + envelope hash，翻页未穷尽保持 unknown。
10. prompt 前崩溃、accepted 后落库前崩溃、返回前崩溃均以同 requestId 安全重试；同键异 payload 拒绝。
11. gate 已落库而 lead/gpu 通知分别失败时可续传，不重复签发。
12. unknown-state、already-open、卸载/重载与存储重开；pending、当前授权、最新撤销不被淘汰。
13. bootstrapAccepted/ackAccepted/ready 不可混用；starting 中角色可立即回执自己的 bootstrap，agent-less 和 idle-wait 不产生 ready。
14. 两角色创建时收到同一 lead 模型/reasoning/preset 快照；覆盖 lead lastUsed 与全局 default 不同、lead blank 阶段改 preset、角色创建后独立改 preset；provider/model 缺失或 preset=null 时，在 intent/create 等一切副作用前拒绝。
15. 精确注入“Session model/selection(M) 已 durable、run modelAppliedAt 未 durable”，再注入独立选择 N，断言 recover 不写 M；无 M 的异常选择/turn 进入 degraded；全过程不写全局默认模型。
16. 对 start 与 recover 分别做可控并发测试：让 events 在固定空 cut 上延迟返回，在恢复 continuation 执行前追加独立选择 N，再释放读取；最终同步围栏必须拒绝追加 M、保留 N 并进入 degraded。另覆盖读取期间开始新 turn/step、live 选择已存在但 durable 初始 M 无法证明、最终检查与 select 间无 await，以及 M 已 durable 后 N 的保留；全过程不写全局默认模型。补共享 key/lazy current-cut 激活测试：内建 modelSelection owner 已注册且目标 cell 未物化或停在旧 watermark 时，插件重复注册同一定义仍成功，第一次 handle.stateOf 与 agents.turnBoundaryOf 都折到当前 cursor，并覆盖 cold resume。
17. 在 498 条全受保护 delivery、当前 GO 存在、旧 forward pending/unknown 时，closeout 的两条必要通知、run closed、旧授权撤销能原子落库；通知失败后 recover 可续传，普通操作不能使用保留槽。另以并发 send/gate/closeout 验证容量判定、淘汰、run 状态复查和全部 outbox 追加均在同一 run update transform 内：普通操作不得偷占第 499/500 槽；`send 预读 active → closeout 先提交 → send transform 后执行` 必须拒绝。
18. JavaScript syntax、manifest、exports、locale、icon、依赖与实际打包文件检查；真实从包主入口导入并激活，证明只引用实际存在的 modelSelectionProjectionDefinition，且通过公开 agents 服务读取 turnBoundary。

### 12.2 真实 Desktop 验收

仅在 GO_PLAN、单测和代码评审通过后，经 plugin_manager 安装：

- 保存 applied/activation 结果和 Host row；禁用后工具消失，启用后状态恢复。
- 在明确标记的验收主控中创建角色；三 id 不同，reviewer/gpu `origin!=='subagent'`、parent absent、`isSeeded===false`、cwd 一致，Workspace 直接成员一致，创建时模型/reasoning/preset 与 lead 快照一致。
- reviewer/gpu 历史不含 lead 旧对话，只有各自 bootstrap 与后续本 Session 事件。
- 用发送方 tool result、接收方 requestId、messageId 和事件 seq 串联消息；不只依赖 accepted 或 wait idle。
- reviewer/gpu 实际 send ack 后经 recover 才 ready。
- reviewer 签发测试 GO_PLAN，lead 收到；它不能转发为 GPU 执行授权。
- 用最小消息验证 reviewer → lead → gpu 和回执，不运行真实 GPU 任务。
- 实测 stale gate、伪造 envelope、普通 message、错误 commit/scope、agent-less 等负例。
- 重启后恢复角色、outbox 和当前 revision；pending 可续传，旧 GO 不可复用。
- 恢复测试造成的标题等临时状态，不删除历史或用户现有 Session。

## 13. 开发门禁与非目标

1. 本 v6 计划由第六名全新 `subagent` 评审，不 fork、不复用前五轮 reviewer。
2. 获 GO_PLAN 后由编码子会话实现；coordinator 审查最终 diff 并运行测试。
3. 每个实现交付物和每轮整改均由新的零先验 reviewer 子会话评审；不读取旧结论形成先验，复审只提供必要阻断项。
4. 真实能力、文档和限制核验后，由新的 reviewer 取得 GO_CLOSEOUT。

本阶段不做右侧栏看板、不移植全部技能/审计脚本、不实现任意 Session 全局总线、不增加自定义 Session 事件、不 monkey-patch、不增加 GPU 执行 guard 或真实 GPU 执行器。当前适配基线为 0.2.2-rc.5。
