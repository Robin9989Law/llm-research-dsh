---
name: experiment-redline-audit
description: >-
  在烧卡跑实验或写论文前，对 ML/LLM 代码、统计口径、数据集（含 Holdout 隔离）、理论反例证人及 LaTeX/BibTeX/SVG/PDF 一致性做对抗式红线审查，严防泄露、伪基线与过拟合。
---

# 实验红线、统计与图表审计

用挑刺的独立审稿人眼光审查实验，绝不能把“代码能跑通”或“正常单元测试全过”当成科学结论成立。

## 第 0 步：开发前移自检（独立审计前必做）

把代码分支交给独立审查前，写代码的人须先跑完 `./references/builder_preflight_checklist.md` 全套自检（渲染后提示词零泄露扫描、内嵌 JSON/Schema 校验、生成器防退化与随机基准假阳性核查、显存/KV-Cache 预算、按批原子落盘、幂等 `--resume`、缺臂拦截、正负冒烟对照、确定性二值无用提前止损，以及只追加保留集账本）。0 算力自检前移能少返工，但不能替代第 1 步独立审查。

## 第 1 步：打破自查盲区

1. **必须由全新独立视角来审**：若代码在本会话内刚写或大改，或触发独立盲审门禁时，**每个交付物都必须新派 `1` 个全新零先验只读 `invoke_subagent`（如 `research`）评审**（严禁复用旧子智能体，也严禁在主窗口亲自读源码或批量跑测，否则不算真正盲审），直接查原始数据流、提示词、校验器和指标汇总，避开预设叙事偏见。
2. **按真实实现核对名字**：别看函数、基线、指标或数据集名字就信以为真，须逐行读构造输入、分支路由、打分和制表代码。

## 第 2 步：五条必查对抗红线

沿以下五条红线核查整条实验流程，并写明精确 `file:line` 证据：

1. **信息隔离与零泄露**
   - 核查在线推理、校验、重试与路由路径，确认绝不读取标准答案、参考规范或事后多候选最优解（`oracle`）。
   - 核查校准/决策切分与评估集严格互斥，预测器信号独立于目标好坏/成败标签。
   - **渲染后提示词零泄露与 Schema 示例审计**：全量扫描所有实验臂最终渲染提示词，确认无标准答案或最优值原样泄露；用 `json.loads`/Schema 校验所有内嵌 JSON/结构化示例；格式占位符只留骨架示意，禁写具体数值锚点。
   - **评估集 ID 全等门禁**：烧 GPU 前须断言 `set(baseline_eval_ids) == set(frozen_main_eval_ids)`，并与唯一权威来源核对 `unique_src` / SHA-256；对不上直接报错中止（禁返回 `None`），同时把退役加载器标废或抛异常，防旧切分混入。

2. **校验器与评分器可靠性**
   - 拿“故意改坏的有效输出”（错 ID、改坏语义、违约束）测校验器，确认无漏网盲区。
   - 检查思考模型解析器：先按嵌套深度（`depth >= 1`）剥离已闭合 `<think>...</think>`（防草稿泄露并拦截未闭合内外层截断）；覆盖全角标点和 Markdown 加粗（如 `：`、`**X**`）；确保两阶段 `gen→score` 探针先剥离已输出答案行，防自回归复读。
   - **生成器防退化与双独立求解器交叉核验**：参数化或合成基准须用独立求解器交叉核对精确参考解（如原始/对偶 LP 对精确有理数或暴力解），排除平庸/短视端点退化，并限制随机或简单启发式零假设假阳性率。
   - 核查原始/抽样数据 ID 唯一性（禁重复灌入切分）并加平行翻译硬失败对齐断言（在当前目录运行 `python3 ./scripts/audit_dataset.py`，或运行 `python3 ~/.gemini/config/plugins/llm-research/skills/experiment-redline-audit/scripts/audit_dataset.py`，零依赖查单文件重复、跨切分泄露与平行对齐）。
   - **逐题记录契约**：每份 GPU 评测脚本须原子写入逐题 `*.jsonl`（含 `item_id`、`task`、`raw_output`、`parsed_answer`、`correct`、`truncated`、`tokens`、`latency_ms`），汇报汇总前断言文件非空且行数等于 `n_eval`。
   - 检查 `try ... except Exception` 不能吞掉 Bug 或埋点报错；缺评分依赖须显式报错，禁静默降级成弱评分器。

