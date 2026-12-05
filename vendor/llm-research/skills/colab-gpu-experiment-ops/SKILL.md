---
name: colab-gpu-experiment-ops
description: >-
  执行 LLM-research 多账号 Google Colab GPU 实验流：含 G4/A100/H100 调度、>=80% 利用率调优、CPU/GPU 异步叠跑与闲置卡共享缓存并行快测、25 分钟保活、24 小时防回收备份及跨会话交接。适用于远程跑卡、监控与交接。
---

# Colab 显卡与实验执行操作手册

本手册把 `LLM-research` 科研红线与多账号 Google Colab GPU 操作绑定成标准流水线。**严禁**在文档或技能里明文记录任何 API / HF / OAuth 密钥，凭据一律从运行时环境变量或本地令牌缓存（`~/.cache/huggingface/token`）读取。

## 1. 实验执行核心纪律（大白话版）

1. **外部基线与源码双向核对**：复现或对比 SOTA 基线时，必须同时核对原论文与官方源码（锁定精确 commit SHA）。外部基线与我方主方法严格隔离，除非提前预注册了联合假设。
2. **主线优先 + 烟雾先行 + 模糊参数不猜填**：
   - 优先跑完**核心主线实验**，再跑可选扩展；
   - 每次正式跑卡前，先跑 `0` 算力检查（`pytest`、`--dry-run-scan-only`）与小样本 `--smoke-test` / `--smoke-n` 探针（核验 JSON 结构、零泄露、零 `NaN/Inf` 与输出格式）；
   - **模糊参数/超参不猜填，先追问确认**：只要学习率、batch size、温度/采样参数、最大生成长度、随机种子、数据集切分路径或目标卡型等关键参数有缺失或歧义，**严禁自行拍脑袋猜填**，必须先向用户或预注册文档追问确认后再上卡。
   - **每次上卡必内置“失败即定位”全链路诊断探针（绝不做完一次再补探一次）**：凡消耗 GPU 的正式 / Pilot / 新方案实验，**严禁裸跑黑盒结果**，必须在同一次运行内自带轻量（约 `<= 1%–2%` 耗时开销）中间态探针并原子写入 `summary*.json`，确保即使方法失败或产出空结果，也能当场一次性带回“究竟卡在哪一段”的因果证据，不浪费时间重跑补探：
     - **分段保真探针（严防泄露：仅用训练集拟合、在测试集只读评估）**：分别探测“源端输出表征 → 中间隐槽位/瓶颈 → 发射到目标端的最终状态”各段的信息保留率，一眼分清是源端未写入、瓶颈压缩丢了、投影失真还是接收端没读懂；
     - **退化坍塌与分项监控**：自动记录跨样本隐状态/输出余弦相似度（检测静态固定提示坍塌）、注意力归一化熵与峰值、有效答案词 vs 模板占位词分项损失、训练集子集 vs 未见测试集泛化差，以及错配/安慰剂对照的逐字一致率；
     - **接收端敏感度探针**：记录接收端分配给迁移前缀的注意力占比及替换对照后的 logits 偏移量。
3. **跨会话独立盲审**：主算法或评测逻辑大改后，交由独立干净会话完成红线盲审并拿到书面门禁后才可宣称阶段收口。
4. **长周期 `/goal` 自律**：按批准队列持续推进，在关键检查点简要汇报预计剩余时间（ETA）与 CU 消耗速率；未经明确批准，不擅自加开分支实验。
5. **结构化异常与翻车记录单（Anomaly Log）**：
   一旦发生 OOM、CUDA 报错、截断率飙升、指纹校验失败、静默崩溃或意外掉卡，必须立即按下列 7 个固定字段结构化记入实验异常台账，并把受影响产物隔离标废（**严禁在作废目录上直接 `--resume`**）：
   - `timestamp`: 异常发生时间（`YYYY-MM-DD HH:mm`）
   - `step_or_arm`: 所属阶段与实验臂/模型名（如 `smoke / qwen3-8b-ours`）
   - `symptom`: 客观异常现象（不写主观猜测）
   - `vram_or_exit_code`: 峰值显存占用或进程退出码（如 `94.2/96 GiB, exit=137`）
   - `suspected_cause`: 初步排查定位（需附日志或 `file:line` 线索）
   - `action_taken`: 当场采取的止损/修复动作
   - `invalidated_outputs`: 已隔离或作废的输出路径与区间（明确标明不可复用）

## 2. 多账号 Google Colab 状态隔离（MCP + CLI）

双账号并行时必须隔离本地会话状态，避免互相覆盖：

