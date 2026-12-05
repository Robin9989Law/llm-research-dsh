# 模拟审稿与返修操作手册（ML/LLM 论文适用）

本手册配套 `mock-review-and-rebuttal` 技能使用，仅面向**投稿前模拟期刊/顶会同行评审（Stage A）与审稿意见返修（Stage B）**。严禁将本流程与实验执行阶段的 `Blind Reviewer` 混用，也严禁在本手册或输出中混入内部实验阶段的流程门禁标签。

---

## 一、Stage A：三视角模拟审稿与数值法医审计

### 1.1 不可变审稿包（Immutable Review Packet）

发给 3 位模拟审稿人的输入包必须完全一致，且只包含客观材料：
- 用户提供的手稿正文、章节草稿、图表说明或摘要/立意说明（缺失材料如实标注 `Assessment boundary`）；
- 已核验的章节号、图号、表号与公式编号；
- 通用 ML/LLM 评估维度：原创性与贡献边界、科学重要性、方法与实验设计合理性、统计与推断严谨性、可复现性（代码/数据/种子/超参/截断披露）、表达清晰度。

**禁止放入审稿包的内容**：预先总结好的缺点清单、疑似漏洞提示、某位审稿人的草稿或任何综合结论。

### 1.2 互盲隔离与环境受限披露

- **标准做法**：使用 `invoke_subagent` 并行派出 3 个独立的 `research` 子智能体，各自仅携带不可变审稿包与一条预设侧重指令（Emphasis Brief）：
  - **审稿人 1 侧重**：立题新颖性、声明强度是否越界、与近邻工作的实质区分；
  - **审稿人 2 侧重**：实验对照公平性、统计检验口径、潜在泄露、截断与消融因果；
  - **审稿人 3 侧重**：可复现细节、图表与正文一致性、非本细分方向读者的理解障碍。
- **隔离失败兜底**：若当前运行环境无法提供独立子智能体或隔离上下文，必须向用户明示：**`同上下文模拟，不保证互盲`**，绝不能把单会话串行生成的意见包装成“独立互盲评审”。

### 1.3 意见分级与阻塞判定

每位审稿人独立输出 `Major Concern` 与 `Minor Comment`，并冻结定稿：
- **`Major Concern`**：影响核心结论成立、推断有效性、基线公平、统计严谨或伦理/合规完整性。
  - `Blocking: Yes`：若不解决该问题，当前手稿无法支撑其中心论点；
  - `Blocking: No`：明显削弱说服力或外推范围，但不至于直接推翻中心论点。
- **`Minor Comment`**：局部措辞、图例标注、符号说明、局部引用补充；**永远不标 `Blocking`**。
- **强制字段**：每条意见须带稳定编号、`Claim pointer`（对应文中的哪句主张）、`Evidence pointer`（核验过的章节/图表位置，找不到写 `location not provided`，严禁编造行号）与 `Resolution test`（做到什么程度算闭环）。
- **零凑数原则**：某层级没有站得住脚的问题时，写 `None identified from the supplied material`，严禁为凑数字硬编意见。

### 1.4 冻结后的数值法医审计（Forensic Audit）

在 3 份审稿报告全部冻结之后、生成综合汇总之前，单独执行一次法医审计 pass（不回灌给审稿人，不改写已冻结报告）：
1. 调用 `skills/experiment-redline-audit/scripts/audit_paper.py` 运行 `tex-sync`、`bib-check`、`consistency-sweep` 与 `claim-hygiene`，抓取尾零漂移、未定义缩写混用、BibTeX 错误和探索期数字越界；
2. 人工核查关键数值逻辑：分组样本加总是否等于总样本、百分比是否在 `0–100`、均值与基线差值是否对得上、macro vs micro 聚合口径是否写明、正文“最优/全胜”表述是否与表格排名冲突、重叠误差棒是否被误写为显著优势；
3. 审计发现必须单独列在综合汇总的“数值与一致性审计发现”栏，**只有当至少 2 位冻结审稿人各自独立提出同一核心问题时，才能标为审稿人共识**。
4. 最终面向用户总结时，一律使用**通俗直白的简体中文大白话**解释阻塞问题在哪、为何要改、改完怎么验证。

---

## 二、Stage B：返修定性、防火墙与互盲打包

### 2.1 决定信定性与动作分类

收到审稿决定信后，先确认决定类型（`Major Revision` / `Minor Revision` / `Revise & Resubmit` / `Transfer` / `Appeal-like`），不得仅凭语气强硬或意见条数猜决定类型。逐条提取编辑指令与审稿人意见，并映射动作标签：

