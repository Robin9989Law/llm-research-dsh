# 三会话科研编排（DSH 适配版）

来源：`https://github.com/Robin9989Law/llm-research`，revision `623493843eeed568a43cdb65c0037907dafc8dc0`，`skills/multi-session-research-ops/SKILL.md`。本文件只做 DSH 工具与术语映射，不改变上游科研纪律。

## 1. 三个主窗口

| 角色 | 只做什么 | 禁止做什么 |
|---|---|---|
| coordinator / lead | 写代码或派编码子 agent、调度、向用户汇报 | 本会话评审、盲审、签 gate、代替 reviewer/gpu 审查或实验 |
| reviewer | 派发 fresh `subagent`、汇总子报告、维护 `reviews/*.md`、签 gate | 主上下文亲自读码/跑测、复用旧子会话、使用 `subagent_fork` 做盲审 |
| gpu | verify（车道需要时）、派发实验子 agent、汇总 | 主上下文亲自跑重型实验、虚构结果或远程状态 |

三个主窗口都保持轻量。代码检索、diff 核查、pytest、实验执行优先下沉子 agent。跨会话只传 `commit SHA`、`file:line`、命令与计数，不粘贴全文或长日志。

## 2. 不变量

1. 零自审放行：reviewer 的每个交付物/复审都必须新派一个全新零先验只读子会话；不得复用旧子会话，不得 fork。
2. 零未审烧卡：`FULL_BLIND_GATE` 必须最新 `GO_SMOKE/GO_FULL` + lead forward + gpu `verify=valid`；`EXPLORE_SMALL_N` 按用户裁定先测后评。
3. `reviews/*.md` 只有 reviewer 可以创建/更新；coordinator 和编码子 agent 只写 `*_response.md`。
4. accepted 只表示 inbox admission；不等于模型读取、回答、任务完成或远程停止。
5. STOP/HOLD/closeout 只撤销插件授权并投递通知，不证明本地 turn、远程进程或保活任务已停止。
6. 默认简体中文大白话；正式 `.tex` 才切换学术表达；结论汇报采用“三成关键数据在前、七成白话解释在后”。

## 3. 六步闭环

1. 立题：coordinator 说想法；reviewer 派 fresh 子会话做查新与立题审计；通过后签 `GO_PLAN`。
2. 设计：coordinator 定范围、基线、预算与止损；reviewer 过 `GO_PLAN`。
3. 实验：gpu 按车道执行；`FULL_BLIND_GATE` 需 gate/forward/verify；`EXPLORE_SMALL_N` 按第 5 节。
4. 数据整理：coordinator 汇总；reviewer 派新子会话审查统计口径与产物。
5. 可视化：coordinator 出方案；reviewer 过红线；用户审核。
6. 写作/返修：逐块写、逐块评；模拟审稿与逐点回复。

## 4. 四档车道

- `FAST_LOCAL`：纯 UI、文案、非核心单测；本地闭环，不涉及 GPU verify。
- `LIGHT_POST_CHECK`：边界明确的小补丁；0-compute 自检后复核，不涉及 GPU verify。
- `EXPLORE_SMALL_N`：闲置测试卡、非 Holdout、`N<=32`、隔离目录与探索种子；先测后评，免前置 gate。禁止覆盖冻结基线、复用 STOP & FIX 污染目录、读取 Holdout；校验 0 NaN/Inf；探索数值禁入冻结正文。
- `FULL_BLIND_GATE`：核心架构、防泄露、正式大样本 `N>32`、统计口径改动；必须 reviewer 签发最新 `GO_SMOKE/GO_FULL`，lead forward，gpu verify valid。

### stage × decision × lane 矩阵

`review.lane` 是**评审/审计分类**，不是 GPU 执行授权；执行授权只看 `decision + lead forward + gpu verify`。

| decision | 允许 stage | 允许 lane |
|---|---|---|
| `GO_PLAN` | `0_PLAN` | `FULL_BLIND_GATE`（全盲口径，但不产生执行权） |
| `GO_SMOKE` | `1_CODE`, `3_SMOKE` | `FULL_BLIND_GATE`, `EXPLORE_SMALL_N` |
| `GO_FULL` | `3_SMOKE` | `FULL_BLIND_GATE` |
| `GO_CLOSEOUT` | `4_CLOSEOUT` | 全部四档 |
| `CONDITIONAL` / `STOP & FIX` / `HOLD` | 全部四阶段 | 全部四档 |

`GO_SMOKE + EXPLORE_SMALL_N` 只表示“探索结果后来被签了一次 smoke 审计”；探索本身仍按第 5 节免前置 gate。`review` 缺省仅用于历史兼容，正式签发必须填写。

## 5. 探索与升级

探索结果必须标记为探索性，不得进入冻结正文或主结果表。出现以下任一情况必须升级 `FULL_BLIND_GATE`：`N>32`；形成正式结论；修改主算法/评测逻辑；需要跨数据集泛化声明；发现泄露或异常增益。升级前不得到处补跑分支。

## 6. 复审锁范围

复审只阻断三类问题：

1. 上一轮 finding 原项未关闭；
2. 本轮 diff 引入的新回归；
3. 漏检的存量 P0。

P2 或与本次改动无关的偏好记入 Non-Blocking Note，不阻塞签发。每个 finding 必须有稳定 Finding ID、`file:line`、可复现输出/反例、影响边界。`origin` 使用 `prior_open | regression | missed_p0 | non_blocking`。

## 7. 两轮僵局熔断

同一问题连续 2 轮 `STOP & FIX` 仍僵持时：

- 冻结改码，GPU 进入 `HOLD`；
- 提交分歧对照单：核心分歧、双方证据与复现输出、影响边界、三选一收口路径（0-compute / CONDITIONAL(NARROWER) / User Ruling）；
- `User Ruling` 必须保存用户原话、锁定 scope、要求披露的主张边界；
- 不得用 User Ruling 豁免数据泄露、伪造指标、失效统计或未披露局限。

## 8. 门禁与交接

- `GO_PLAN`、`CONDITIONAL`、`STOP & FIX`、`HOLD`、`GO_CLOSEOUT` 不产生 GPU 执行权。
- 新 revision 立即使旧 forward 失效；任何重试/recover 都不得复活旧授权。
- 交接模板见 `handoff-templates.md`；GPU 细节见 `gpu-experiment-ops.md`；红线见 `research-redlines.md`。
- 主上下文接近约 150k token 时使用 `/compact` 或新 Session 接力；新 Session 确认接管后使用 DSH 原生归档，不删除历史。
