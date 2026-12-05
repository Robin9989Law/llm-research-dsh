# 真实 Desktop 安装验收记录

日期：2026-12-05  
目标：DeepSeek Harness Desktop 0.2.2-rc.5（macOS，ASAR 安装）  
插件：`@local/llm-research-orchestration@1.0.0`（历史闭环）→ `1.1.0`（角色/门禁迁移）→ `1.2.0`（全能力+看板）

## 安装与激活

- 首次通过 `plugin_manager.install_bundle` 安装本地目录；pnpm 以 `link:` 接入，但未为 linked target 安装 `zod`，激活失败。
- 未手改 profile 或 DSH。改用 `npm pack` 生成 16 文件发布包，再经 `plugin_manager` 移除失败 link、安装 tarball。
- tarball 安装后 HMR 仍缓存首次 link 的源码路径；重启 Desktop 后插件行 `include:llm-research-orchestration` 为 `enabled:true, fiberPhase:active`。
- 安装目录中的 `package.json`、patch、入口、核心 lib、locale、icon、README 与已评审源码逐文件 SHA-256 一致。
- 当前 ASAR 环境不能从外部文件系统 symlink 到 `app.asar` 内部；无 loader linked 测试因此使用临时物化 Host 根，并明确输出 `samePhysicalRunningHostInstances:false`。真实重启后的激活表明 Host peer resolution 能从安装解析三个 DSH API 包。

## 真实三会话闭环

- `runId`: `run-8f09dfc3-f9e3-4bfc-a0c3-febe8b92752c`
- `leadSessionId`: `session-4b3b63a8-9ddf-4d0a-9d02-0aa50d69ae77`
- `reviewerSessionId`: `session-ea8c634b-a406-4e25-bba2-ee1168019279`
- `gpuSessionId`: `session-0be8838f-ae60-4884-96ee-d741bcfdd496`
- `workspaceId`: `fc87484b-eda1-47ff-9708-746fec5a4ef4`
- 创建快照：`magpie / workbuddy-ai/step-5 / high`，preset `cordis`。
- reviewer 与 gpu 的 `session_trace` 均为 root Session，无祖先、无后代；插件 start/recover 自身已核验 ordinary/unseeded/top-level 身份、cwd、preset 与目标 Workspace 直接成员。
- reviewer/gpu bootstrap 均 accepted；双方实际调用 ack 后，reviewer 自身 recover 建立 reviewer ready，lead 后续 recover 复核并建立 gpu ready：
  - reviewer `readyAt=2026-12-05T09:48:36.589Z`
  - gpu `readyAt=2026-12-05T09:48:39.618Z`

## 门禁与授权链路

- reviewer 签发 revision 1 `GO_PLAN`：`gate-dd759018-6636-42d9-a73b-db7547d07540`。
- lead 尝试转发该 `GO_PLAN` 被拒绝：`Only the latest GO_SMOKE/GO_FULL gate can be forwarded`。
- reviewer 签发 revision 2 验收用 `GO_SMOKE`：`gate-11856faa-481b-4245-a520-0ca816e4d1fa`，scope 仅验证授权链路，不执行 GPU。
- lead forward：`msg-682230bd-6203-4e2c-8038-ef6c8e9a32d8`，状态 accepted/current。
- GPU 实际调用 verify，工具结果 `result=valid, valid=true, revision=2`，requestId 与 envelope hash 匹配，目标历史 evidenceSeq=24。
- reviewer 签发 revision 3 `HOLD`：`gate-a6eccce5-9f97-4661-aabb-0c44565ed39a`；旧 forward 转为 `accepted + authorizationState=superseded`，并生成 GPU revocation。
- GPU 对旧 messageId 再次调用 verify，工具结果 `result=invalid, valid=false, revision=3, reason="Gate is absent, superseded, or non-executable"`（GPU session seq 67）。
- 为补齐负例，reviewer 签发 revision 4 `GO_SMOKE`（`gate-c10c6b6e-95e9-4664-bb99-68ec6ce8bf72`），lead forward `msg-59ddbf4d-a210-4789-8484-7cbb91016fad`。GPU 实测：正确参数 valid（seq 87）；错误 commit（seq 93/128）与错误 scope（seq 95/138）均 invalid；普通 handoff messageId（seq 148）与伪造 messageId（seq 99）均 invalid。
- 禁用 bundle 后插件行从 Host inventory 消失；重新启用返回 `application:"applied"`。再次 status 保留同一 run、revision 3、三个 Session、ready 时间戳和全部 gate/outbox。
- 完成 revision 4 负例后再次重启 Desktop。重启后插件行仍为 `enabled:true, fiberPhase:active`；status 与 recover 均恢复同一 `runId`、`revision=4`、三个 Session、双方原 `readyAt`、4 份 gate 和 34 条 delivery，`currentAuthorization` 指向 revision 4。该次重启发生在 run 创建与全部负例之后，构成真实磁盘 backend 跨进程持久化证据。
- 真实 agent-less 负例：临时 Host probe bundle 通过 `ctx.tools.execute` 在不传 Agent 的情况下调用 `research_orchestration_status`，返回 `isError:true`：`Orchestration tools require an agent-bound ordinary top-level Session`。probe 已移除。
- 真实 subagent 负例：全新子会话调用 `research_orchestration_status`，返回 `Subagent, fork-seeded, and parented Sessions cannot use orchestration tools`。