| 角色 | 接入方式 | 状态与配额检查约定 |
| :--- | :--- | :--- |
| **Account A（主账号 / MCP）** | Magpie `colab__*` MCP 工具或 `colab --auth=oauth2` | 使用默认 MCP 会话或默认 OAuth 状态；用 `colab__get_subscription` 查配额。 |
| **Account B（备用账号 / CLI Ultra）** | `colab --auth=adc --config /tmp/colab_<label>.json`（或 `~/.local/bin/colab`） | 每个账号/智能体单独传 `--config <scratch_json>`，不覆盖 `~/.config/colab-cli/sessions.json`；用 `colab --auth=adc --config /tmp/colab_<label>.json usage` 查余量。 |

### `colab` CLI 关键防踩坑护栏

- **防静默重分配显卡**：所有针对已分配运行时的命令（`exec`、`upload`、`download`、`ls`、`status`、`stop`）必须加前缀 `COLAB_CLI_ASSIGN_RETRIES=0`。
- **`colab exec` 跑的是 IPython，不是裸 bash**：长任务请用 Python `subprocess` 后台脱壳运行并持久化退出码与日志：
  ```python
  import subprocess
  subprocess.Popen(
      ["bash", "-c", "nohup python3 -u ... > /tmp/run.log 2>&1; echo $? > /tmp/run.rc"],
      start_new_session=True,
  )
  ```
- **原子增量落盘**：所有长耗时 GPU 任务必须逐条原子写入 `.jsonl` 并支持幂等 `--resume`。

## 3. 算力调度、硬件隔离与高利用率规则

1. **大显存卡轮换（`G4 -> A100 -> H100`）**：
   ```bash
   colab --auth=adc --config /tmp/colab_<label>.json new -s <session_name> --gpu G4
   # 备选轮换: --gpu A100 --high-mem -> --gpu A100 -> --gpu H100
   ```
   `40GB` A100 仅作临时兜底卡：一旦拿到 `80GB/96GB` 卡并同步完数据，立即停掉 `40GB` 运行时（`COLAB_CLI_ASSIGN_RETRIES=0 colab --auth=adc --config /tmp/colab_<label>.json stop -s <name>` 或默认 `colab stop -s <name>`）以免空烧 CU。
2. **目标 `>= 80%` 有效显卡利用率**：剩余显存充裕（如 `>= 24 GiB`）时保持 KV-cache 常驻显存并做批处理预填充/解码，配好 OOM 自动将 batch size 减半的兜底逻辑，不要默认退化成慢速逐条 CPU 卸载。
3. **Blackwell `G4`（`RTX PRO 6000 96GB`）与 `A100` 硬件隔离**：
   - `G4` 跑 BF16 推理极快但 **FP64 极慢（`1:64`）**：绝不在 `G4` 上重复跑高精度 FP64 求解（如 `torch.linalg.solve` 拟合），优先加载 `A100` 一次拟合好的 checkpoint（`--mapper-ckpt` / baseline `.pt`）。
   - **禁止跨卡混算延迟**：在 `G4` 跑准确率评测时务必加 `--skip-ttft`（或同类跳过延迟统计开关），避免污染 `A100-SXM4-80GB` 的纯 TTFT 基准表。

## 4. 评审等待期防空转与“可复用指纹隔离预计算”协议（Avoid GPU Idle During Review Waits / 评审等待期防空转）

与 `@skill:multi-session-research-ops` 对齐：当显卡已经开着、而待审分支正在等待盲审签字（`HOLD` 状态）或预判后续可能因代码小 Bug / 样本量不足补跑时，**不要让显卡干等空转**，但必须把计算严格锁在**与未审批代码、作废目录和 Holdout 测试集彻底隔离**的可复用预计算范围内：

1. **允许的基础硬件热身与冻结基线**：
   - 把模型权重与分词器预拉到本地缓存；
   - 用合成/公开虚拟输入实测显存与吞吐探针（确认峰值 `<= 0.88 * VRAM` 且 OOM 减半兜底生效）；
   - 跑 **already-frozen, `GO`-locked** 解耦基线或上游映射器：**MUST execute inside a separate isolated directory checked out at the `GO`-locked frozen commit SHA**（严禁在刚同步了未过审 `<commit_sha>` 的同一目录运行），或仅在通过 `git diff <frozen_sha> <commit_sha>` 证明 `zero shared loader/util/config changes` 后才允许运行。
