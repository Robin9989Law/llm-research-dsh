# 科研工作区推荐排布模板（纯参考建议 · 非强制门禁）

> 本模板仅用于**开题新建仓库参考**或**临近整理归档时的结构对照**；**不设任何强制脚本拦路、不要求给 Python 模块加数字前缀、也绝不打断已按 `src/ / tests/ / outputs/` 运行中的项目。**

## 1. 标准 ML / LLM 科研项目推荐目录树

```text
<project-root>/
├── README.md                  # 项目概览与复现命令
├── AGENTS.md                  # 本课题专属约定（按需）
├── pyproject.toml / requirements.txt
├── .gitignore
├── .research/
│   └── holdout_access.jsonl   # Holdout 盲测封存唯一只追加账本（严禁提前读取/搬运）
├── src/                       # 可直接 import 的核心源码（禁加数字前缀）
├── tests/                     # 原生 pytest 测试（test_*.py，零手动 PYTHONPATH）
├── scripts/                   # 数据预处理、训练、评估与绘图脚本
├── baselines/                 # 对照基线实现或配置
├── colab/                     # Colab 启动/挂载与断点同步脚本
├── experiments/               # 实验配置（支持标准多级 YAML，如 Hydra/Accelerate）
├── outputs/<run_id>/          # 按 run_id 或 input_fingerprint 隔离输出，防多会话写冲突
├── literature/                # 文献查新、撞车对比表与精读卡
├── reviews/                   # 只读盲审区：评审写 <date>_*.md，整改写 *_response.md
├── docs/                      # plan.md、anomaly_log.md、精简交接单（建议 <= 60 行）
├── paper/                     # sections/、figures/、tables/、main.tex、ref.bib
└── archive/YYYYMMDD_<name>/   # 淘汰旧稿带日期移入封存，替代 _v1/_final/_backup 后缀
```

## 2. 按投稿体裁的轻量微调（按需选用）

| 项目类型 | 在上述目录基础上按需微调 |
| :--- | :--- |
| **会议论文** | `paper/main_anonymous.tex`（匿名脱敏）+ `paper/rebuttal/`（含 `general_response.md`、`per_reviewer/` 与补卡产出目录） |
| **期刊论文** | `paper/declarations/`（Cover Letter、数据代码可用性说明）+ `paper/rebuttal/round_01/`（逐轮审稿人互盲文件与红线标改版） |
| **学位论文** | `docs/opening_report.md` + `paper/chapters/`（多章整合）+ `paper/defense/`（盲审意见回复与答辩材料） |

## 3. 轻量文档分工建议与三条底线

1. **格式分工**：机器校验与指标用 JSON/JSONL（`metrics_locked.json`、`.research/holdout_access.jsonl`）；多臂对比结果用 CSV；训练矩阵用正常标准 YAML；计划、评审与异常卡用短前置信息＋精简 Markdown（**三成关键数据在前 ＋ 七成大白话解释在后**）。
2. **老项目不必推倒重来**：已在跑的项目（如含现有 `src/`/`outputs/`/`reviews/`）无需批量改名，只要保持各会话写各自目录（`评审` 写 `reviews/`、`执行` 改代码与 `*_response.md`、`实验` 写 `outputs/<run_id>/`）即可天然防撞车。
3. **真正只守三条科学硬底线**：① `.research/holdout_access.jsonl` 盲测隔离零偷看；② 主表数字通过 `audit_paper.py tex-sync` 由指标 JSON 直接生成宏，不手工抄错；③ 正式交付/上卡前按 `audit_dataset` / `audit_stats` / `audit_paper` / `audit_rebuttal` 逐项过检。