3. **基线公平性与忠实度**
   - 抓取喂给每个基线和消融的**最终完整提示词/输入**，确认任务上下文、选项、Schema 与约束完整。
   - 核查白盒表征探针/路由器是否对比**零额外成本的同次前向配对基线**（同次前向拿到的 logits/熵/margin），跨模型特征须维度兼容。
   - 代数核查安慰剂减法（如 `D(s) - D(P0)`），确保不抵消中性基线、也不因安慰剂掉分虚高抬大增益，并核实长度/格式对齐。
   - 确认基线对声明因素（模板、种子、预算）有真实响应，且名副其实而非缩水代理。
   - 已发表 SOTA 基线须查官方仓库（锁死 commit SHA 并记录与本地代理的结构差异），禁把官方名挂在简陋代理上；补跑忠实复现时，主方法一比特不差冻结，旧代理与忠实复现并列汇报。
   - **多阶段截断与预算超支披露**：两步、重试或级联基线须汇报 `any_stage_truncation_rate`、分阶段截断率、总 Token 倍率及 `actual_eval_cost - target_budget`；任一阶段紧上限下截断率 `> 10%` 时，禁把低分归因于方法失效。

4. **切分纪律、保留集账本与事后分析隔离**
   - 确认无算法、阈值或规则在偷看测试集指标后调参却当主结果在同切分汇报。任何事后修补须“修前 vs 修后”并列、标明探索性并在新保留切分重验。
   - **只追加不篡改的保留集访问账本（`只追加不篡改的保留集访问账本`）**：每次读切分须通过 `python3 ./scripts/audit_dataset.py --record-holdout --dataset-file <PATH> --split <SPLIT> --run-kind <explore|smoke|tune|confirm|final_eval>` 记入 `.research/holdout_access.jsonl`。跑验证性实验（`confirm` / `final_eval`）前先跑 `--check-holdout`；若同 SHA-256 数据曾在 `explore`/`smoke`/`tune` 碰过，脚本报 `HOLDOUT_CONTAMINATION`（退出码 `1`）拦截并拒绝追加。
   - **探索期防火墙（`探索期防火墙`）**：探索数字和事后分析不得进冻结主表/正文结论，除非显式标为探索性（可用 `./scripts/audit_paper.py claim-hygiene` 自动排查）。