2. **三大可复用预计算优先项（绝不碰 Holdout 测试集或未定稿分支逻辑）**：
   - **(a) 原始生成直存（`raw_generations.jsonl`）**：只要推理提示词与解码配置已锁定，所有 GPU 推理**必须优先逐题保存未解析的原始输出 `raw_generations.jsonl`**（按 `item_id` 存原始生成文本、`logprobs`、`tokens`、`finish_reason`）。这样后续哪怕发现 CPU 解析或计分脚本有 Bug，**只需几秒在 CPU 上重跑评分，不必重跑整轮显卡推理**；
   - **(b) 仅依赖输入的共享缓存**：预计算与待审算法改动完全无关的共享中间产物，包括 `GO`-locked 冻结 SHA 下的固定基线原始生成、检索向量与 FAISS 索引、以及固定 system prompt 的 KV-cache 前缀；
   - **(c) 已审批扩样本池的增量分片**：若预估后续需要扩充样本量，可先对**已获批的扩样本池**按 `item_id` 分片并开启幂等 `--resume` 预跑新增样本，后续扩表时直接复用已完成分片，避免重复计算已跑过的题目。
3. **硬性缓存卫生防火墙（`input_fingerprint` 自动失效机制）**：
   - 每一份预计算产物与缓存目录**必须**显式绑定并写入 `input_fingerprint`（由 `git SHA + prompt_template_hash + model_weights_sha + decode_params_sha` 联合哈希构成），且存放在独立隔离目录；
   - **只要输入样本、提示词模板、模型权重或解码参数发生任何改动，`input_fingerprint` 必须自动判定失效并触发重算——严禁静默复用过期脏缓存！**
4. **抢占切换与止损停卡**：
   - 严禁在等待期偷跑 Holdout 评测或未过审分支评估；一旦 `GO_SMOKE` / `GO_FULL` 到达，立即优雅结束当前原子批次并马上切回 `P0` 主线实验；
   - 若等待时间很长且已无安全的预计算可跑，立即停掉临时兜底卡（如 `40GB` `A100`）止损 CU。

## 4.1 闲置测试卡：共享缓存与多方案并行快测（Shared-Cache Fast Prototyping）

当拥有独立测试卡（或主线与测试卡分工隔离）且处于小规模探索阶段（配合 `@skill:multi-session-research-ops`“先测后评、有问题再测”）时，**仅限非 Holdout `N<=32` 小样本诊断快测**，优先用**共享底座缓存 + 隔离变体队列**加速试错：

1. **只读共享重资产缓存，强制绑定 `input_fingerprint` 与隔离 Holdout**：
   - 固定小样本探索种子（如 `seed=1042`）、非 Holdout 题目切分、本地模型权重缓存、目标侧适配器（如已收敛 `LoRA_B`）、已校准映射器（如 `mappers_cal2048/*.pt`）以及冻结基线小样本预测全部以**只读**方式跨方案共享，且必须显式绑定 **`input_fingerprint`** 防混读错版本；**严禁读取或接触 Holdout**；
   - 每个新候选方案只训练或运行差异模块（如不同辅助损失权重、注入层位或表示空间），避免重复花费数十分钟重算共享部分。
2. **严格目录与溯源隔离，禁止污染基线与冻结正文**：
   - 每个方案必须写入独立隔离变体目录并绑定 `src_ckpt_dir` / 变体指纹到元数据；**严禁覆写冻结基线、严禁复用 `STOP & FIX` 污染目录**；**探索期具体数值严禁写入冻结正文**（须在独立新样本重新验证）。
3. **显存预算评估后的并行 / 连续流水线调度**：
   - 并发前先查单路实际峰值显存与剩余显存：若多路轻量任务（如仅加载单个源端小模型做写时训练或特征探针）各自显存之和留有安全余量（合计 `<= 0.85 * VRAM` 且端口/输出路径完全隔离），可同卡并发执行；
   - 若联合评测阶段需同时常驻双模型或批解码高水位（单路已 `> 50% VRAM`），则切为“轻量训练可先并/连跑、联合评测高显存队列顺序共享同一套常驻缓存”的零空转流水线，避免双进程互挤触发 OOM。
4. **“有问题直接再测”诊断闭环与扩样本签发**：
   - 小样本快测若发现指标未起跳或探针呈中间截断（如仅隐状态写入但 K/V 未写入、辅助损失降幅微弱），优先结合探针读数直接调整超参/挂点空间发起下一组配对小样本对比；**调参收敛后若要扩样本（`N>32`）或作为正式结论，必须打包原始日志送盲审先签 `GO_SMOKE` / `GO_FULL`**。