## 自动化与资源核验

- `npm run check`：24 个 JS 模块语法通过；manifest/16 文件打包通过；52/52 domain 测试通过。
- `npm run check:runtime`：真实主入口/六工具 fixture、无 loader linked resolution、真实 DomainFacility/RunStore storage fixture 三阶段通过。
- 真实 storage fixture：有效 run round-trip 保留 mapping；五类超长输入在 intent 前拒绝；无效写不达 medium；损坏 run 重开为 `invalid-record`，角色/projection 创建均为 0，且无 backup。

## 最终收口

- 全新零先验评审 `reviews/2026-12-05_closeout_review_r2.md` 签发 **GO_CLOSEOUT**：原跨重启与真实负例两项 P1 均关闭，未发现新的 P0/P1。
- 剩余非阻断限制：真实 >100 事件分页、pending 跨重启续传、重启后再次 verify 旧 GO 未分别实测；视觉仍未验证；真实 GPU、远程停止、资源隔离、全工具 guard 为非目标。
- 插件内 reviewer 签发 revision 5 `GO_CLOSEOUT`（`gate-5df8d086-0cf3-4496-a947-ff7960832925`）。最终 status 为 `status=closed`、`revision=5`、`currentAuthorization=null`；revision 4 forward 转为 `accepted + authorizationState=superseded`，closeout 的 lead decision 与 GPU revocation 均 accepted，历史 gate/outbox/ready 完整保留。

## 1.1.0 Antigravity 迁移真实验收

