# LLM Research Orchestration for DSH

一个纯 Host 的 DeepSeek Harness 插件 bundle，把当前普通顶层 Session 作为 `lead`，创建并恢复独立的 `reviewer` 与 `gpu` 普通顶层 Session。三者使用相同 cwd；当 lead 有唯一直接 Workspace 成员关系时，角色也必须核验为该 Workspace 的直接成员。

本版适配 **DSH 0.2.2-rc.5**，版本 **1.2.2**（1.2.1 同步上游 v0.13.2 的失败定位探针、跨路线文献检索与自检技能更新；1.2.2 增加 `coordinator` 会话命名与先改名后建评审会话）。它把用户 Antigravity `llm-research` 插件的三会话科研规则迁移到 DSH：角色分工、fresh 零先验盲审、四问签发、复审锁、两轮僵局熔断、User Ruling、四档车道、GPU 四状态、保活/防回收与交接模板。包含 Host 工具与 DSH 右侧栏科研看板 Client tab；不含真实 GPU 执行器、自定义 Session event 或 monkey-patch。

上游来源：`https://github.com/Robin9989Law/llm-research`，revision `623493843eeed568a43cdb65c0037907dafc8dc0`。适配资源在 `docs/antigravity/`，完整 MIT notice 随包分发。

## 角色纪律

- lead 在 `start` 后自动成为 **coordinator**：只负责代码实现或派编码子 agent、任务调度和用户沟通；严禁在本会话评审、盲审、签 gate 或代替 reviewer/gpu 审查/实验。
- `start` 会先把 lead 会话改名为 `coordinator · <项目名>`，再创建 `reviewer · <项目名>` 和 `gpu · <项目名>`；项目名取 cwd basename，控制字符和多余空白会被规范化。
- reviewer 主上下文只派发、汇总、维护 `reviews/*.md` 和签 gate。每个交付物/复审必须新派一个 fresh `subagent` 做盲审；禁止复用旧子会话，禁止用 `subagent_fork` 做盲审，禁止主上下文亲自读码/跑测。
- gpu 主上下文只做 verify（车道需要时）、派发实验子 agent、汇总结果；同步、0-GPU Pre-Sync、冒烟/全量、回拉与核验全部由子 agent 执行。
- 三角色默认简体中文大白话；正式 `.tex` 才切换学术表达。角色指令由动态 system prompt 和 bootstrap 注入；reviewer/gpu 主窗口另有 Agent-scoped tool guard，禁止直接 read/bash/terminal/run_code/workflow（reviewer 还禁止 `subagent_fork`），允许读取包内 `docs/antigravity/**`，子 agent 不受限。它是主窗口工作流约束，不是 GPU 全工具硬隔离。


## 九个工具

| 工具 | 已实现能力 |
| --- | --- |
| `research_orchestration_start` | 在任何 Session 副作用前校验 lead 模型/preset 快照；预分配并持久化角色 id；分阶段执行 create、直接 Workspace 核验/attach、初始模型、rename、bootstrap。重入与 recover 复用 planned id。 |
| `research_orchestration_send` | 按 durable caller 路由 `message`、`review_request`、`handoff`、`ack` 和当前有效 `gate_forward`；已有 `messageId` 只能原样重试。 |
| `research_orchestration_gate` | 仅 reviewer 可签发。持久化单调 revision、payload hash、lead 决策通知及必要 GPU revocation；任何新 revision 撤销旧执行授权。 |
| `research_orchestration_verify` | 仅 gpu 可调用。同时核验最新 GO、accepted forward、目标 requestId+canonical envelope hash、精确 commit/scope 和 run state，返回 `valid`、`invalid` 或 `unknown`。 |
| `research_orchestration_recover` | 有界分页对账 pending/unknown delivery；lead 可续办 start 和整个 outbox；成员只能恢复自己的 outgoing delivery 或自己的 ready 对账。 |
| `research_orchestration_status` | 返回当前 run 的有界角色、门禁、授权和 outbox 元数据，区分 bootstrap accepted、ack accepted 与 ready。 |
| `research_audit` | 运行 vendored 的五个 Python 体检 CLI 之一（dataset/stats/paper/paper card/rebuttal），屏蔽写 macro、记录 Holdout、无 fixture 联网 DOI 等危险参数。 |
| `research_dashboard` | 采集 vendored 科研看板的只读快照与中文摘要（overview/stages/precompute/audits/anomalies）。 |
| `research_library` | 返回六份技能、五个 audit CLI、看板 bridge/assets 与规则文件的绝对路径。 |