5. **CPU 与 GPU 阶段解耦、释放显存与异步叠跑（不要让 GPU 在纯 CPU 阶段干等）**：
   - **进入长耗时 CPU 阶段前必清光 GPU**：凡脚本包含“GPU 抽特征/前向推理 -> 移至 CPU 跑长耗时回归、MLP、Bootstrap 或置换检验”，一旦张量拷贝回 CPU 内存，**必须立即 `del` 模型/优化器/映射器引用并执行 `gc.collect(); torch.cuda.empty_cache()`**，把 GPU 显存降回 `~0 MiB`，严禁在几十分钟 CPU 循环期间死占几十 GB 显存；
   - **能并行尽量叠跑，拒绝无意义串行排队**：只要前序任务切入纯 CPU 阶段且显卡利用率归零、空闲显存满足要求，调度方**必须主动并发起下一路纯 GPU 任务**（如单端 `--train-a-only` 训练、缓存推理或独立 `N=32` 评测），不要等 CPU 拟合全跑完才按顺序启动下一项 GPU 任务；
   - **CPU 限核防饥饿 + 探索模式降采样**：CPU 重负载与 GPU 训练同机叠跑时，必须为 CPU 进程设置线程上限（如 `--cpu-threads`、`OMP_NUM_THREADS` / `MKL_NUM_THREADS` / `torch.set_num_threads` 保留核心余量给 DataLoader 与 Python 主循环），避免 `4800%` 满核拖慢 GPU 吞吐；小样本探索阶段优先配合轻量开关（如降低置换次数、跳过重型控制组重算），把诊断耗时从数十分钟压缩至数分钟。

## 5. 保活、24 小时防回收备份与无损换窗交接

1. **强制 25 分钟保活巡检与 VM 开机计时**：接管或新开 Colab 运行时后，立即用 `/proc/uptime`（或 `uptime -s`）记录 VM 真实已运行时长 `vm_uptime_h`（**严禁**只按当前 `PID` 运行时间误判 VM 剩余寿命！），并立即建一个 `*/25 * * * *` `IsDaemon=true` 定时任务做约 2 秒轻量探针（`nvidia-smi` + `torch.randn(512, 512, device="cuda", dtype=torch.bfloat16)` 矩阵乘 + 检查日志、进程与最新 `vm_uptime_h`）。全部结果本地校验落盘后停卡并 `manage_task(Action="kill")` 取消守护任务。
2. **单格/单元完即全量拉回铁律（严禁攒多格再拉）**：只要任意独立单元完成（`summary*.json` 落盘或单元退出码 `0`），必须在**当次 `*/25` 巡检内**立即将全量产物（`summary*.json`、`per_item*.jsonl`、`raw_generations*.jsonl`、诊断/校验 JSON、`*.log`，以及可跨格复用的 `ckpt_lora_*` / `*.pt` 映射器权重包）拉回本地双备份并核验非空。**严禁**为了“凑齐多格里程碑一起打包汇报”而把已跑完单元滞留在远端 VM！
3. **22 小时强制预撤离（`PRE_EVICTION_DRAIN`）与防回收备份**：在每次 `*/25` 保活巡检中同步核对 `vm_uptime_h`：一旦 **`vm_uptime_h >= 21.5h` 启动撤离（`22.0h` 硬死线）**（或换卡前），无条件触发 **`PRE_EVICTION_DRAIN`**——立刻把远端当前正在增量写入的 `per_item*.jsonl` / `raw_generations*.jsonl` 断点、`summary*.json`、全部日志、`*.pt` / `ckpt_lora_*` / LoRA 权重包及代码快照（`/tmp/*_sync.tar.gz`）打包拉回本地；若估算当前格无法在 `23.0h` 前完结，主动优雅停跑保存断点并切换新卡 `--resume`，严禁硬赌到 `23h+` 遭遇 Colab 静默 `pruned`！
4. **无损跨会话交接**：上下文变重时，在 `scratch/` 写清完整交接单（含在线显卡、`vm_uptime_h`、账号 CLI 参数、CU 余额、本地备份路径、精简任务队列与停跑清单），用 `CreateConversation`（GPU 会话用 `"model": "gemini-4-hydrogen-high"`）起新会话接管保活与首轮探针，通过 `send_message` 通知同行/盲审会话，确认接替会话 `RUN_STATE_RUNNING` 且新守护任务已生效后，再停掉旧定时任务，并**必须立即调用 `UpdateConversation` 设置 `"archived": true` 归档对应老会话**（严禁留存未归档老会话，也严禁调用 `DeleteConversation`）。