- 安装：`@local/llm-research-orchestration@1.1.0` 经 `plugin_manager.install_bundle` 从稳定 tarball 安装，`application:"applied"`；最终 tarball SHA-256 `3a7c1d00fa1380659d3144d58eda9e289aa209f2049ba8ef0b7ff1d3beb1d1f3`，记录在 `artifacts/SHA256SUMS`。GO_PLAN 复审后的源码树清单（排除 `reviews/`、`artifacts/`、`node_modules/`、`docs/ACCEPTANCE.md`）SHA-256 为 `1733f2bdd9c90711d008ff4f27ba053ed1ae182984fba2c4ed4cd89233b503b6`，落盘于 `artifacts/SOURCE_SHA256`；此后仅新增本验收记录与源码清单文件，未改 shipped 代码。
- 新 run：`run-445382bf-c7dd-4612-af69-409e0f1ff79c`；lead 同一 `session-4b3b63a8-...`；reviewer `session-94a24399-...`；gpu `session-b1629933-...`；Workspace 同一 `fc87484b-...`；快照 `deepseek-account/deepseek-flash`、preset `cordis`。
- 动态角色：lead 的 live system prompt 自动出现 `role: coordinator`、资源绝对根 `/Users/robinlaw/.dsh/profiles/desktop/node_modules/@local/llm-research-orchestration/docs/antigravity/` 与角色纪律；start 返回三角色均带 role。
- ready：reviewer ack `msg-8b915675-...` accepted，readyAt `2026-12-05T10:50:08.023Z`；gpu ack `msg-0bd7bbd2-...` accepted，readyAt `2026-12-05T10:50:09.106Z`；recover 双侧 ready=true。
- reviewer 行为：第一次误在主上下文用 glob/bash 定位文件；coordinator 纠正后，reviewer 实际调用 `subagent` 创建 fresh `plan-reviewer`（`session-f74d5716-...`），session_trace 显示其为 reviewer 的直接子会话，未 fork、未复用旧子会话。该子会话产出首轮报告，由 reviewer 主会话签 revision 1 `STOP & FIX`（`gate-0a4b0612-...`，P1×5）。
- 第一轮整改后，reviewer 再派全新 fresh `gate-r2-reviewer`（`session-39068d1a-...`，不是 `plan-reviewer`、非 fork）静态复核；原 5 项 P1 全部关闭，残余 8 项 P2，该子会话报告由 reviewer 主会话签 revision 2 `GO_PLAN`（`gate-e2b1a9b4-...`，NARROWER）。本报告保留其 NARROWER 边界：未独立复算 SHA、未解包 tarball、未运行 `npm test/check:runtime`、未核对 1.0.0 源码 shape。
- gpu 行为：gpu 实际新派 fresh `lane-arbiter`（`session-9302dfbc-...`），0-GPU 判定：`EXPLORE_SMALL_N`（N=8、非 Holdout、隔离种子）可先测后评、无需前置 gate/forward/verify；`N=64` 或正式结论必须 `FULL_BLIND_GATE`，当前无 gate/forward 不得执行。gpu 主窗口未跑实验。
- 工具硬守卫探针：gpu 主窗口直接调用 `read package.json`，工具结果原样为 `Error: Tool "read" is not available in the gpu main window; dispatch this work to a fresh subagent.`；reviewer 主窗口同类探针返回 `Error: Tool "read" is not available in the reviewer main window; ...`。守卫只限制 reviewer/gpu 主 Agent；子 agent 仍可读，不是 GPU 全工具硬隔离。
- 自动化：`npm run check`（在 `DSH_NODE_EXECUTABLE` 下）为 30 个 JS 模块语法、manifest 79 文件、66/66 测试、0 skip（含 `tests/runtime-downgrade.test.js` 的 1.0.0-shaped strict schema 降级拒绝）；`npm run check:runtime` 三阶段通过，storage fixture 输出 `legacyGateUpgrade:true`、`reviewGateRoundTrip:true`、`reviewDowngradeFailClosed:true`。
- 已知残余 P2（不阻断）：降级测试在无 `DSH_NODE_EXECUTABLE` 时 skip、`reviewDowngradeFailClosed` 是 fixture 字面量；role cache 刷新失败时 guard 可能短暂 fail-open；guard 无端到端自动化集成测试（真实 Host 探针已通过）；资源前缀未 realpath；README/INSTALL deny 列举未含 glob/grep/ralph；源码清单 SHA 未单独落盘。完整列表见 `reviews/2026-12-05_antigravity_port_110_acceptance_review_r2.md`。
- 最终 GO_CLOSEOUT：reviewer 主会话基于全新 fresh `closeout-reviewer`（`session-721dd0b7-...`）签 revision 3 `GO_CLOSEOUT`（`gate-d370290a-...`）；run `status=closed`、`currentAuthorization=null`。原 5 项 P1 静态证据保留，未发现新 P0/P1。
- 记录级残余 P2（post-closeout 记录修订，不改变代码/tarball）：源码锚从 GO_PLAN 复审时的 `4aab928c...` 更新为 `1733f2bd...`，差异来自 `docs/PLAN.md` 与 `docs/ACCEPTANCE.md` 的非 shipped 文档修订；不得声称最终源码树等于 GO_PLAN 复审树。`52/52` 属 1.0.0 历史，`60/60` 属 1.1.0；60/60 依赖 `DSH_NODE_EXECUTABLE`，无该环境时降级测试会 skip。read 探针为 lead 实测，静态子会话未独立运行；1.1.0 跨 Desktop 重启与视觉仍未实测。

## 视觉与范围限制

- 尝试使用 Orca Computer Use 读取 Plugin Manager，但 `orca computer list-apps --json` 返回 `runtime_unavailable`：无法读取 `/Users/robinlaw/Library/Application Support/orca/orca-runtime.json`。因此没有真实 Plugin Manager 截图、明暗主题、metadata 换行/截断或 icon 渲染证据。
- 已程序化核对安装资源、locale、icon 结构与 SHA-256；不能据此声称视觉验收通过。
- 未运行真实 GPU 任务；未验证远程停止、资源隔离或 GPU 全工具硬隔离。这些仍属于明确非目标。

## 1.2.2 会话命名与创建顺序（2026-12-05）

- `research_orchestration_start` 现在先把 lead 会话改名为 `coordinator · <项目名>`，随后才创建 reviewer/gpu Session；角色标题统一为 `reviewer · <项目名>`、`gpu · <项目名>`。
- 项目名取 cwd basename，去掉控制字符、折叠空白并限制长度；`start` 的恢复路径也会在创建角色前重试改名。
- 测试新增“先改 coordinator、再创建两个角色”的操作顺序断言，以及控制字符/空白规范化断言；`npm run check` 68/68、0 skip。
- tarball `artifacts/llm-research-orchestration-1.2.2.tgz`，79 文件，SHA-256 `cca57df5408ad125a37894d15d7586f24bbd794f7fd786752dd231e63d126bff`。
- shipped 源码树（排除 `tests/`、`reviews/`、`artifacts/`、`node_modules/`、`docs/ACCEPTANCE.md`）SHA-256 `062f61c9ca59e8c0afe0bdde68ecbe39cd7b797d74d793f2717350acfe8b083f`。
- 本次为 post-closeout 功能增量，未重开三角色独立 GO_CLOSEOUT；1.2.0/1.2.1 的既有验收不自动覆盖 1.2.2。

