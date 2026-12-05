# GPU 实验操作（DSH 适配版）

来源：上游 `skills/colab-gpu-experiment-ops/SKILL.md`，并保留 `licenses/nature-skills-MIT-notices.txt`。本插件不内置 GPU 执行器；以下由 gpu 派出的实验子 agent 执行。

## 1. 四状态

1. `HOLD`：无执行授权。只允许只读核查、交接、恢复与用户确认，不得烧卡。
2. `0-GPU_PREP`：评审等待期或安全窗口。允许预拉权重/分词器、合成输入显存与吞吐探针、已冻结基线的隔离预计算；必须使用 `input_fingerprint` 隔离目录，不得跑未审代码或接触 Holdout。
3. `SMOKE`：小样本冒烟。验证 JSON 结构、零泄露、0 NaN/Inf、原子落盘、幂等 `--resume`、缺臂拦截。
4. `FULL`：正式全量。仅 `FULL_BLIND_GATE` 且最新 GO + forward + verify valid 后执行。

## 2. 核心纪律

- 外部基线与官方源码双向核对，锁定精确 commit SHA；不得用代理冒充官方系统。
- 主线优先、烟雾先行；关键参数缺失或歧义必须追问，不得猜填学习率、batch size、温度、最大长度、种子、切分路径或目标卡型。
- 每次正式跑卡前先跑 0 算力检查（pytest、dry-run、schema/泄露扫描）与小样本 smoke。
- 所有长任务原子逐条写 JSONL，支持幂等 `--resume`；不得覆盖冻结基线或复用 STOP & FIX 污染目录。
- 禁止读取或搬运 Holdout；探索/冒烟/调参触碰过的数据不得冒充确认集。
- 异常必须结构化记录 7 字段：timestamp / step_or_arm / symptom / vram_or_exit_code / suspected_cause / action_taken / invalidated_outputs。受影响产物隔离标废，禁止在作废目录直接 resume。

## 3. 资源与利用率

- 先确认实际卡型、显存、配额和账号状态；不得在 G4 上重复跑高精度 FP64 求解，避免跨卡混算延迟。
- 目标有效利用率约 >=80%；显存余量充足时保持 KV-cache 常驻并批处理预填充/解码，配置 OOM 自动减半 batch 的兜底。
- 峰值显存目标 `<=0.88 * VRAM`；显存/KV 预算必须在上卡前核算。
- 多账号/多会话必须隔离配置与缓存，禁止互相覆盖会话状态或并发抢卡。

## 4. 输入指纹与隔离

`input_fingerprint` 至少联合：数据 SHA-256、代码 commit、提示模板版本、解码参数、随机种子、模型/权重版本、切分 ID。输出目录按 fingerprint 或 run_id 隔离；同一 fingerprint 才允许复用缓存。指纹不匹配必须新建目录，不得静默续跑。

## 5. 保活与防回收

仅在真实远端运行时执行：

- 每 25 分钟巡检一次进程、GPU 利用率、日志、退出码和 `vm_uptime_h`。
- 任一步完成且退出码 0，当次巡检立即回拉 summary、per-item JSONL、raw generations、日志、诊断 JSON 和可复用权重包；不得为凑多格里程碑滞留远端。
- `vm_uptime_h >= 21.5h` 启动撤离，`22.0h` 硬死线；无法在 23h 前完成则优雅停跑、保存断点、换卡 resume。
- 回拉后核验文件非空、行数/ID 全等、哈希一致，并做本地双备份。
- 换会话前确认远端运行状态与新守护任务接管；不得双控抢卡。STOP/closeout 不证明远端已停。

## 6. 探索车道

`EXPLORE_SMALL_N`：闲置测试卡、非 Holdout、`N<=32`、隔离目录与探索种子；按用户裁定先测后评，不需要前置 gate。仍必须遵守 0 NaN/Inf、原子落盘、不覆盖冻结基线、不复用污染目录、探索数值禁入冻结正文。`N>32` 或形成正式结论必须升级 `FULL_BLIND_GATE`。

## 7. 汇报

使用 `handoff-templates.md` 的 (e)：状态、车道、gate/forward/verify、commit、run/output 目录、已完成计数、异常 7 字段、远端状态（运行/停止/未知）、下一步。不得把 accepted、closeout 或本地 turn 结束当作远程任务完成。