工具参数没有 `caller`、`from` 或 `sessionId` 身份覆盖入口。agent-less、subagent、未知 Session 和冲突 mapping 均 fail closed。

### 固定评审四问 q1–q4

非 `HOLD` 的 gate 必须填写 q1–q4，每项最多 2,000 个 Unicode code points；`HOLD` 可省略。四问口径固定，reviewer 应先读取 lead 最新的 `review_request` 或问题消息；若该消息没有额外题目，使用以下默认定义。独立 reviewer 不继承 lead 旧对话，不得虚构缺失材料。

| 字段 | 必须回答的问题 |
| --- | --- |
| `q1` 数据与产物真实性 | 实际输入、数据、代码、产物和结果是否真实存在且相互一致？`GO_PLAN` 适配为前置输入是否齐全、研究问题与产物边界是否清楚；缺失材料必须明确写出。 |
| `q2` 基线执行与参数等价性 | 基线与候选是否实际执行，比较条件、参数和预算是否等价？`GO_PLAN` 适配为计划中的基线是否公平、预算与比较口径是否明确。 |
| `q3` 主张强度与证据对齐 | 结论或主张是否与证据强度一致？明确标注 `EXACT`（证据直接支持原主张）或 `NARROWER`（证据只支持收窄后的主张），并写出具体收窄边界。 |
| `q4` 主动证伪 | 至少提出并实际检查一个可能推翻当前结论的反例或替代解释，给出 `file:line` 原文定位或可核对的 SHA-256；没有可核对证据时明确说明，不能伪造。 |

### 结构化 review 审计

gate 可选 `review` 字段；正式评审应填写，旧调用可省略。缺省时完全从 canonical payload 省略，旧 hash 不变；提供时为 strict object，全部进入 payload hash/envelope，verify 仍只依赖 gate/forward/commit/scope/run state。

- `stage`: `0_PLAN | 1_CODE | 3_SMOKE | 4_CLOSEOUT`
- `lane`: `FAST_LOCAL | EXPLORE_SMALL_N | LIGHT_POST_CHECK | FULL_BLIND_GATE`
- `findings`: 0–20 项有序列表，每项 `id/severity/origin/fileLine/counterexample`
- `userRuling`: 用户原话、锁定 scope、要求披露的主张边界
- `deadlock`: 连续 2 轮 STOP & FIX、冻结、GPU HOLD、分歧/证据/影响边界/收口路径

`review` canonical JSON 总预算 64 KiB；`null`、`{}`、未知字段、非法枚举和超限均拒绝。`review.lane` 是评审/审计分类，不是执行授权；执行权只看 decision+lead forward+gpu verify。

| decision | 允许 stage | 允许 lane |
|---|---|---|
| `GO_PLAN` | `0_PLAN` | `FULL_BLIND_GATE`（全盲口径，不产生执行权） |
| `GO_SMOKE` | `1_CODE`, `3_SMOKE` | `FULL_BLIND_GATE`, `EXPLORE_SMALL_N` |
| `GO_FULL` | `3_SMOKE` | `FULL_BLIND_GATE` |
| `GO_CLOSEOUT` | `4_CLOSEOUT` | 全部四档 |
| `CONDITIONAL` / `STOP & FIX` / `HOLD` | 全部四阶段 | 全部四档 |

正式 gate 应由 reviewer 填写 `review`；只有历史兼容/回放才省略。`userRuling` 只在 lead 逐字转达用户原话并附来源锚点时填写；拿不到逐字原话就省略并在报告写明。`deadlock.findingId` 必须引用 findings 中的项。

### 四档车道