5. **结果合理性与统计严谨性**
   - **算前指标、检验效能与门禁压测**：上卡前用零依赖工具 `./scripts/audit_stats.py` 对拆解指标与预注册门禁做代数和 0 算力反例验证：
     - `mcnemar`：精确配对 McNemar 二项检验（`--b01`/`--b10` 或 `--input` JSONL，可选 `--correction bonferroni --n-tests K`、`--require-significant`）；
     - `power`：Connor (1987) 配对双侧样本量估算（`--p01`、`--p10`、`--alpha`、`--power`），定确认实验规模前先算足样本；
     - `null-check`：平衡 Rademacher 符号翻转蒙特卡洛 + 精确 Clopper-Pearson 上置信区间（`--input` 或 `--diffs`、`--draws`、`--min-draws`、`--max-fpr`、`--seed`），验明零假设下假阳性受控。
   - **同口径键集合不变量与汇总表往返校验**：对比两方法或套件前先断言 `set(A.by_task.keys()) == set(B.by_task.keys())` 且每任务 `n` 一致（禁只看 `all_8tasks` 之类标签做差，必要时按任务严格交集重算），并做往返测试把汇总主 JSON 逐一核对源 JSON 各模式/字段。
   - **严格不等号与按题聚类 Bootstrap 规则**：布尔标记严格区分 `beat`（`>`）和 `non_inferior`（`>=` 加预注册 TOST）；跨 `K` 模型/模板合并同一批 `N` 道题决策时，跑 `./scripts/audit_stats.py cluster-bootstrap --input <JSONL> --treatment <ARM> --control <ARM> --expected-arms <LIST> [--non-inferiority-margin <M>]`（按 `item_id` 重采样，算 Phipson–Smyth (2010) p 值 `(k + 1) / (n_boot + 1)`，校验 `--non-inferiority-margin`，缺臂或题集不齐则报 `INCOMPLETE_MISSING_ARMS` 并退出码 `2` 拦截）。
   - **冒烟正负对照与确定性二值无用提前止损**：适用时将小样本冒烟拆成互斥的**正向对照**（`effect >= min`）和**负向/安慰剂对照**（`|effect| <= max`，`max < min`），扩量前直接基于原始输出重算打分。跑中**仅允许**对确定性二值单测通过率/可执行率阈值（`0 <= s <= n <= N`，`0 < q <= 1`）在剩余全对仍不达标时提前止损：`(s + (N - n)) / N < q`。**严禁偷看统计 p 值提前停跑**（无预注册 alpha 消耗边界禁因中期 p 值停跑）。
   - **受限显存/KV-Cache 预算与可断点续跑编排**：上卡前逐模型核对 `weights + kv_cache(batch_size, max_seq_len) + headroom <= 0.88 * VRAM`、显式锁卡（防静默卸 CPU）、OOM 自动减半批大小、清缓存前解绑调用方引用、按批原子写 `.jsonl`、幂等无重复 `--resume`、用 `--split`/`--models`/`--modes` 跑短冒烟探针，以及缺臂 `INCOMPLETE_MISSING_ARMS` 门禁。
     多账号 Google Colab GPU 执行（`colab` CLI 与 MCP 状态隔离、`G4`/`A100`/`H100` 轮换、`G4` FP64 与 `A100` TTFT 分工、`*/25` 保活、24h 备份及跨会话交接）请启用 `colab-gpu-experiment-ops` 技能。
   - **推理后端吞吐真实性**：按实际服务栈（原生 padding 生成 vs. 匹配聊天模板且落盘完整推理轨迹的 continuous-batching 引擎）核实全网格挂钟耗时。
   - **“一次带回全部失败定位信息”内置探针审计（零二轮补探原则）**：审核新 GPU 实验或 Pilot 脚本时，须核查其单次运行是否已内置轻量诊断探针并落盘至汇总 JSON——含各中继阶段保真度探针（严格仅用训练切分拟合、评估切分只读测，防泄露）、退化/坍塌与注意力熵监控、跨文档输入/输出余弦与一致率、分项损失拆解（语义答案词 vs 模板词）及接收端注意力/logits 敏感度；缺关键埋点不得放行上卡，防止“失败一次后被迫再烧一轮卡查原因”。
   - **测病灶必须自研自验（毫米级探针防失真）**：诊断问题所在绝不依赖粗粒度汇总分或未经自验的第三方脚本，**所有瓶颈定位探针须自建并接受同级反例核查**——① 位置对齐（验证注意力/logits 探针盯在真实语义答案 token 而非固定模板首缀）；② 底座同源（跨跑/跨卡对比必验同一 Stage-0 权重哈希与同一子种子题集）；③ 防捷径穿透（并用 `train_subset` 中间推理一致性与终答准确率，拆穿“终答虚高但槽位/算术 `0%`”的死记硬背）；④ 逐例交叉证伪（抽检同文档异问题 vs 同问题异文档、错配真值命中率与严格正则原文回放），避免探针口径失之毫厘导致归因谬以千里。
   - 立即标红可疑现象：基线低于随机、收益仅在合成集有而公开集消失、高截断假象、相关题目/检查点伪重复、未校正多重比较，或无预指定 TOST/非劣效边界却把 `p >= 0.05` 当“打平”。
   - **统计汇报与图表审计参考**：常见汇报陷阱（交互谬误 `A sig vs B ns != diff sig`、CI 与 PI 混淆、误差棒重叠误判、偏态/异常值敏感性、缺元数据标 `AUTHOR_INPUT_NEEDED`）与发表级图表标准见 `./references/figure_and_reporting_stats.md`。