| 动作标签 | 适用场景 | 核验要求 |
| :--- | :--- | :--- |
| `ACCEPT_TEXT` | 改写正文、补充方法细节或讨论边界 | 给出确切章节与修改后原文 |
| `ACCEPT_ANALYSIS` | 补充统计检验、误差分析或消融重算 | 给出真实结果文件或输出依据 |
| `ACCEPT_EXPERIMENT` | 补充真实新实验或基线对照 | 给出配置、样本量、指标与表格位置 |
| `ACCEPT_FIGURE` | 新增或修正图、表、图注或附录 | 给出图/表编号与对应文本联动 |
| `CLARIFY_EXISTING` | 审稿人漏看了文中已有数据或说明 | **严禁回怼“前文已写明”**；视为指引不清，直接作答并微调正文显式路标 |
| `ADD_CITATION` | 补充核验过的相关文献 | 经 `bib-check` 核验元数据真实无幻觉 |
| `SOFTEN_CLAIM` | 收缩结论强度或补充适用边界 | 前后对照改动句与局限章节 |
| `PARTIAL` | 仅部分解决，明确残留局限 | 写清已解决范围与未解决边界 |
| `DISAGREE` | 基于证据或设计边界礼貌反驳 | 窄化分歧点 + 给出证据，需作者确认 |
| `OUT_OF_SCOPE` | 合理但超出当前研究边界的扩展实验 | 仅限新数据集/新模态等合理边界，且须同步软化主张 |
| `AUTHOR_INPUT_NEEDED` | 缺少作者真实数据、位置或决定 | 保留可见占位符，禁止编造 |
| `BLOCKING` | 缺失关键合规、核心证据或存在未解决红线 | 未补齐前包就绪度不得标为可提交 |

### 2.2 防假改防火墙（`VERIFIED_DONE` vs `REPORTED_DONE_UNVERIFIED`）

- **`VERIFIED_DONE`**：必须亲眼核查到对应证据——修改后的 `.tex` 原文段落、通过的测试/脚本输出、`audit_paper.py` 复核结果或真实实验产物。
- **`REPORTED_DONE_UNVERIFIED`**：只要作者只口头或文字声明“已修改/已补跑实验”，但未提供可检查的产物或无法与手稿匹配，一律停留在 `REPORTED_DONE_UNVERIFIED`（或 `AUTHOR_INPUT_NEEDED`），**严禁在回复信中写成“已完成修改”**。
- **包就绪度四态**：`ready_to_submit`（零阻塞、零占位、全部宣称修改均 `VERIFIED_DONE`）、`draft_with_placeholders`、`needs_author_input`、`blocked`。

### 2.3 不可豁免的科学诚信红线（严禁 `out of scope` 推脱）

以下问题属于不可妥协的科研底线，**绝对禁止**使用 `out of scope` / `OUT_OF_SCOPE` 敷衍回避：
1. **数据泄露（Data Leakage）**：测试集/验证集混入训练或阈值调优、提示词泄漏标准答案、跨分割去重缺失；
2. **统计缺陷（Statistical Flaws）**：伪重复（把同一题多模型/多采样当独立样本）、未校正的多重比较、错误配对检验、把 `p >= 0.05` 当作“等效打平”；
3. **截断或残缺披露（Missing Truncation / Incomplete Disclosure）**：隐瞒推理截断率、丢弃失败样本未说明、隐瞒实验总预算超支、用残缺或降配基线冒充公平对照。

遇到上述红线，必须正面修补实验/代码或如实缩窄/撤回对应主张，并在正文显式披露。

### 2.4 互盲按审稿人分文件隔离

- **一审稿人一文件**：除期刊门户明确要求合并总稿外，为每位审稿人单独生成一份 `./templates/response-to-reviewers.tex` 实例，使用中性编号 `Comment 1`、`Comment 2`。
- **绝对防串味**：Reviewer 2 的回复文件中绝不能出现 Reviewer 1 的意见编号、结论、推荐态度，也不得写“正如另一位审稿人所说”或“请参见我们对审稿人 1 的回复”。
- **冲突与重复意见处理**：多位审稿人重复提出或互相冲突的修改要求，只在内部主控追踪表（Internal Master Tracker）中统一协调出一套自洽的改稿方案，然后在各自独立的回复文件中分别给出完整解释。

### 2.5 两步自动审计执行顺序（改稿必重跑）

每次编辑完手稿、红线稿或回复信后，**必须严格按以下顺序**运行两个零依赖脚本：

1. **先跑 `audit_paper.py`**（检查最新手稿内部自洽性）：
   ```bash
   python3 skills/experiment-redline-audit/scripts/audit_paper.py tex-sync --tex-files main.tex --json
   python3 skills/experiment-redline-audit/scripts/audit_paper.py bib-check --bib refs.bib --tex-files main.tex --json
   python3 skills/experiment-redline-audit/scripts/audit_paper.py consistency-sweep --files main.tex --json
   ```
2. **再跑 `audit_rebuttal.py`**（检查回复包外部耦合一致性）：
   - 单审稿人互盲文件模式：
     ```bash
     python3 skills/mock-review-and-rebuttal/scripts/audit_rebuttal.py \
       --manuscript main.tex \
       --response response_reviewer1.tex \
       --redline revised-manuscript-redline.tex \
       --expected-comments 4 \
       --json
     ```
   - 合并总稿模式（仅当正文含 `\section*{Reviewer 1}` 或 `% REVIEWER: R1` 显式锚点时使用）：
     ```bash
     python3 skills/mock-review-and-rebuttal/scripts/audit_rebuttal.py \
       --manuscript main.tex \
       --response response_combined.tex \
       --reviewer-counts R1:4,R2:3 \
       --json
     ```