- `FAST_LOCAL`、`LIGHT_POST_CHECK`：本地/0-compute 闭环，不涉及 GPU verify。
- `EXPLORE_SMALL_N`：按用户裁定“探索先测后评”——闲置测试卡、非 Holdout、`N<=32`、隔离目录/种子，免前置 gate；探索数值禁入冻结正文。
- `FULL_BLIND_GATE`：核心架构、防泄露、正式 `N>32` 或正式结论，必须最新 GO_SMOKE/GO_FULL + lead forward + gpu verify valid。
- `N>32` 或形成正式结论必须升级 `FULL_BLIND_GATE`。

## 基本协作顺序

1. 普通顶层 lead Session 先调用 `research_orchestration_start`；start 要求 cwd、完整 provider/model 和非空 preset。
2. reviewer/gpu 按各自 bootstrap 实际调用 `send(kind="ack", inReplyTo=bootstrapMessageId)`；start 接受 bootstrap 不等于 ready。
3. lead 或相应角色调用 `recover`，在角色历史找到对应 send 工具结果，并在 lead 历史找到同 requestId+envelope 后，才产生 `readyAt`。
4. reviewer 使用 `gate` 签发评审决定；lead 只能转发最新 `GO_SMOKE` 或 `GO_FULL`。
5. `FULL_BLIND_GATE` 下，gpu 在任何实验执行前，以 forward 的 `messageId`、`gateId` 和准备执行的 `commitSha`、`scope` 调用 `verify`；只有 `valid` 是授权通过。`EXPLORE_SMALL_N` 按上文免前置 gate，但仍必须由 gpu 子 agent 执行并标为探索性。
6. 重启、崩溃或投递不确定后调用 `recover`，不要把“本轮未看到”当作确定未发送。

普通文本最多 12,000 个 Unicode code points；evidence 最多 20 条、每条最多 2,000。历史读取有页数/事件预算，status 分页有界。

## Durable 与恢复语义

- 单个 `llm_research_orchestration` storageDomain、version 1 run record 保存角色、全部门禁和 outbox。
- delivery 在 prompt 前落库，具有稳定 `requestId` 和 canonical envelope SHA-256。
- `accepted` 只表示 inbox admission，不表示模型已读取、回答或科研任务完成。
- `unknown` 保留投递不确定性；过期 unknown forward 可历史对账，但绝不再次 prompt。
- 普通 delivery 最多使用 498 个槽；第 499/500 槽仅用于原子 `GO_CLOSEOUT` 的必要通知。门禁最多 200 份，199 份时只允许 closeout。
- unknown-state storage 会 quarantine、close/reopen；调用方随后应显式 `recover`，不会原地盲目重试。
- reviewer/gpu 创建时复制同一份 lead 模型、思考强度和 preset 快照。初始模型补写有 durable 历史对账与 live modelSelection/turn boundary 同步围栏，之后独立模型或 preset 选择不会被持续覆盖；不写全局默认模型。

## 完整 Antigravity 能力

`vendor/llm-research/` 逐文件纳入上游 `6234938…` 的科研资产：

- 六份 `SKILL.md`：立题查新、实验红线/统计/图表、Colab GPU 运维、三会话编排、论文写作、模拟审稿返修；
- 五枚零依赖 Python 体检脚本：`audit_paper_card.py`、`audit_dataset.py`、`audit_stats.py`、`audit_paper.py`、`audit_rebuttal.py`；
- 看板数据层：`dashboard/collector.py`、`audit_runner.py`、`server.py`、`bridge.py`、`assets/dashboard.html`；
- 上游 `rules/AGENTS.md`、`global-rules/epistemic-discipline.md`、`plugin.json`、`hooks.json`、`mcp_config.json`；
- 全部第三方 Apache-2.0 / MIT 声明。

`research_audit`、`research_dashboard`、`research_library` 让这些能力可直接从 DSH 调用；详细技能文本通过包内绝对路径按阶段读取。DSH 右侧栏新增「科研看板」tab，内嵌 `/llm-research/dashboard.html` 读取同一份只读快照；`research_dashboard` 仍可在纯文本会话中返回数据与中文摘要。