## 第 3 步：轻量“先红后绿”反例测试

**不要**另造测试框架，直接用项目原生运行器（`pytest`、`unittest` 等）新增精简测试文件（如 `test_adversarial_redlines.py`，参考 `./examples/test_redlines_template.py` 改写）：

1. **读取埋点陷阱（防偷看答案）**：把参考答案/gold 字段包进记录任何读取或成员检查的代理对象（免疫宽泛 `except Exception`），端到端跑在线流程，断言读取次数为 0。
2. **语义破坏反例**：篡改正常样本关键语义字段，断言在线校验器和离线评分器都必须拒绝。
3. **基线提示词与可控因素断言**：调用每个基线/消融输入构造器，断言原始关键上下文保留且输出随 `template_id`/配置变化。
4. **缺失依赖立即报错检查**：用 monkeypatch 遮蔽关键评分库，断言抛出 `ImportError`/`RuntimeError`。
5. **汇总指标红旗扫描器**：扫描汇总 JSON 中的低于随机任务、合成与公开集背离、截断飙升或切分 ID 重叠。
6. **指标与门禁双反例模拟**：上 GPU 前拿真实标签跑 1 秒合成测试，验 (a) **极端阳性用例**（100% 纯效应/偏置必检出）与 (b) **带翻转噪声的配对零假设**（预注册门禁假阳性率受控，如 `<= 5–10%`），并测数据 ID 唯一性与解析器格式/截断反例（全角冒号、Markdown 加粗、未闭合 `<think>`）。
7. **评估集 ID 全等与逐题 `.jsonl` 契约**：断言加载 ID 等于冻结主集（`unique_src` 与 SHA-256 吻合）、退役加载器不可静默选中、模拟/真实运行器写出的逐题 `.jsonl` 非空且行数等于 `n_eval`。
8. **汇总器往返校验与键集合全等**：主 JSON 字段逐一核对原始模式键（如 `gen_only` vs `full_text`），算差值前验证共有任务键集合相等。
9. **提示词零泄露、内嵌 JSON、生成器零假设与续跑一致性**：用 `./examples/test_redlines_template.py` 扫渲染提示词无答案/最优值泄露、验证内嵌 JSON 可解析、测嵌套 `<think>` 边界、测生成器零假设 FP 上限，并验证 `--resume` 幂等。
10. **理论四证人与真实调用守卫**：
    - **四项可证伪理论证人（`check_theory_four_witnesses`）**：理论宣称须用平实非套话证齐四项：(1) `minimal_positive`（最小非平凡用例通过）；(2) `nonzero_nuisance` + `sensitivity_control`（施加真非零干扰并证非零灵敏度差值，禁零噪声混过）；(3) `boundary_or_limit`（极端/边界表现正确）；(4) `premise_removal` + `mechanism`（撤前提必败并写清失败机理，禁“恒真”/`tautology`/`always true` 空话）。
    - **真实调用核验（`check_tests_reference_symbols` 与 `ImplementationCallGuard`）**：用 `check_tests_reference_symbols`（AST 可达调用检查，忽略 `if False:` 死分支与局部桩）及运行时 `ImplementationCallGuard` / `ImplementationCallGuard.patch(...)`（动态模块或 `assert_called(min_calls=1)`），防测试调空壳 mock 却没测到真代码。

