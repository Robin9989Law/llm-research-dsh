# Notion Research Workspace Blueprint

Use this blueprint when kicking off a new research project (`Step 0`) or syncing ongoing research deliverables to a user-provided Notion page.

## 1. Multi-Database Organization Principle

Keep the top-level project page clean as an index/dashboard. **Separate different types of content into dedicated Notion databases** instead of appending mixed prose logs, paper summaries, and experiment metrics onto one flat page:

| Database | When to Create | Purpose |
| --- | --- | --- |
| `研究工作日志与成果库` | At project kickoff (`Step 0`) | Chronological milestone log: literature audits, plan reviews, code audits, pivot/stop verdicts, and key decisions. |
| `邻近文献原文精读台账` | At project kickoff (`Step 0`) or `Step 1` | Structured primary-text reading ledger: verified claims, method boundaries, unread sections, and collision severity. |
| `实验与消融记录库` | Upon entering Smoke / Pilot / Full runs | Structured run tracker: split, model, budget/seed, primary metric, gate verdict, and exact verification commands. |

Keep the root page body limited to a concise project scope note and brief pointers to its child databases.

## 2. Canonical SQL DDL Schemas (`notion-create-database`)

### A. `研究工作日志与成果库` (Sequential Work Log & Milestones)

```sql
CREATE TABLE "研究工作日志与成果库" (
  "工作成果" TITLE,
  "序号" NUMBER,
  "时间" RICH_TEXT,
  "日期" SELECT('<YYYY-MM-DD>':gray),
  "记录时间" CREATED_TIME,
  "阶段" SELECT(
    '立项与检索':blue,
    '原文精读':purple,
    '方案审查':orange,
    '代码红线审查':red,
    'Pilot 实验':green,
    '决策与转向':yellow
  ),
  "状态" SELECT('已完成':green, '已暂停/拦截':red, '进行中':blue, '待验证':gray),
  "核心结论" RICH_TEXT,
  "关联文件" RICH_TEXT
)
```

### B. `邻近文献原文精读台账` (Primary-Text Literature Reading Ledger)

```sql
CREATE TABLE "邻近文献原文精读台账" (
  "论文标题" TITLE,
  "序号" NUMBER,
  "入库时间" RICH_TEXT,
  "会议/年份" RICH_TEXT,
  "精读状态" SELECT('原文已精读':green, '部分核验':yellow, '仅读摘要/待深读':red),
  "撞车风险" SELECT('高撞车':red, '中度重叠':orange, '背景参考':gray),
  "已核实核心方法与结论" RICH_TEXT,
  "未读边界" RICH_TEXT,
  "与本项目关系" RICH_TEXT,
  "论文链接" URL
)
```

### C. `实验与消融记录库` (Experiments & Ablation Runs)

```sql
CREATE TABLE "实验与消融记录库" (
  "实验名称" TITLE,
  "序号" NUMBER,
  "时间" RICH_TEXT,
  "阶段" SELECT('0算力压测':gray, 'Smoke':blue, 'Micro-Pilot':purple, 'Full Run':green),
  "基线/模型" RICH_TEXT,
  "数据集与切分" RICH_TEXT,
  "关键指标" RICH_TEXT,
  "门禁结论" SELECT('通过 (GO)':green, '待复核 (CONDITIONAL)':orange, '拦截 (STOP & FIX)':red),
  "复现命令" RICH_TEXT,
  "备注与异常" RICH_TEXT
)
```

*(Adjust `日期` options or add tags/columns only as the specific project needs; keep timestamp and index columns intact so entries sort chronologically.)*

## 3. Verified Notion MCP Rules & Pitfalls

Follow these verified constraints whenever calling `notion-create-database`, `notion-create-pages`, or `notion-update-page`:

1. **Read the Markdown spec first**: Call `notion-fetch` on `notion://docs/notion-flavored-markdown-spec` before writing page content so formatting conforms to Notion-flavored Markdown.
2. **Avoid `DATE` properties in MCP writes (colon-in-key bug)**: Writing expanded Notion date keys containing colons (e.g. `"date:时间:start"`) can cause tool-call JSON serialization to turn the enclosing properties object into `null`. Store sortable timestamps in a `RICH_TEXT` column formatted as `YYYY-MM-DD HH:mm` (e.g., `2026-11-30 23:04`), optionally paired with a `SELECT` day column (`日期`) and a read-only `CREATED_TIME` system column (`记录时间`).
3. **Avoid reserved property names (`id`, `url`)**: Columns named `id` or `url` (case-insensitive) require a `userDefined:` prefix, which reintroduces colons in JSON keys. Always use semantic non-reserved column names such as `"序号"` (`NUMBER`) and `"论文链接"` (`URL`).
4. **Title & angle-bracket hygiene**:
   - Put the row/page title in `properties` (the `TITLE` column), not as a redundant `# H1` heading inside `content`.
   - Backtick-wrap or escape literal angle-bracket tags such as `` `<think>` `` / `` `</think>` `` so Notion does not parse them as raw HTML tags.
5. **Use `data_source_id` as `parent`**: After creating or locating a database, call `notion-fetch` on the database first to obtain its `data_source_id` (`collection://...` UUID), and pass `{ "type": "data_source_id", "data_source_id": "..." }` as `parent` when inserting rows with `notion-create-pages`.

---

## 4. 异常与翻车记录单（Anomaly Log）与本地降级模板

当实验、烟雾测试或数据处理出现意外（如显存溢出、梯度崩塌、数据/提示词泄露、评测脚本异常、结果剧烈波动或外部接口故障）时，除在 `实验与消融记录库` 的 `备注与异常` 栏留痕外，建议在 Notion 子页面或本地 `anomaly_log.md` 按以下统一格式追加记录。

**模糊参数零猜测铁律**：凡是记录时发现实验条件、超参数、随机种子、采样温度、显卡型号或数据集版本有缺失或表述含糊，**必须主动向用户追问核实**，严禁自行猜测或按常见默认值代填写入日志。

### 本地 Markdown 降级模板（`anomaly_log.md`）

```yaml
---
date: YYYY-MM-DD
related_exp: EXP-YYYYMMDD-001
anomaly_type: 脚本故障 / 显存或算力异常 / 数据或评测泄露 / 结果异常 / 外部依赖故障
severity: 低 / 中 / 高
status: 待处理 / 已处理 / 需复查
---

## 描述
[客观记录观察到的异常现象、报错信息、影响样本范围及复现条件]

## 影响
[评估该异常对当前结论、基线公平性或已产生成果的可信度影响]

## 处理
[记录已执行的止损动作、代码修复提交或数据重跑范围]

## 备注
[写明后续复查节点或待用户确认的缺失参数]
```
