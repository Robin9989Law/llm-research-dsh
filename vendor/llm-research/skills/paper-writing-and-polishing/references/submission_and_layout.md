# 首次投稿清单、数据代码可用性与 LaTeX 排版指南

本参考在准备首次投稿打包、撰写数据与代码可用性声明、排查 LaTeX 编译与版面问题，或运行全稿一致性审计前按需读取。

---

## 一、首次投稿打包清单（Initial Submission）

> **边界提醒**：本节仅负责同行评审前的**首次投稿材料**；收到审稿意见后的修回信、Rebuttal 与逐点回复请切换至 `mock-review-and-rebuttal`。

### 1. 交付物核对矩阵与放行分级

按目标会刊（NeurIPS / ICML / ICLR / ACL / Nature 系列等）实际指南核对每项状态（必选 / 可选 / 不适用）：

1. **正文手稿与匿名版检查**：若会刊实行双盲评审，必须彻底清除作者姓名、单位、基金号、致谢、个人/实验室 GitHub 主页链接、自引暴露词（如 `"in our previous work"` 改为第三人称）及 PDF 作者元数据。
2. **Title Page（若单独提交）**：全标题与短标题、作者最终排序、单位编号、通讯作者邮箱与 ORCID、共一/共同通讯说明、字数与图表数量统计。
3. **初次投稿 Cover Letter（非修回信）**：先核实目标会刊是否要求或接受 Cover Letter；通常控制 **250–400 词**，不重复粘贴摘要，不使用 `"the first"`/`"unprecedented"` 等空洞词或借名家背书，只写清：研究解决的问题与核心发现、关键支撑证据、为何契合该会刊读者群，以及必须的原创性与合规声明。
4. **Highlights / 意义摘要（如要求）**：3–5 条要点，每条只说一个有定量支撑的具体发现。
5. **合规声明块（Declarations）**：按事实分块准备——CRediT 作者贡献、利益冲突、基金资助编号、致谢、伦理审批/知情同意、预印本与同期在投/会议扩展版本披露（如期刊版相对于顶会版本的实质新增内容说明）、AI 使用声明。
6. **推荐/回避审稿人（如要求）**：必须请作者核实官方机构邮箱与最新单位，确认近期无合著、同单位、师生或密切合作冲突；回避审稿人须写客观事实理由，不做人身评价。
7. **就绪状态分级**：
   - `ready`：所有必需文件与事实均已提供并交叉核对无误；
   - `ready_with_author_checks`：文本已齐备，但仍有 `[AUTHOR_INPUT_NEEDED: ...]` 需作者拍板；
   - `blocked`：缺失关键伦理批件、作者授权、数据权限或核心证据。

---

## 二、ML/LLM 数据与代码可用性声明清单

提炼自数据共享规范，撰写或审核任何 ML/LLM 论文的数据与代码声明时逐条核对：

1. **严禁空写 `"available upon request"`**：不能用“应合理请求提供”敷衍过关；除非存在明确的法律、隐私伦理、商业许可或第三方授权限制，且此时**必须写明限制原因、数据访问委员会/联系人、申请路径与审批条件**，并尽可能公开元数据或脱敏示例。
2. **严禁编造标识符**：绝不猜测或捏造 DOI、登录号（accession）、仓库链接、开源协议（license）或解禁日期；尚未生成的持久化链接一律标为 `[AUTHOR_INPUT_NEEDED: ...]`。
3. **数据与代码分开成节**：如目标刊物（如 Nature MI 或顶会 Artifact 规范）要求，在参考文献之前分别设 `Data availability` 与 `Code availability` 独立小节，不要混为一谈。
4. **自产数据与复用数据显式拆分**：写清哪些数据集/评测基准由本研究新生成（含仓库与 DOI/链接），哪些复用自第三方公开库（写明名称、版本号/发布日期、来源 DOI/URL 及引用），防止归属混淆。
5. **保障审稿人可访问性**：双盲投稿提供匿名化代码与数据快照（如匿名仓库链接或补充压缩包），定稿阶段替换为带 DOI 的永久公共仓库（如 Zenodo、Hugging Face、Figshare 或学科专用库），而非仅挂个人网页。
6. **附齐 ML 可复现元数据**：说明入口运行命令、依赖环境锁定、关键超参/提示模板与随机种子说明；若使用闭源 API 模型，写明精确模型版本快照与调用日期。

---

## 三、LaTeX 编译日志排错与浮动体排版

**黄金法则：改 `.tex` → 编译 → 渲染页面截图/缩略拼版（contact sheet）→ 目视复核**，绝不靠盲看 `.tex` 源码判断版面。