## 1.2.1 上游技能同步（2026-12-05）

- 上游：`https://github.com/Robin9989Law/llm-research`，revision `623493843eeed568a43cdb65c0037907dafc8dc0`，version `0.13.2`。
- 更新三份技能：`colab-gpu-experiment-ops`（失败即定位全链路诊断探针）、`experiment-redline-audit`（零二轮补探与自研探针审计）、`research-novelty-and-framing-audit`（卡点破局跨路线文献检索）。
- 同步 `dashboard/__init__.py` 与 `plugin.json` 的 `0.13.2` 版本号；`VENDOR.md` 记录新 revision。
- 保留 DSH 侧修复：5 个顶层 parser 与 12 个子命令 parser 的 `allow_abbrev=False`、wrapper 危险参数前缀阻断。
- tarball `artifacts/llm-research-orchestration-1.2.1.tgz`，79 文件，SHA-256 `beb2e0d85d71eb1d294562703af2a2b329c6145edf862233c519f826f156c82b`。
- shipped 源码树（排除 `tests/`、`reviews/`、`artifacts/`、`node_modules/`、`docs/ACCEPTANCE.md`）SHA-256 `58cd2803c78e614c29e2fcd24050e8c29222019c78dc7ecc2be3795eb16fb861`。
- `npm run check`：66/66、0 skip；`check:runtime`：9 tools 三阶段通过。
- 本次是上游同步，**未重开三角色独立 GO_CLOSEOUT 复审**；1.2.0 的 closeout 不覆盖 1.2.1。既有残余边界（148 pytest 未整体移植、hooks/MCP 未自动挂载、看板视觉未实测、collector 写注册表、CLI 负例覆盖 1/12）不变。

## 1.2.0 全能力迁移

- `vendor/llm-research/` 纳入上游 52 个文件：6 份 `SKILL.md` 及 references/templates/scripts、5 枚 Python 体检 CLI、dashboard collector/server/bridge/assets、`rules/AGENTS.md`、global rules、`plugin.json`、`hooks.json`、`mcp_config.json` 与全部第三方许可证。
- 新增 DSH 工具：`research_audit`、`research_dashboard`、`research_library`；工具总数 6→9。
- 真实 Host 调用通过：`research_library` 返回 6 技能/5 脚本/看板路径；`research_audit(audit_paper_card --help)` 返回 exitCode 0 与真实 usage；`research_dashboard` 返回 `bound:true`、项目根、12 里程碑快照与中文摘要。
- 自动化：`npm run check` 66/66（新增 audit/dashboard 真实 Python 调用测试、12 个子命令 parser 静态断言、真实 CLI 负向测试，0 skip），`check:runtime` 三阶段通过，`tools:9`、`toolsRegistered:9`。
- 1.2.0 tarball SHA-256 `57df45fea17c12f21d6ef3fb6740f2280fafa777d1728ef16b5379632a709883`，79 文件。shipped 源码树（排除 `tests/`、`reviews/`、`artifacts/`、`node_modules/`、`docs/ACCEPTANCE.md`）SHA-256 为 `a1d2dc86234faec8387acb0d6150e1c23c6eb39929efc272d5959237b1ca4caf`，落盘于 `artifacts/SOURCE_SHA256`；该树是 tarball 打包后的最终树。
- 右侧栏「科研看板」Client tab 已注册（`client/index.js` + `client/dashboard.html`），内嵌 `/llm-research/dashboard.html`；Host 注册 `/llm-research/dashboard` JSON 与 `/llm-research/dashboard.html`。受 DSH 认证保护，浏览器会话内可用。
- 1.2.0 复审 STOP（`gate-2f691e0b-...`）后的修复：Client tab 正文 key 改为与定义 id 一致；定义增加 `guide` 入口；audit wrapper 阻断 argparse 缩写，5 个顶层 parser 与 audit_paper/audit_stats 的 12 个子命令 parser 均加 `allow_abbrev=False`，并加真实 CLI 负向测试；补 `assets/logo.png` 与 `scripts/ensure_global_rules.py`；移除 `__pycache__`/`.pyc`。第三轮复审已签 revision 3 `GO_PLAN`（`gate-fc850508-...`），P1 全部关闭；仍需最终 `GO_CLOSEOUT`。
- 尚未完成：上游 148 项 pytest 未整体移植；Antigravity hooks/MCP 配置未自动挂载为 DSH 生命周期/服务；看板 Client tab 的真实浏览器截图/明暗主题/窄宽布局仍需视觉验收。以上不得声称全部验收通过。
