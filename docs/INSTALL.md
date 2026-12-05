# 安装与使用

## 版本与当前状态

目标版本 **1.2.2**（同步上游 v0.13.2 技能更新 + coordinator 会话命名）。1.2.2 在 1.2.0 全能力迁移、1.2.1 上游技能同步基础上，先改名 lead 为 `coordinator · <项目名>`，再创建 `reviewer · <项目名>`/`gpu · <项目名>`；完整证据见 `docs/ACCEPTANCE.md`。

当前 Desktop profile 的安装路径为：

`/Users/robinlaw/.dsh/profiles/desktop/node_modules/@local/llm-research-orchestration`

通过 `npm pack` 生成 tarball，再经 `plugin_manager.install_bundle` 安装；不要手改 profile 或 DSH 内部文件。

## 重新安装或更新

1. 在插件目录运行：

   ```sh
   npm pack --pack-destination /tmp
   ```

2. 将输出的 `.tgz` 绝对路径作为 `plugin_manager.install_bundle` 的 `target`。
3. 安装结果必须为 `application:"applied"`，插件行必须为 `enabled:true, fiberPhase:active`。
4. 如果 HMR 仍缓存旧的 link/模块路径，重启 Desktop 后再次检查。

本地目录直接安装可能被 pnpm 当作 `link:` 接入，不为 linked target 安装 `zod`，表现为 `Cannot find package 'zod'`。tarball 安装会带入普通 dependency；三个 DSH API 包由 Host 的 peer resolution 提供。不要手改 profile 的 `package.json` 或 `node_modules`。

本次评审 tarball 的稳定副本保存在 `artifacts/llm-research-orchestration-1.2.2.tgz`，SHA-256 记录在 `artifacts/SHA256SUMS`。1.0.0/1.1.0 旧包仍保留用于回滚对照。

## 角色纪律

- lead 调用 `start` 后自动成为 coordinator：只写代码/派编码子 agent、调度和用户沟通，不在本会话评审或签 gate。
- reviewer 主上下文只派发、汇总、维护 `reviews/*.md`、签 gate；每个交付物必须新派 fresh `subagent` 盲审，禁止 fork 或复用旧子会话。
- gpu 主上下文只 verify/派发/汇总；所有实验任务由子 agent 执行。

## 使用顺序

1. 在普通顶层 lead Session 调用 `research_orchestration_start`。
2. reviewer/gpu 按 bootstrap 实际调用 `research_orchestration_send(kind="ack", inReplyTo=bootstrapMessageId)`。
3. lead 或相应角色调用 `research_orchestration_recover`；只有双侧历史证据齐全后才产生 `readyAt`。
4. reviewer 用 `research_orchestration_gate` 签发门禁；非 `HOLD` 必须回答 q1–q4，正式评审必须填写结构化 `review`（只有历史兼容/回放可省略）。`userRuling` 仅在逐字用户原话可定位时填写；`deadlock` 仅在连续 2 轮 STOP & FIX 后填写。
5. lead 只能转发最新 `GO_SMOKE` 或 `GO_FULL`；`GO_PLAN`、`HOLD`、`CONDITIONAL`、`STOP & FIX`、`GO_CLOSEOUT` 均不能作为 GPU 执行授权。
6. `FULL_BLIND_GATE` 下，GPU 在任何实验执行前调用 `research_orchestration_verify`，只有 `valid` 才是授权通过。
7. `EXPLORE_SMALL_N` 按用户裁定“探索先测后评”：仅闲置测试卡、非 Holdout、`N<=32`、隔离目录/种子，免前置 gate；探索值禁入冻结正文。`N>32` 或正式结论必须升级全门禁。
8. 不确定或重启后调用 `research_orchestration_recover`；用 `research_orchestration_status` 查看有界元数据。

## 重要限制

- `accepted` 只表示 inbox admission，不表示模型已读取、回答或任务完成。
- `STOP & FIX`、`HOLD`、revocation、closeout 不证明本地 turn、远程 GPU 进程或保活任务已经停止。
- 角色纪律由 system prompt + bootstrap + 结构化 gate + reviewer/gpu 主窗口 tool guard 共同构成；guard 只限制主窗口的直接 read/bash/terminal/run_code/workflow 等重型路径，允许读包内资源，子 agent 仍有完整工具，不是 GPU 全工具硬隔离。
- `EXPLORE_SMALL_N` 免前置 gate 是用户裁定的策略；`N>32`/正式结论仍须 full gate + verify。
- GPU verify 是可审计工作流门禁；gpu 主窗口有 tool guard，但子 agent 和其他普通 Session 仍有完整工具，因此不是全工具/OS 硬隔离。
- Session 历史独立不等于文件系统隔离；三角色共享 cwd。
- 创建时模型/preset 快照不是持续同步；之后各 Session 可独立切换。
- 本版不包含真实 GPU 执行器，不宣称远端执行、资源隔离或科研完成已验收。

详细真实验收证据见 `docs/ACCEPTANCE.md`。