### 1. 编译日志三大核心告警排查

| 日志告警信号 | 常见根因 | 优先修复动作 |
| :--- | :--- | :--- |
| `Float too large for page by Xpt` | 图 + 图注总高度超出 `\textheight` | 超出 `< 5 pt` 时先微调子图间距 `\vspace` 或把宽度缩 `2%`；超出较大时回源头脚本调整高宽比，勿强行压扁 |
| `Overfull \vbox` / `Overfull \hbox` | 浮动体强用 `[H]` 顶出页底，或长公式/宽表越出栏宽 | 改配 `\clearpage`+合页尺寸，或给宽表加 `\resizebox`/`tabularx` 换行 |
| `Reference ... undefined` / `Citation ... undefined` | 交叉引用或参考文献编译轮次不足 | 走完整 `pdflatex -> biber/bibtex -> pdflatex -> pdflatex`；涉及 `xr-hyper` 外部引用时，先编 SI 再编正文两次 |

### 2. 浮动体松散、宽扁图与标题孤立治理

- **解决纯浮动体页松散留大白边**：在导言区覆盖 LaTeX 默认的弹性居中胶水，改为**顶对齐**（让剩余空白自然留在页尾）：
  ```latex
  \makeatletter
  \setlength{\@fptop}{0pt}
  \setlength{\@fpsep}{14pt}
  \setlength{\@fpbot}{0pt plus 1fil}
  \makeatother
  \renewcommand{\topfraction}{0.95}
  \renewcommand{\bottomfraction}{0.95}
  \renewcommand{\textfraction}{0.06}
  \renewcommand{\floatpagefraction}{0.80}
  ```
- **宽扁图（如 3:1 横向柱状图）填不满竖版页**：LaTeX 无法在不失真的前提下拉高宽图，**必须回源头绘图脚本调高 `figsize` 高度（目标宽高比约 `1.9:1–2.2:1`）**。注意：只改补充材料分支、先按原尺寸重跑做像素一致性校验、且记住**落纸字体大小取决于显示宽度而非高度**。除非实在无法拆排，否则不将图表强行横排旋转（`sidewaysfigure`）。
- **防止章节标题“空降”而图甩到几页后**：不要给每一节盲目加 `\clearpage`（容易产生大量半空页）。对于多图补充材料章节，将 `\clearpage + \section + 简短导语 + \begin{figure}[H]` 打包为整页单元（保证总高度 ≤ 可用版心高度），并同步用 `[H]` 固定前一节的末尾大图；如使用 `\usepackage[section]{placeins}` 防止跨节浮动堆积，仍须配合控制单图高度。
- **多子图宁竖堆不硬塞**：宽幅面板优先在 `[p]` 专用浮动页上做单栏纵向堆叠（`a` 在 `b` 上），比 `2×2` 并排字号更大、读起来更清晰。衡量版面好坏看**每页充实度与无孤立标题**，而不是盲目追求最少页数。

---

## 四、全稿自动化体检命令（`audit_paper.py`）

在终稿打包或任何数据/正文修改后，运行 `skills/experiment-redline-audit/scripts/audit_paper.py`（均支持 `--json` 输出紧凑结果）：

```bash
# 1. 全文数字精度、自指词、SD缩写与同量异单位一致性扫描（--strict 时 warning 也拦停）
python3 skills/experiment-redline-audit/scripts/audit_paper.py consistency-sweep \
  --files main.tex appendix.tex --strict --json

# 2. 数值宏同步 + 已撤回旧数字拦截 + 残留占位符扫描
python3 skills/experiment-redline-audit/scripts/audit_paper.py tex-sync \
  --metrics results/metrics.json --write-macros generated/numbers.tex \
  --tex-files main.tex appendix.tex --withdrawn-numbers 84.1 --blacklist TODO,pending,TBD --strict-table-numbers --json

# 3. 参考文献语法、引用完整性与 CrossRef DOI 真实性核验
python3 skills/experiment-redline-audit/scripts/audit_paper.py bib-check \
  --bib refs.bib --tex-files main.tex --verify-doi --json

# 4. 探索期数字防回流防火墙与模糊词扫描
python3 skills/experiment-redline-audit/scripts/audit_paper.py claim-hygiene \
  --exploration-firewall --explore-files notes/explore.md --frozen-files main.tex --json
```

若本轮修改了插图或绘图脚本，同时运行 `svg-layout-check`、`pdf-text-check` 与 `fig-lint` 核验矢量字体与落纸字号。