**先红后绿原则**：每次为疑似或刚修的缺陷补反例测试，须先亲眼看到它在故障代码上**跑出红灯（FAIL）**，再认可修好后的绿灯。

## 第 4 步：结构化放行 / 拦截交付物

> **独立盲审门禁硬要求**：由独立盲审会话签发以下 `GO` / `CONDITIONAL` / `STOP & FIX` 交付物前，该待审交付物**必须由每次新派的 `1` 个全新零先验只读 `invoke_subagent` 完成独立核查**（严禁复用旧子智能体或主窗口直审，否则不算真正盲审）。

简明汇报结果，零吹嘘、零含糊兜底：

1. **最终结论（Verdict）**：明确给出 `GO`、`CONDITIONAL (reframe claims)` 或 `STOP & FIX`。
2. **P0 / P1 问题清单表**：列出严重级别、根本问题、精确 `file:line` 引用及对论文主张的具体影响。
3. **已实测的测试与扫描证据**：列出实跑命令与观察到的输出（如 `8 failed, 1 passed` -> `9 passed`）。
4. **最小化修复顺序**：先排**0 算力修复**（修 Bug、重划互斥切分、重评分、诚实命名、收窄宣称），再决定是否重跑 GPU。
5. **五维泛化性披露表（`五维泛化性披露表`）**：每份 `GO` / `CONDITIONAL` 交付物（对应 `rules/AGENTS.md` 评估原则 5）须如实披露实测范围与未测边界，禁把未测格子吹成普遍成立：

   | 维度（Dimension） | 状态（`已实测 (run_id)` / `未知 (unknown)`） | 已测范围或未测边界说明 |
   | :--- | :--- | :--- |
   | `model_family`（模型家族） | 例如 `已实测 (run_20261203)` 或 `未知 (unknown)` | 列出已测模型家族，并写明未测家族 |
   | `architecture`（架构） | 例如 `已实测 (...)` 或 `未知 (unknown)` | 写清已测与未测架构（Dense/MoE/encoder-decoder） |
   | `scale`（参数规模） | 例如 `已实测 (...)` 或 `未知 (unknown)` | 写清已测参数范围与未测规模区间 |
   | `task`（任务类型） | 例如 `已实测 (...)` 或 `未知 (unknown)` | 写清已测任务领域/题型与未验证领域 |
   | `deployment`（部署与推理条件） | 例如 `已实测 (...)` 或 `未知 (unknown)` | 写清推理引擎、量化、提示词/预算区间与未测配置 |

6. **Notion 同步（如已配置）**：若启用了 Notion 科研笔记本（见 `../research-novelty-and-framing-audit/references/notion_workspace_blueprint.md`），在 `研究工作日志与成果库` 追加带 `YYYY-MM-DD HH:mm` 时间戳的编号行，记录结论、P0/P1 摘要与实跑输出（Smoke/Pilot/Full 同步记入 `实验与消融记录库`）。

## 第 5 步：成稿与产出收口门禁

修复、重构或补跑基线后，签字放行前须跑通 `./scripts/audit_paper.py` 全部门禁（显式加 `--json` 返回有限值 `allow_nan=False` JSON 替代 `[PASS]`/`[FAIL]`；退出码：`0` 通过或仅警告，`1` 违规或 `--strict` 下有警告——`bib-check`、`svg-layout-check`、`pdf-text-check`、`fig-lint`、`consistency-sweep` 支持 `--strict`，`tex-sync` 用 `--strict-table-numbers`——`2` 为输入或网络错误）：

1. **`.tex` 同步与黑名单（`tex-sync`）**：
   `python3 ./scripts/audit_paper.py tex-sync --metrics <METRICS_JSON> --write-macros <MACROS_TEX> --tex-files <TEX...> --withdrawn-numbers <OLD...> --blacklist TODO,pending,TBD [--strict-table-numbers]`
   由核验 JSON 重生成宏；禁留 `TODO`/`pending`/`TBD`、撤回数字和未套宏手填单元格。