## 迁移资源

包内 `docs/antigravity/` 提供精简适配文本；`vendor/llm-research/` 提供完整上游技能与脚本：

- `multi-session-research-ops.md`：三角色、六步、四档、复审锁、僵局熔断
- `handoff-templates.md`：评审请求、子代理任务、签发、实验、分歧单、接力
- `gpu-experiment-ops.md`：四状态、指纹隔离、保活、防回收、探索车道
- `research-redlines.md`：立题六准则、实验五原则、对抗审查八铁律
- `epistemic-discipline.md`：先核实再开口、先实测再报完成、三成数据七成白话
- `workspace-layout.md`：科研仓目录与三条科学硬底线
- `licenses/nature-skills-MIT-notices.txt`：上游完整 MIT notice

## NARROWER：明确限制

- 角色纪律由 system prompt + bootstrap + 结构化 gate + reviewer/gpu 主窗口 tool guard 共同构成；guard 只限制主窗口，子 agent 仍有完整工具，不是 GPU 全工具硬隔离。插件无法核实真实 N、Holdout、卡型或子 agent 的实际行为。
- `EXPLORE_SMALL_N` 的免前置 gate 是用户裁定的工作流策略；`N>32`/正式结论仍必须 `FULL_BLIND_GATE`。
- 不是 GPU 全工具硬隔离。guard 只拦 reviewer/gpu 主窗口的已列工具；子 agent、其他普通 Session 和未列入 deny 的工具仍可执行。`verify` 与角色提示构成可审计工作流门禁，不能封锁所有执行路径。
- Session 历史独立不等于文件系统隔离；角色提示中的写入纪律也不是 OS 权限边界。
- envelope 是普通 user-source prompt 文本，不是不可伪造凭证；只有 durable `verify` 结果表示本插件授权核验通过。
- `STOP & FIX`、`HOLD`、revocation 和 closeout 只表示撤销及通知投递，不证明本地 turn、远程 GPU 进程或保活任务已经停止。
- 创建时模型/preset 快照不是持续同步；preset id 相同也不承诺复制 lead 保留的旧 composition revision。
- 本版不执行真实 GPU 任务，不宣称远端执行、资源隔离或科研完成已验收。

## 开发检查

```sh
npm run check:syntax
npm run check:manifest
npm test
npm run check
```

真实 shipped 主入口导入、`defineTool` schema 与 `apply()` 激活检查需要在 DSH 启动环境中运行：

```sh
npm run check:linked-resolution
npm run check:runtime
```

`check:linked-resolution` 在唯一临时目录复制 checkout，只把当前 Host 安装中的三个 DSH API 包和 zod symlink 到副本的 `node_modules`，不使用自定义 loader 动态导入插件；断言包目录与 Host 一致、模块实例相同且 `apply()` 可注册九个工具，然后清理临时目录。普通目录安装直接断言 realpath 与 Host 包目录相同；当前 macOS 的 ASAR 虚拟目录不能被外部文件系统 symlink，因此脚本先把已安装依赖闭包 materialize 到临时 staged Host 根，再断言副本解析到该根且共享 staged 模块实例，并输出 `materialized:true`、`sourceHostInstallDir` 和 `samePhysicalRunningHostInstances:false`。这证明无 loader 的 linked 解析拓扑与 peer/dev 声明，不声称与运行中 Host 是同一物理实例；真实同实例仍由后续 `plugin_manager` 安装验收。`check:runtime` 依次运行 `runtime-fixture.mjs`、linked resolution 和 `runtime-storage-fixture.mjs`；前两项分别用现有 Host loader 和无 loader 验证不同解析路径，真实 storage fixture 使用 Host loader。

这些脚本要求 `DSH_NODE_EXECUTABLE` 和 `DSH_INSTALL_DIR`，并以 `ELECTRON_RUN_AS_NODE=1` 启动安装自带运行时。测试仅使用内存后端和公开 API 适配器，不安装 bundle、不修改 profile、不访问真实 GPU。
