---
name: mock-review-and-rebuttal
description: >-
  执行投稿前模拟审稿（三视角隔离评审＋数值核查）与互盲 LaTeX Rebuttal 回复包核验，内置防编造与文本一致性检查。仅用于投稿前模拟审稿与返修，绝不替代实验阶段独立盲审。
---

# 投稿前模拟审稿与互盲返修

**严格适用边界**：本技能**仅用于投稿前的期刊/会议模拟同行评审（阶段 A）以及收到审稿意见后的返修回复包准备（阶段 B）**。它**绝不**替代 `multi-session-research-ops` 中实验/立题/写作阶段的独立盲审员（`Blind Reviewer`——独立盲审对每个交付物都必须新派 `1` 个全新零先验只读 `invoke_subagent` 评审，严禁复用子智能体或主窗口直审，否则不算真正盲审），也严禁混入实验阶段的内部门禁标记。

详细的检查清单、严重程度分级表和回复话术模板均位于 `./references/review_and_rebuttal_playbook.md`，请按当前所处阶段按需读取。

## 阶段 A：投稿前模拟同行评审

当用户要求对整篇稿件、指定章节或图表/结果笔记进行模拟审稿或投稿前压力测试时，启用阶段 A。

1. **构建单一不可变评审数据包**：
   - 只放入用户提供的稿件/原始材料、已核实的章节/图表锚点、缺失文件导致的评估边界说明，以及通用的 ML/LLM 评审维度（原创性、科学意义、技术严谨性、实验与统计严谨性、可复现性、表达清晰度）。
   - 严禁在数据包中预先塞入人工挑出的槽点、疑似缺陷或另一位审稿人的草稿。
2. **启动三个互相隔离的评审子代理（`invoke_subagent`）**：
   - 提前定好三份侧重说明（例如：审稿人 1 侧重原创性与结论边界；审稿人 2 侧重方法与统计严谨性；审稿人 3 侧重可复现性、图表展示与行文清晰度）。
   - 并行拉起 3 个**每次新派的**独立零先验 `research` 子代理，每个子代理只接收同一份不可变评审数据包和各自对应的侧重说明（严禁复用旧子智能体历史上下文）。
   - **隔离声明规则**：如果当前环境无法做到子代理或上下文隔离，**必须**向用户明确说明**`同上下文模拟，不保证互盲`**，绝不能假装完成了独立盲审。
3. **冻结评审报告并分级**：
   - 在横向对比三份意见前先各自冻结报告；绝不允许为了刻意制造观点差异或抹平重叠而修改已冻结的报告。
   - 将问题拆分为 `Major Concern`（仅当不解决该问题会导致核心论点立不住时标为 `Blocking: Yes`，否则标为 `Blocking: No`）和 `Minor Comment`（绝不标为 `Blocking`）。每条意见都必须带有稳定编号、`Claim pointer`（对应论点位置）、`Evidence pointer`（对应证据位置，缺失时写 `location not provided`）和 `Resolution test`（如何算解决的验证标准）。若某一层级没有发现问题，直接写 `None identified from the supplied material`——严禁为了凑条数而硬编问题。
4. **审后数值与文本取证核查（`audit_paper.py`）**：
   - 三份报告全部冻结后，使用 `skills/experiment-redline-audit/scripts/audit_paper.py`（执行 `tex-sync`、`bib-check`、`consistency-sweep`、`claim-hygiene`）并配合人工算术、上下界及汇总口径复核，做一次独立取证审计。严禁把审计结果回灌给审稿子代理上下文，也绝不能把审计发现伪装成审稿人共识。
5. **大白话汇总汇报**：
   - 用**通俗易懂的简体中文（大白话）**向用户总结三位审稿人达成共识的阻塞项、单人提出的权重差异、取证审计发现的问题以及具体可落地的修改步骤。

## 阶段 B：返修回复与修改稿材料准备

当用户需要起草或核验逐条审稿回复信、修改说明（Cover Letter）或修订标记稿（Redline）时，启用阶段 B。

1. **拆解审稿决定与编辑要求**：
   - 依据实际审稿决定分类（`Major Revision`、`Minor Revision`、`Revise & Resubmit`、`Transfer` 或 `Appeal-like`），切勿仅凭审稿语气自行猜测。先提炼编辑的硬性指令，再把每位审稿人的意见清晰编号。
2. **按审稿人分文件严格互盲**：
   - 内部总控策略追踪表单独维护；面向审稿人的回复则**必须**用 `./templates/response-to-reviewers.tex` 为**每位审稿人生成彼此独立的 `.tex` 回复文件**（配套使用 `./templates/cover-letter.tex` 和 `./templates/revised-manuscript-redline.tex`）。
   - 每个审稿人文件内部统一使用中性本地编号（`Comment 1`、`Comment 2`）。**绝不**把审稿人 1 的意见、编号或答复泄露进审稿人 2 的文件中，也不要跨文件互相引用其他审稿人。
3. **防编造防火墙（`VERIFIED_DONE` 与 `REPORTED_DONE_UNVERIFIED`）**：
   - **只有**在亲眼核查过对应的代码、测试输出、`audit_paper.py` 结果或修改后的稿件段落后，才能将该项标为 `VERIFIED_DONE`。
   - 如果作者只是口头说“我们修好了”或“我们补了实验”，但没有提供可核验的证据，必须标为 **`REPORTED_DONE_UNVERIFIED`**（或 `AUTHOR_INPUT_NEEDED`）——绝不能声称已经修好。
   - 若审稿人遗漏了稿件中原本已写明的内容，归类为 **`CLARIFY_EXISTING`**，将其视作正文路标不够醒目的问题，直接正面回答并优化行文提示，不要指责或反呛审稿人。
4. **不可让步的科研诚信红线（禁用 `out of scope`）**：
   - **严禁**使用 `out of scope` / `OUT_OF_SCOPE` 来逃避不可豁免的科研诚信红线，包括：**数据泄露**、**统计学硬伤**（检验方法错误、多重检验未校正、把未显著当成两组打平），以及**截断率或完整实验披露缺失**（未报告截断率、隐瞒失败运行、削弱基线配置）。
5. **强制两步自动审计（顺序不可颠倒）**：
   - 每次修改稿件后，**必须**先跑 `audit_paper.py`，**再**跑 `audit_rebuttal.py`：
     1. 先对更新后的稿件运行 `python3 skills/experiment-redline-audit/scripts/audit_paper.py`（`tex-sync`、`bib-check`、`consistency-sweep`、`claim-hygiene`）。
     2. 再运行 `./scripts/audit_rebuttal.py --manuscript <clean.tex> --response <response.tex> [--redline <redline.tex>] [--expected-comments N | --reviewer-counts R1:5,R2:3] --json`，核验 `\RevisedExcerpt` / `\revtext` 的逐字对齐、非空意见与回复数量一致，以及红线修改稿与干净正文的等价性。