2. **参考文献与 CrossRef DOI（`bib-check`）**：
   - 离线：`python3 ./scripts/audit_paper.py bib-check --bib <REF_BIB> --tex-files <TEX...>`（查括号平衡、无重复/缺引，再跑 `biber` + `pdflatex`）。
   - 在线/夹具：`python3 ./scripts/audit_paper.py bib-check --bib <REF_BIB> [--tex-files <TEX...>] --verify-doi [--timeout 10] [--offline-fixture PATH.json] [--strict]`（配 `--verify-doi` 时 `--tex-files` 可省；剥离 `https://doi.org/`/`doi:`；跳过无 DOI 的 arXiv/OpenReview；404、标题/作者不符、年份差 `>= 2` 报错；`±1` 年警告）。
3. **图表、版式、PDF 字体与绘图 Lint**（见 `./references/figure_and_reporting_stats.md`）：
   - `svg-check --metrics <METRICS_JSON> --svg-files <SVG...> [--tol 1e-6]`：按 `1e-6` 容差核对图中标注数值与 `metrics.json`。
   - `svg-layout-check --svg-files <SVG...> [--max-width-mm 183] [--min-font-pt 5.0] [--max-font-pt 7.0] [--strict]`：拦截 `<!doctype`、`<script>`、`<foreignObject>`、外部引用、超宽（`> 183mm`）、小于 `5.0pt`（`min-font-pt`）字号及越界锚点；渐变、滤镜、空 `<text>`、大于 `7.0pt`（`max-font-pt`）及缺单位发警告。
   - `pdf-text-check --pdf-files <PDF...> [--min-font-pt 5.0] [--max-font-pt 7.0] [--check-spacing] [--strict]`：查普通流与 `FlateDecode` PDF 流的物理字号（`Tf`/`Tm`/`cm`，范围 `5.0pt`–`7.0pt`）。
   - `fig-lint --py-files <PY...> [--strict]`：AST 查语法、彩虹色图、不规范矢量字体、`< 300 DPI`、缺误差棒、未保护 `np.interp`、未记录丢弃及仅导 PNG。
4. **一致性与表述洁癖（`consistency-sweep`、`claim-hygiene` + `五维泛化性披露表`）**：
   - `consistency-sweep --files <TEX_OR_MD...> [--strict]`：查末尾补零漂移（`8.26` vs `8.260`）、`this study`/`this work` 或 `SD`/`Std` 混用、长度/时间单位混用（`8.26` vs `8.258` 警告）。
   - 跑 `./scripts/audit_paper.py claim-hygiene` 全部三种模式：
     - `--exploration-firewall --explore-files <EXPLORE...> --frozen-files <TEX...>`（可选 `--exempt-numbers`/`--bib-text`）：禁探索期 3+ 位有效数字漏入冻结正文；
     - `--check-exploratory-labels --draft-files <DRAFT...> --keys <KEY...>`：确保事后/探索键标明探索性（`探索性结果` / `标为探索性` / `exploratory`），禁冒充主结果；
     - `--check-vague-words --files <FILES...>`（按需）：标出无统计支撑的空泛词（`strong`/`weak`/`hard`/`easy` 或无依据 `显著提升`）。
   确认稿件/报告含与第 4 步一致的**五维泛化性披露表（`五维泛化性披露表`）**。
5. **人工盲审包问责**：待审 CSV 配只读 `--check-status` 与严格报错 `--score`，防未填评分静默通过或猜填。
6. **零环境变量全仓 CPU `pytest`**：用纯 `pytest`（禁手拼 `PYTHONPATH`）跑全仓 CPU 测试，确认无过时路径及文档外静默跳过。
