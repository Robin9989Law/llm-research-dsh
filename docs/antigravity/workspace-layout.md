# 科研工作区推荐排布（DSH 适配版）

来源：上游 `references/recommended_workspace_layout.md`。这是建议，不是强制门禁；不要打断已在运行的项目。

```text
<project-root>/
├── README.md
├── AGENTS.md
├── src/                       # 可直接 import 的核心源码
├── tests/                     # 原生 pytest
├── scripts/                   # 数据、训练、评估、绘图
├── baselines/
├── colab/
├── experiments/
├── outputs/<run_id>/          # 按 run_id/input_fingerprint 隔离
├── literature/
├── reviews/                   # reviewer 写 <date>_*.md；整改写 *_response.md
├── docs/                      # plan、anomaly_log、交接单
├── paper/                     # sections、figures、tables、main.tex、ref.bib
└── archive/YYYYMMDD_<name>/
```

## 分工底线

- `reviews/*.md`：只有 reviewer 可写；coordinator 与编码子 agent 只写 `*_response.md`。
- `outputs/<run_id>/`：gpu/实验子 agent 写；按 fingerprint 隔离，禁止多会话写同一目录。
- `.research/holdout_access.jsonl`：只追加账本；禁止提前读取或搬运 Holdout。
- 计划、异常、交接用短 Markdown；机器指标用 JSON/JSONL；多臂对比用 CSV；训练矩阵用 YAML。
- 正式主表数字必须由指标 JSON 生成，不手工抄写；交付前跑项目已有的 dataset/stats/paper/rebuttal 审计脚本（若存在）。

## 三条科学硬底线

1. Holdout 零偷看，所有访问有账本。
2. 主表数字可追溯到指标 JSON，不手抄错。
3. 上卡/交付前按项目现有审计脚本逐项过检；没有脚本时明确说明未审计，不得假装通过。
