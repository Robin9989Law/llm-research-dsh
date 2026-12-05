import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  type McpUiHostCapabilities,
  type McpUiHostContext,
} from '@modelcontextprotocol/ext-apps/app-with-deps';

type TabKey = 'overview' | 'stages' | 'precompute' | 'audits' | 'anomalies';
type MatrixViewKey = 'precompute' | 'redline';

interface KnownProjectItem {
  name?: string;
  project_root?: string;
  last_seen?: string;
}

interface StageMilestone {
  id?: string;
  label?: string;
  artifact_hint?: string;
  status?: string;
  evidence?: string;
}

interface StageStep {
  id?: string;
  step?: number;
  step_id?: string;
  label?: string;
  name?: string;
  status?: string;
  signals?: string[];
  milestones?: StageMilestone[];
}

interface PrecomputeFlatItem {
  arm: string;
  shard: string;
  status: string;
  input_fingerprint?: string;
  artifact_path?: string;
  manifest_path?: string;
  size_bytes?: number | null;
  mtime?: string | null;
  line_count?: number | null;
  reason?: string;
}

interface RedlineTile {
  key?: string;
  id?: string;
  label?: string;
  status?: string;
  detail?: string;
}

interface TimelineEvent {
  timestamp?: string;
  auditor?: string;
  subcommand?: string | null;
  label?: string;
  status?: string;
  passed?: boolean | null;
  returncode?: number;
  violations_count?: number;
  warnings_count?: number;
}

interface AuthorNeededItem {
  file?: string;
  line?: number;
  kind?: string;
  snippet?: string;
}

interface StoredAuditRecord {
  ok?: boolean;
  auditor?: string;
  subcommand?: string | null;
  returncode?: number;
  timestamp?: string;
  project_root?: string;
  source?: string;
  report?: Record<string, unknown> | null;
  error?: string;
}

interface HoldoutRecentEntry {
  dataset_sha256_prefix?: string;
  split?: string;
  run_kind?: string;
  timestamp?: string;
  note?: string;
}

interface HoldoutInfo {
  status?: string;
  ledger_path?: string;
  entries_count?: number;
  sealed_splits?: string[];
  contaminated_hashes?: string[];
  recent_entries?: HoldoutRecentEntry[];
}

interface AnomalyRecord {
  format?: string;
  source_file?: string;
  timestamp?: string;
  step_or_arm?: string;
  anomaly_type?: string;
  severity?: string;
  status?: string;
  symptom?: string;
  vram_or_exit_code?: string;
  suspected_cause?: string;
  action_taken?: string;
  impact?: string;
  invalidated_outputs?: string;
  notes?: string;
}

interface DashboardOverview {
  bound?: boolean;
  project_root?: string | null;
  project_name?: string;
  active_tab?: TabKey;
  updated_at?: string;
  message?: string;
  known_projects?: Array<string | KnownProjectItem>;
  cards?: {
    stage?: {
      current_stage?: string;
      current_label?: string;
      label?: string;
      active_count?: number;
      done_count?: number;
      total_stages?: number;
      open_redlines?: number;
      trend?: number[];
      milestones_done?: number;
      milestones_total?: number;
      steps?: StageStep[];
      stages_summary?: StageStep[];
    };
    precompute?: {
      total_entries?: number;
      reusable_count?: number;
      invalidated_count?: number;
      missing_count?: number;
      locked_count?: number;
    };
    audits?: {
      total_reports?: number;
      passed_count?: number;
      failed_count?: number;
      warning_count?: number;
      author_needed_count?: number;
      holdout_status?: string;
    };
  };
  matrix?: {
    precompute_arms?: PrecomputeFlatItem[];
    redline_grid?: RedlineTile[];
  };
  timeline?: TimelineEvent[];
  anomalies_count?: number;
}

interface DetailsBundle {
  stages?: StageStep[];
  precompute_entries?: PrecomputeFlatItem[];
  audit_reports?: Record<string, StoredAuditRecord>;
  author_needed_items?: AuthorNeededItem[];
  anomalies?: AnomalyRecord[];
  holdout?: HoldoutInfo;
}

interface DetailsEnvelope {
  bound?: boolean;
  tab?: TabKey;
  snapshot?: DashboardOverview;
  details?: DetailsBundle;
}

interface CpuAuditResult {
  ok?: boolean;
  auditor?: string;
  subcommand?: string | null;
  returncode?: number;
  timestamp?: string;
  project_root?: string;
  report?: Record<string, unknown> | null;
  stdout_truncated?: boolean;
  stderr_truncated?: boolean;
  cached_path?: string;
  cached_at?: string;
  error?: string;
  stderr?: string;
}

const TAB_ITEMS: Array<{ key: TabKey; label: string }> = [
  { key: 'overview', label: '总览' },
  { key: 'stages', label: '阶段进度' },
  { key: 'precompute', label: '显卡预计算' },
  { key: 'audits', label: '体检明细' },
  { key: 'anomalies', label: '异常记录' },
];

const DEFAULT_STAGE_STEPS: StageStep[] = [
  { id: '1_novelty', step: 1, label: '1 立题查新', status: 'pending' },
  { id: '2_experiment', step: 2, label: '2 跑卡实验', status: 'pending' },
  { id: '3_writing', step: 3, label: '3 写 .tex 稿', status: 'pending' },
  { id: '4_review', step: 4, label: '4 模拟审稿', status: 'pending' },
];

const DEFAULT_REDLINE_TILES: RedlineTile[] = [
  { key: 'data_isolation', label: '数据隔离', status: 'unrun', detail: '未运行' },
  { key: 'stats_power', label: '统计功效', status: 'unrun', detail: '未运行' },
  { key: 'bib_doi', label: '引用/DOI', status: 'unrun', detail: '未运行' },
  { key: 'figure_svg', label: '图字号/SVG', status: 'unrun', detail: '未运行' },
  { key: 'consistency', label: '数字一致性', status: 'unrun', detail: '未运行' },
  { key: 'paper_card', label: '精读卡', status: 'unrun', detail: '未运行' },
  { key: 'rebuttal', label: 'Rebuttal', status: 'unrun', detail: '未运行' },
];

const DEFAULT_TIMELINE_AUDITORS = [
  'audit_dataset',
  'audit_stats',
  'audit_paper',
  'audit_paper_card',
  'audit_rebuttal',
];

const SVG_NS = 'http://www.w3.org/2000/svg';

const state: {
  overview: DashboardOverview | null;
  details: DetailsBundle;
  loadedTabs: Partial<Record<TabKey, boolean>>;
  activeTab: TabKey;
  matrixView: MatrixViewKey;
  inspectorText: string;
  loading: boolean;
  detailLoading: boolean;
  auditRunning: boolean;
  lastAuditRun: CpuAuditResult | null;
  banner: { kind: 'ok' | 'warn' | 'error'; text: string } | null;
  hostCaps: McpUiHostCapabilities | undefined;
} = {
  overview: null,
  details: {},
  loadedTabs: {},
  activeTab: 'overview',
  matrixView: 'precompute',
  inspectorText: '悬停或点击上方任意方格，查看指纹、状态或异常详情。',
  loading: true,
  detailLoading: false,
  auditRunning: false,
  lastAuditRun: null,
  banner: null,
  hostCaps: undefined,
};

const app = new App({ name: '科研看板', version: '0.12.0' }, {});

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs?: Record<string, string>,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, v);
    }
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs?: Record<string, string>,
): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, v);
    }
  }
  return node;
}

function createLockSvg(size = 11): SVGSVGElement {
  const svg = svgEl('svg', {
    width: String(size),
    height: String(size),
    viewBox: '0 0 16 16',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.appendChild(
    svgEl('rect', {
      x: '3',
      y: '7',
      width: '10',
      height: '7',
      rx: '1.5',
      stroke: 'currentColor',
      'stroke-width': '1.5',
    }),
  );
  svg.appendChild(
    svgEl('path', {
      d: 'M5.5 7V5a2.5 2.5 0 0 1 5 0v2',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linecap': 'round',
    }),
  );
  return svg;
}

function createBrandSvg(): SVGSVGElement {
  const svg = svgEl('svg', {
    width: '15',
    height: '15',
    viewBox: '0 0 16 16',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.appendChild(svgEl('rect', { x: '2', y: '2', width: '5', height: '5', rx: '1.2', fill: 'currentColor' }));
  svg.appendChild(svgEl('rect', { x: '9', y: '2', width: '5', height: '5', rx: '1.2', fill: 'currentColor', opacity: '0.6' }));
  svg.appendChild(svgEl('rect', { x: '2', y: '9', width: '5', height: '5', rx: '1.2', fill: 'currentColor', opacity: '0.6' }));
  svg.appendChild(svgEl('rect', { x: '9', y: '9', width: '5', height: '5', rx: '1.2', fill: 'currentColor', opacity: '0.35' }));
  return svg;
}

function createCardIconSvg(kind: 'stage' | 'gpu' | 'audit'): SVGSVGElement {
  const svg = svgEl('svg', {
    width: '16',
    height: '16',
    viewBox: '0 0 16 16',
    fill: 'none',
    'aria-hidden': 'true',
  });
  if (kind === 'stage') {
    svg.appendChild(
      svgEl('path', {
        d: 'M2.5 11.5L6 8l2.5 2.5L13.5 5',
        stroke: 'currentColor',
        'stroke-width': '1.6',
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round',
      }),
    );
    svg.appendChild(
      svgEl('path', {
        d: 'M10.5 5h3v3',
        stroke: 'currentColor',
        'stroke-width': '1.6',
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round',
      }),
    );
  } else if (kind === 'gpu') {
    svg.appendChild(svgEl('rect', { x: '3', y: '3', width: '10', height: '10', rx: '2', stroke: 'currentColor', 'stroke-width': '1.5' }));
    svg.appendChild(svgEl('rect', { x: '6', y: '6', width: '4', height: '4', rx: '0.8', fill: 'currentColor' }));
  } else {
    svg.appendChild(
      svgEl('path', {
        d: 'M8 2L13.5 4.2v3.6c0 3.2-2.3 5.5-5.5 6.3-3.2-.8-5.5-3.1-5.5-6.3V4.2L8 2z',
        stroke: 'currentColor',
        'stroke-width': '1.5',
        'stroke-linejoin': 'round',
      }),
    );
    svg.appendChild(
      svgEl('path', {
        d: 'M5.8 8.1l1.5 1.5 3-3.1',
        stroke: 'currentColor',
        'stroke-width': '1.5',
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round',
      }),
    );
  }
  return svg;
}

function createSparklineSvg(values: number[] | undefined, color: string, uid: string): SVGSVGElement {
  const pts = values && values.length >= 2 ? values : [0, 0, 0, 0];
  const w = 220;
  const h = 36;
  const pad = 3;
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const span = max - min || 1;

  const coords = pts.map((val, idx) => {
    const x = pad + (idx / Math.max(1, pts.length - 1)) * (w - pad * 2);
    const y = h - pad - ((val - min) / span) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const lineD = `M ${coords.join(' L ')}`;
  const areaD = `${lineD} L ${(w - pad).toFixed(1)},${h} L ${pad.toFixed(1)},${h} Z`;

  const svg = svgEl('svg', {
    class: 'sparkline-box',
    viewBox: `0 0 ${w} ${h}`,
    preserveAspectRatio: 'none',
    'aria-hidden': 'true',
  });
  const defs = svgEl('defs');
  const grad = svgEl('linearGradient', { id: `grad-${uid}`, x1: '0', y1: '0', x2: '0', y2: '1' });
  grad.appendChild(svgEl('stop', { offset: '0%', 'stop-color': color, 'stop-opacity': '0.22' }));
  grad.appendChild(svgEl('stop', { offset: '100%', 'stop-color': color, 'stop-opacity': '0.01' }));
  defs.appendChild(grad);
  svg.appendChild(defs);

  svg.appendChild(svgEl('path', { d: areaD, fill: `url(#grad-${uid})` }));
  svg.appendChild(
    svgEl('path', {
      d: lineD,
      fill: 'none',
      stroke: color,
      'stroke-width': '1.7',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
    }),
  );
  return svg;
}

function extractPayload<T extends object>(result: unknown): T | null {
  if (!result || typeof result !== 'object') return null;
  const rec = result as Record<string, unknown>;
  if (rec.structuredContent && typeof rec.structuredContent === 'object') {
    return rec.structuredContent as T;
  }
  if (Array.isArray(rec.content)) {
    for (const block of rec.content) {
      if (block && typeof block === 'object' && (block as Record<string, unknown>).type === 'text') {
        const txt = (block as Record<string, unknown>).text;
        if (typeof txt === 'string' && txt.trim().startsWith('{')) {
          try {
            return JSON.parse(txt) as T;
          } catch {
            // ignore non-JSON summary text
          }
        }
      }
    }
  }
  return null;
}

function unwrapDashboardPayload(raw: unknown): {
  snapshot: DashboardOverview | null;
  details: DetailsBundle | null;
  tab: TabKey | null;
} {
  if (!raw || typeof raw !== 'object') {
    return { snapshot: null, details: null, tab: null };
  }
  const rec = raw as DetailsEnvelope & DashboardOverview;
  const snapshot =
    rec.snapshot && typeof rec.snapshot === 'object'
      ? rec.snapshot
      : typeof rec.bound === 'boolean' || rec.cards
        ? (rec as DashboardOverview)
        : null;
  const details = rec.details && typeof rec.details === 'object' ? rec.details : null;
  const rawTab = rec.tab || snapshot?.active_tab;
  const tab =
    typeof rawTab === 'string' && TAB_ITEMS.some((t) => t.key === rawTab) ? (rawTab as TabKey) : null;
  return { snapshot, details, tab };
}

function extractErrorText(result: unknown): string {
  if (!result || typeof result !== 'object') return '工具调用返回未知错误。';
  const rec = result as Record<string, unknown>;
  if (Array.isArray(rec.content)) {
    const parts: string[] = [];
    for (const block of rec.content) {
      if (block && typeof block === 'object') {
        const txt = (block as Record<string, unknown>).text;
        if (typeof txt === 'string' && txt.trim()) parts.push(txt.trim());
      }
    }
    if (parts.length > 0) return parts.join(' ');
  }
  return '工具执行失败，请检查工作区路径或服务日志。';
}

function normalizeKnownProjects(
  raw: DashboardOverview['known_projects'],
): Array<{ path: string; label: string }> {
  if (!Array.isArray(raw)) return [];
  const out: Array<{ path: string; label: string }> = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.trim()) {
      const seg = item.split('/').filter(Boolean).pop() || item;
      out.push({ path: item, label: `${seg} (${item})` });
    } else if (item && typeof item === 'object') {
      const p = item.project_root || '';
      if (p) {
        const name = item.name || p.split('/').filter(Boolean).pop() || p;
        out.push({ path: p, label: `${name} (${p})` });
      }
    }
  }
  return out;
}

const STATUS_LABEL_WORDS = new Set([
  '未开始',
  '进行中',
  '已完成',
  '已过关',
  '有提醒',
  '待修',
  '通过',
  '部分完成',
]);

function getStageTitle(st: StageStep, idx: number): string {
  if (st.name && !STATUS_LABEL_WORDS.has(st.name.trim())) return st.name;
  if (st.label && !STATUS_LABEL_WORDS.has(st.label.trim())) return st.label;
  return DEFAULT_STAGE_STEPS[idx]?.label || `阶段 ${idx + 1}`;
}

function mapStageStatus(
  st: StageStep,
): { cls: string; text: string; key: 'done' | 'active' | 'fail' | 'pending' } {
  const s = (st.status || '').toLowerCase();
  if (s === 'done' || s === 'completed' || s === 'pass' || s === 'passed') {
    return { cls: 'ok', text: '已完成', key: 'done' };
  }
  if (s === 'active' || s === 'in_progress' || s === 'running' || s === 'warn' || s === 'partial') {
    return { cls: 'accent', text: '进行中', key: 'active' };
  }
  if (s === 'fail' || s === 'failed' || s === 'error') {
    return { cls: 'bad', text: '待修', key: 'fail' };
  }
  return { cls: 'muted', text: '未开始', key: 'pending' };
}

function mapMilestoneStatus(
  status: string | undefined,
): { cls: string; dotCls: string; text: string; key: 'done' | 'warn' | 'fail' | 'pending' } {
  const s = (status || '').toLowerCase();
  if (s === 'done' || s === 'pass' || s === 'passed' || s === 'completed' || s === 'ok') {
    return { cls: 'ok', dotCls: 'ok', text: '已过关', key: 'done' };
  }
  if (s === 'warn' || s === 'warning' || s === 'partial' || s === 'active' || s === 'in_progress') {
    return { cls: 'warn', dotCls: 'warn', text: '有提醒', key: 'warn' };
  }
  if (s === 'fail' || s === 'failed' || s === 'error' || s === 'violation' || s === 'blocked') {
    return { cls: 'bad', dotCls: 'bad', text: '待修', key: 'fail' };
  }
  return { cls: 'muted', dotCls: 'muted', text: '未开始', key: 'pending' };
}

function extractStagesList(ov: DashboardOverview): StageStep[] {
  if (Array.isArray(state.details.stages) && state.details.stages.length > 0) {
    return state.details.stages;
  }
  if (Array.isArray(ov.cards?.stage?.steps) && ov.cards.stage.steps.length > 0) {
    return ov.cards.stage.steps;
  }
  if (Array.isArray(ov.cards?.stage?.stages_summary) && ov.cards.stage.stages_summary.length > 0) {
    return ov.cards.stage.stages_summary;
  }
  return DEFAULT_STAGE_STEPS;
}

function computeMilestoneStats(
  ov: DashboardOverview,
  stagesList: StageStep[],
): {
  done: number;
  warn: number;
  fail: number;
  pending: number;
  total: number;
  hasExplicitOrItems: boolean;
  labelText: string;
} {
  const allMilestones = stagesList.flatMap((st) => (Array.isArray(st.milestones) ? st.milestones : []));
  let done = 0;
  let warn = 0;
  let fail = 0;
  let pending = 0;
  for (const m of allMilestones) {
    const k = mapMilestoneStatus(m.status).key;
    if (k === 'done') done += 1;
    else if (k === 'warn') warn += 1;
    else if (k === 'fail') fail += 1;
    else pending += 1;
  }

  const stageCard = ov.cards?.stage;
  const hasCardNums =
    typeof stageCard?.milestones_done === 'number' || typeof stageCard?.milestones_total === 'number';
  const hasItems = allMilestones.length > 0;
  const finalDone = typeof stageCard?.milestones_done === 'number' ? stageCard.milestones_done : done;
  const finalTotal =
    typeof stageCard?.milestones_total === 'number'
      ? stageCard.milestones_total
      : hasItems
        ? allMilestones.length
        : 12;

  const hasExplicitOrItems = hasCardNums || hasItems;
  const labelText = hasExplicitOrItems
    ? `里程碑交付物 ${finalDone} / ${finalTotal} 已过关`
    : `里程碑交付物 0 / ${finalTotal} 待同步`;

  return {
    done: finalDone,
    warn,
    fail,
    pending,
    total: finalTotal,
    hasExplicitOrItems,
    labelText,
  };
}

function mapStatusText(status: string | undefined): { cls: string; text: string } {
  const s = (status || '').toLowerCase();
  if (s === 'reusable') {
    return { cls: 'ok', text: '可复用' };
  }
  if (s === 'invalidated' || s === 'stale' || s === 'expired' || s === 'mismatch') {
    return { cls: 'bad', text: '已失效' };
  }
  if (s === 'locked' || s === 'sealed') {
    return { cls: 'muted', text: '已封存' };
  }
  if (s === 'missing' || s === 'unrun' || s === 'pending' || s === 'uninitialized') {
    return { cls: 'muted', text: s === 'unrun' ? '未运行' : s === 'uninitialized' ? '未初始化' : '未开始' };
  }
  if (s === 'pass' || s === 'passed' || s === 'ok' || s === 'clean' || s === 'done' || s === 'completed') {
    return { cls: 'ok', text: s === 'clean' ? '封存完好' : '通过' };
  }
  if (s === 'warn' || s === 'warning' || s === 'in_progress' || s === 'active' || s === 'running' || s === 'partial') {
    return { cls: 'warn', text: s === 'in_progress' || s === 'active' ? '进行中' : '提醒' };
  }
  if (
    s === 'fail' ||
    s === 'failed' ||
    s === 'violation' ||
    s === 'error' ||
    s.includes('contam') ||
    s === 'malformed_ledger' ||
    s === 'ledger_unsafe'
  ) {
    return { cls: 'bad', text: s.includes('contam') ? '疑似泄露' : s === 'error' ? '异常' : '违规' };
  }
  if (s === 'author_input_needed' || s === 'evidence needed') {
    return { cls: 'warn', text: '待人工补填' };
  }
  return { cls: 'muted', text: '未开始' };
}

function summarizeReportCounts(rec: StoredAuditRecord): {
  status: string;
  passed: boolean | null;
  violationsCount: number;
  warningsCount: number;
  violationsList: string[];
  warningsList: string[];
} {
  const rc = typeof rec.returncode === 'number' ? rec.returncode : 1;
  const inner = rec.report && typeof rec.report === 'object' ? rec.report : null;
  let passed: boolean | null =
    inner && typeof inner.passed === 'boolean' ? inner.passed : typeof rec.ok === 'boolean' && (rc === 0 || rc === 1) ? rc === 0 : null;

  const violationsList: string[] = [];
  const warningsList: string[] = [];

  if (inner) {
    if (Array.isArray(inner.violations)) {
      for (const v of inner.violations) {
        violationsList.push(typeof v === 'string' ? v : JSON.stringify(v));
      }
    }
    if (Array.isArray(inner.warnings)) {
      for (const w of inner.warnings) {
        warningsList.push(typeof w === 'string' ? w : JSON.stringify(w));
      }
    }
    for (const subKey of ['single', 'splits', 'parallel', 'holdout']) {
      const sub = inner[subKey];
      if (sub && typeof sub === 'object') {
        const subObj = sub as Record<string, unknown>;
        if (Array.isArray(subObj.warnings)) {
          for (const w of subObj.warnings) {
            warningsList.push(`[${subKey}] ${typeof w === 'string' ? w : JSON.stringify(w)}`);
          }
        }
        if (Array.isArray(subObj.violations)) {
          for (const v of subObj.violations) {
            violationsList.push(`[${subKey}] ${typeof v === 'string' ? v : JSON.stringify(v)}`);
          }
        }
        if (subObj.passed === false && violationsList.length === 0) {
          const stText = typeof subObj.status === 'string' ? subObj.status : 'failed';
          violationsList.push(`[${subKey}] 检查未通过 (${stText})`);
        }
      }
    }
  }

  let vCount = violationsList.length;
  if (vCount === 0 && passed === false) {
    vCount = 1;
    violationsList.push('审计脚本返回 passed=false（详见原始报告）');
  }
  const wCount = warningsList.length;

  let status = 'pass';
  if (rc !== 0 && rc !== 1) status = 'error';
  else if (passed === false || vCount > 0) status = 'fail';
  else if (wCount > 0) status = 'warn';

  return { status, passed, violationsCount: vCount, warningsCount: wCount, violationsList, warningsList };
}

function applyContext(ctx: McpUiHostContext | undefined): void {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

async function openProject(projectRoot: string): Promise<void> {
  if (!state.hostCaps?.serverTools) {
    state.banner = { kind: 'warn', text: '当前宿主环境未开放服务端工具调用权限。' };
    render();
    return;
  }
  state.loading = true;
  state.banner = null;
  state.details = {};
  state.loadedTabs = {};
  state.lastAuditRun = null;
  render();
  try {
    const res = await app.callServerTool({
      name: 'open_research_dashboard',
      arguments: { project_root: projectRoot },
    });
    if (res.isError) {
      state.banner = { kind: 'error', text: extractErrorText(res) };
    } else {
      const payload = extractPayload<DashboardOverview>(res);
      const unwrapped = unwrapDashboardPayload(payload);
      if (unwrapped.snapshot) {
        state.overview = unwrapped.snapshot;
      }
      if (unwrapped.details) {
        state.details = unwrapped.details;
      }
      if (unwrapped.tab) {
        state.activeTab = unwrapped.tab;
      }
    }
  } catch (err) {
    state.banner = { kind: 'error', text: `切换项目失败：${String(err)}` };
  } finally {
    state.loading = false;
    render();
    if (state.activeTab !== 'overview' && state.overview?.bound !== false) {
      void fetchTabDetail(state.activeTab, true);
    }
  }
}

async function refreshDashboard(preserveBanner = false): Promise<void> {
  if (!state.hostCaps?.serverTools) return;
  const projectRoot = state.overview?.project_root;
  state.loading = true;
  if (!preserveBanner) state.banner = null;
  render();
  try {
    const res = await app.callServerTool({
      name: 'open_research_dashboard',
      arguments: projectRoot ? { project_root: projectRoot, tab: state.activeTab } : { tab: state.activeTab },
    });
    if (res.isError) {
      state.banner = { kind: 'error', text: extractErrorText(res) };
    } else {
      const payload = extractPayload<DashboardOverview>(res);
      const unwrapped = unwrapDashboardPayload(payload);
      if (unwrapped.snapshot) {
        state.overview = unwrapped.snapshot;
      }
      state.details = unwrapped.details || {};
      state.loadedTabs = {};
    }
    if (state.activeTab !== 'overview' && state.overview?.bound !== false) {
      await fetchTabDetail(state.activeTab, true);
    }
  } catch (err) {
    state.banner = { kind: 'error', text: `刷新失败：${String(err)}` };
  } finally {
    state.loading = false;
    render();
  }
}

async function fetchTabDetail(tab: TabKey, force = false): Promise<void> {
  if (tab === 'overview') return;
  if (!force && state.loadedTabs[tab]) return;
  if (!state.hostCaps?.serverTools || !state.overview?.project_root) return;

  state.detailLoading = true;
  render();
  try {
    const res = await app.callServerTool({
      name: 'app_get_dashboard_details',
      arguments: {
        project_root: state.overview.project_root,
        tab,
      },
    });
    if (res.isError) {
      state.banner = { kind: 'error', text: extractErrorText(res) };
    } else {
      const raw = extractPayload<DetailsEnvelope>(res);
      const unwrapped = unwrapDashboardPayload(raw);
      if (unwrapped.snapshot) {
        state.overview = unwrapped.snapshot;
      }
      if (unwrapped.details) {
        state.details = unwrapped.details;
        state.loadedTabs[tab] = true;
      }
      if (unwrapped.tab) {
        state.activeTab = unwrapped.tab;
      }
    }
  } catch (err) {
    state.banner = { kind: 'error', text: `加载「${tab}」明细失败：${String(err)}` };
  } finally {
    state.detailLoading = false;
    render();
  }
}

async function runHoldoutCheck(): Promise<void> {
  if (!state.hostCaps?.serverTools || !state.overview?.project_root) return;
  const currentRoot = state.overview.project_root;
  state.auditRunning = true;
  state.banner = null;
  render();
  try {
    const res = await app.callServerTool({
      name: 'app_run_cpu_audit',
      arguments: {
        project_root: currentRoot,
        auditor: 'audit_dataset',
        target_args: { check_holdout: true },
      },
    });
    const data = extractPayload<CpuAuditResult>(res);
    if (data) {
      state.lastAuditRun = data;
      if (data.ok === true) {
        await refreshDashboard(true);
        if (data.returncode === 1) {
          state.banner = {
            kind: 'warn',
            text: 'Holdout 账本复检完成：检出红线违规 RC=1，请查看下方报告。',
          };
        } else {
          state.banner = {
            kind: 'ok',
            text: 'Holdout 账本复检完成：已通过 RC=0。',
          };
        }
      } else {
        state.banner = {
          kind: 'error',
          text: data.error || extractErrorText(res),
        };
      }
    } else if (res.isError) {
      state.banner = { kind: 'error', text: extractErrorText(res) };
    }
  } catch (err) {
    state.banner = { kind: 'error', text: `复检执行异常：${String(err)}` };
  } finally {
    state.auditRunning = false;
    render();
  }
}

async function attachSummaryToContext(): Promise<void> {
  if (!state.hostCaps?.updateModelContext || !state.overview) return;
  const ov = state.overview;
  const stagesList = extractStagesList(ov);
  const msStats = computeMilestoneStats(ov, stagesList);
  const stageLabel = ov.cards?.stage?.label || ov.cards?.stage?.current_stage || '未开始';
  const pre = ov.cards?.precompute || {};
  const aud = ov.cards?.audits || {};
  const summaryText = [
    `当前科研看板项目：${ov.project_root || '未绑定'}`,
    `阶段：${stageLabel}（里程碑 ${ov.cards?.stage?.milestones_done ?? msStats.done}/${ov.cards?.stage?.milestones_total ?? msStats.total}）`,
    `预计算：可复用 ${pre.reusable_count ?? 0} / 已失效 ${pre.invalidated_count ?? 0} / 封存 ${pre.locked_count ?? 0}｜Holdout：${aud.holdout_status || 'UNINITIALIZED'}`,
    `体检：通过 ${aud.passed_count ?? 0} / 违规失败 ${aud.failed_count ?? 0} / 提醒 ${aud.warning_count ?? 0} / 待人工补填 ${aud.author_needed_count ?? 0}`,
  ].join('；');
  try {
    await app.updateModelContext({
      content: [{ type: 'text', text: summaryText }],
    });
    state.banner = { kind: 'ok', text: '已将当前看板状态附带到下一条对话上下文。' };
  } catch (err) {
    state.banner = { kind: 'error', text: `附带上下文失败：${String(err)}` };
  }
  render();
}

function renderTopbar(ov: DashboardOverview | null): HTMLElement {
  const bar = el('header', { class: 'topbar' });

  const brandGroup = el('div', { class: 'brand-group' });
  const brandPill = el('div', { class: 'brand-pill' });
  const iconBox = el('span', { class: 'brand-icon' });
  iconBox.appendChild(createBrandSvg());
  brandPill.appendChild(iconBox);
  brandPill.appendChild(el('span', undefined, '科研看板'));
  brandGroup.appendChild(brandPill);
  bar.appendChild(brandGroup);

  const tabsPill = el('nav', { class: 'tabs-pill', 'aria-label': '看板视图切换' });
  for (const item of TAB_ITEMS) {
    const isActive = state.activeTab === item.key;
    const btn = el(
      'button',
      {
        type: 'button',
        class: `tab-btn${isActive ? ' active' : ''}`,
      },
      item.label,
    );
    btn.addEventListener('click', () => {
      state.activeTab = item.key;
      render();
      if (item.key !== 'overview' && state.overview?.bound !== false) {
        void fetchTabDetail(item.key);
      }
    });
    tabsPill.appendChild(btn);
  }
  bar.appendChild(tabsPill);

  const actions = el('div', { class: 'actions-group' });
  const known = normalizeKnownProjects(ov?.known_projects);
  const currentRoot = ov?.project_root || '';
  if (known.length > 0 || currentRoot) {
    const select = el('select', { class: 'workspace-select', 'aria-label': '选择科研项目目录' });
    if (!currentRoot) {
      select.appendChild(el('option', { value: '' }, '选择项目目录...'));
    }
    const seen = new Set<string>();
    if (currentRoot) {
      const seg = currentRoot.split('/').filter(Boolean).pop() || currentRoot;
      const opt = el('option', { value: currentRoot }, `${seg} (${currentRoot})`);
      opt.selected = true;
      select.appendChild(opt);
      seen.add(currentRoot);
    }
    for (const kp of known) {
      if (seen.has(kp.path)) continue;
      seen.add(kp.path);
      const opt = el('option', { value: kp.path }, kp.label);
      if (kp.path === currentRoot) opt.selected = true;
      select.appendChild(opt);
    }
    select.addEventListener('change', () => {
      if (select.value) void openProject(select.value);
    });
    actions.appendChild(select);
  }

  if (state.hostCaps?.updateModelContext && ov?.bound !== false && ov?.project_root) {
    const ctxBtn = el('button', { type: 'button', class: 'btn' }, '附带摘要');
    ctxBtn.addEventListener('click', () => {
      void attachSummaryToContext();
    });
    actions.appendChild(ctxBtn);
  }

  const refreshBtn = el('button', { type: 'button', class: 'btn' }, state.loading ? '刷新中...' : '刷新');
  refreshBtn.disabled = state.loading || !state.hostCaps?.serverTools;
  refreshBtn.addEventListener('click', () => {
    void refreshDashboard();
  });
  actions.appendChild(refreshBtn);

  bar.appendChild(actions);
  return bar;
}

function renderEmptyState(ov: DashboardOverview | null): HTMLElement {
  const card = el('section', { class: 'empty-card' });
  const icon = el('div', { class: 'brand-icon' });
  icon.appendChild(createBrandSvg());
  card.appendChild(icon);

  card.appendChild(el('h2', { class: 'empty-title' }, '尚未绑定科研项目工作区'));
  card.appendChild(
    el(
      'p',
      { class: 'empty-desc' },
      ov?.message ||
        '看板不会盲扫主目录或系统敏感路径。请选择下方已登记的科研项目，或在对话中直接告诉我你要查看的项目路径。',
    ),
  );

  const known = normalizeKnownProjects(ov?.known_projects);
  if (known.length > 0) {
    const list = el('div', { class: 'known-projects-list' });
    for (const kp of known) {
      const btn = el('button', { type: 'button', class: 'btn btn-primary' }, kp.label);
      btn.disabled = !state.hostCaps?.serverTools;
      btn.addEventListener('click', () => {
        void openProject(kp.path);
      });
      list.appendChild(btn);
    }
    card.appendChild(list);
  } else {
    card.appendChild(el('div', { class: 'code-tip' }, '在对话中发送：“打开 /你的项目路径 的科研看板”'));
  }

  return card;
}

function renderSummaryCards(ov: DashboardOverview): HTMLElement {
  const grid = el('section', { class: 'cards-grid' });

  // Card 1: 当前阶段与门禁
  const stage = ov.cards?.stage || {};
  const stagesList = extractStagesList(ov);
  const msStats = computeMilestoneStats(ov, stagesList);
  const c1 = el('article', { class: 'card' });
  const c1Head = el('div', { class: 'card-head' });
  c1Head.appendChild(el('span', { class: 'card-title' }, '当前阶段与门禁'));
  const c1Icon = el('span', { class: 'card-badge-icon' });
  c1Icon.appendChild(createCardIconSvg('stage'));
  c1Head.appendChild(c1Icon);
  c1.appendChild(c1Head);

  const stageTitleVal = stage.label || stage.current_stage || '未开始';
  c1.appendChild(el('div', { class: 'card-value' }, stageTitleVal));

  const openRedlines = stage.open_redlines ?? 0;
  const c1Meta = el('div', { class: 'card-meta' });

  const msDot = el('span', { class: 'dot-stat' });
  const msDotCls =
    msStats.fail > 0
      ? 'bad'
      : msStats.warn > 0
        ? 'warn'
        : msStats.done > 0
          ? 'ok'
          : 'muted';
  msDot.appendChild(el('span', { class: `dot ${msDotCls}` }));
  msDot.appendChild(el('span', undefined, msStats.labelText));
  c1Meta.appendChild(msDot);

  const redDot = el('span', { class: 'dot-stat' });
  redDot.appendChild(el('span', { class: `dot ${openRedlines > 0 ? 'bad' : 'ok'}` }));
  redDot.appendChild(el('span', undefined, openRedlines > 0 ? `未消红线 ${openRedlines} 项` : '当前无未消红线'));
  c1Meta.appendChild(redDot);
  if (stage.current_label && stage.current_label !== stageTitleVal) {
    c1Meta.appendChild(el('span', undefined, stage.current_label));
  }
  c1.appendChild(c1Meta);

  const dotsRow = el('div', { class: 'stage-dots' });
  stagesList.slice(0, 4).forEach((st, idx) => {
    if (idx > 0) {
      dotsRow.appendChild(el('span', { class: 'stage-arrow', 'aria-hidden': 'true' }, '→'));
    }
    const label = getStageTitle(st, idx);
    const stInfo = mapStageStatus(st);
    const pillCls = `stage-step-pill stage-step-btn${stInfo.key === 'done' ? ' done' : stInfo.key === 'active' ? ' active' : ''}`;
    const btn = el('button', { type: 'button', class: pillCls, title: `${label} · ${stInfo.text}（点击查看阶段明细）` });
    btn.appendChild(el('span', undefined, label));
    const msList = Array.isArray(st.milestones) ? st.milestones : [];
    if (msList.length > 0) {
      const doneCnt = msList.filter((m) => mapMilestoneStatus(m.status).key === 'done').length;
      btn.appendChild(el('span', { class: 'stage-step-count' }, `${doneCnt}/${msList.length}`));
    }
    btn.addEventListener('click', () => {
      state.activeTab = 'stages';
      render();
      if (state.overview?.bound !== false) {
        void fetchTabDetail('stages');
      }
    });
    dotsRow.appendChild(btn);
  });
  c1.appendChild(dotsRow);
  c1.appendChild(createSparklineSvg(stage.trend, '#2563eb', 'stage'));
  grid.appendChild(c1);

  // Card 2: 显卡预计算与省卡台账
  const pre = ov.cards?.precompute || {};
  const aud = ov.cards?.audits || {};
  const reusable = pre.reusable_count ?? 0;
  const invalidated = pre.invalidated_count ?? 0;
  const missing = pre.missing_count ?? 0;
  const locked = pre.locked_count ?? 0;
  const holdoutStatus = aud.holdout_status || 'UNINITIALIZED';

  const c2 = el('article', { class: 'card' });
  const c2Head = el('div', { class: 'card-head' });
  c2Head.appendChild(el('span', { class: 'card-title' }, '显卡预计算与省卡台账'));
  const c2Icon = el('span', { class: 'card-badge-icon' });
  c2Icon.appendChild(createCardIconSvg('gpu'));
  c2Head.appendChild(c2Icon);
  c2.appendChild(c2Head);

  c2.appendChild(el('div', { class: 'card-value' }, `${reusable} 项可复用`));

  const c2Meta = el('div', { class: 'card-meta' });
  const okPre = el('span', { class: 'dot-stat' });
  okPre.appendChild(el('span', { class: 'dot ok' }));
  okPre.appendChild(el('span', undefined, `${reusable} 可复用`));
  c2Meta.appendChild(okPre);

  const badPre = el('span', { class: 'dot-stat' });
  badPre.appendChild(el('span', { class: `dot ${invalidated > 0 ? 'bad' : 'muted'}` }));
  badPre.appendChild(el('span', undefined, `${invalidated} 已失效`));
  c2Meta.appendChild(badPre);

  const lockPre = el('span', { class: 'dot-stat' });
  lockPre.appendChild(el('span', { class: 'dot muted' }));
  lockPre.appendChild(el('span', undefined, `${locked} 已封存 · ${missing} 未开始`));
  c2Meta.appendChild(lockPre);
  c2.appendChild(c2Meta);

  const lockRow = el('div', { class: 'card-meta' });
  const holdLower = holdoutStatus.toLowerCase();
  const holdCls =
    holdLower.includes('contam') || holdLower.includes('malformed') || holdLower.includes('unsafe')
      ? 'bad'
      : holdLower === 'clean'
        ? 'ok'
        : 'muted';
  lockRow.appendChild(el('span', { class: `pill ${holdCls}` }, `Holdout 锁：${holdoutStatus}`));
  c2.appendChild(lockRow);
  c2.appendChild(createSparklineSvg([reusable, locked, missing, invalidated], '#16a34a', 'precompute'));
  grid.appendChild(c2);

  // Card 3: 红线体检总览
  const passed = aud.passed_count ?? 0;
  const total = aud.total_reports ?? 0;
  const failed = aud.failed_count ?? 0;
  const warn = aud.warning_count ?? 0;
  const authCount = aud.author_needed_count ?? 0;

  const c3 = el('article', { class: 'card' });
  const c3Head = el('div', { class: 'card-head' });
  c3Head.appendChild(el('span', { class: 'card-title' }, '红线体检总览'));
  const c3Icon = el('span', { class: 'card-badge-icon' });
  c3Icon.appendChild(createCardIconSvg('audit'));
  c3Head.appendChild(c3Icon);
  c3.appendChild(c3Head);

  c3.appendChild(el('div', { class: 'card-value' }, total > 0 ? `${passed} / ${total} 通过` : '暂无体检记录'));

  const c3Meta = el('div', { class: 'card-meta' });
  const dFail = el('span', { class: 'dot-stat' });
  dFail.appendChild(el('span', { class: `dot ${failed > 0 ? 'bad' : 'muted'}` }));
  dFail.appendChild(el('span', undefined, `${failed} 违规失败`));
  c3Meta.appendChild(dFail);

  const dWarn = el('span', { class: 'dot-stat' });
  dWarn.appendChild(el('span', { class: `dot ${warn > 0 ? 'warn' : 'muted'}` }));
  dWarn.appendChild(el('span', undefined, `${warn} 提醒`));
  c3Meta.appendChild(dWarn);

  const dAuth = el('span', { class: 'dot-stat' });
  dAuth.appendChild(el('span', { class: `dot ${authCount > 0 ? 'warn' : 'muted'}` }));
  dAuth.appendChild(el('span', undefined, `${authCount} 待人工补填`));
  c3Meta.appendChild(dAuth);
  c3.appendChild(c3Meta);

  const timelineVals =
    ov.timeline && ov.timeline.length >= 2
      ? ov.timeline
          .slice(0, 12)
          .reverse()
          .map((ev) => (ev.status === 'pass' ? 2 : ev.status === 'warn' ? 1 : 0))
      : [passed, warn, failed, authCount];
  c3.appendChild(createSparklineSvg(timelineVals, '#2563eb', 'audits'));
  grid.appendChild(c3);

  return grid;
}

function renderMatrixPanel(ov: DashboardOverview): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  const titleWrap = el('div');
  titleWrap.appendChild(
    el('div', { class: 'panel-title' }, state.matrixView === 'precompute' ? '实验臂 × 分片预计算矩阵' : '红线检查热力格'),
  );
  titleWrap.appendChild(
    el(
      'div',
      { class: 'panel-sub' },
      state.matrixView === 'precompute'
        ? '仅比对输入指纹与文件元信息，Holdout 盲测分片严格封存只读状态。'
        : '覆盖数据隔离、统计功效、引用/DOI、图字号/SVG、数字一致性、精读卡与 Rebuttal。',
    ),
  );
  head.appendChild(titleWrap);

  const toggle = el('div', { class: 'segmented-toggle' });
  const btnPre = el(
    'button',
    { type: 'button', class: `seg-btn${state.matrixView === 'precompute' ? ' active' : ''}` },
    '预计算分片',
  );
  btnPre.addEventListener('click', () => {
    state.matrixView = 'precompute';
    state.inspectorText = '悬停或点击分片方格，查看对应实验臂与指纹状态。';
    render();
  });
  const btnRed = el(
    'button',
    { type: 'button', class: `seg-btn${state.matrixView === 'redline' ? ' active' : ''}` },
    '红线项目',
  );
  btnRed.addEventListener('click', () => {
    state.matrixView = 'redline';
    state.inspectorText = '点击红线项目方格，查看具体检查项状态说明。';
    render();
  });
  toggle.appendChild(btnPre);
  toggle.appendChild(btnRed);
  head.appendChild(toggle);
  panel.appendChild(head);

  const inspector = el('div', { class: 'matrix-inspector' });
  const inspectorLabel = el('span', undefined, state.inspectorText);
  inspector.appendChild(inspectorLabel);

  if (state.matrixView === 'precompute') {
    const flatEntries = ov.matrix?.precompute_arms || [];
    if (flatEntries.length === 0) {
      panel.appendChild(el('div', { class: 'panel-sub' }, '暂未检测到预计算清单或实验臂分片记录。'));
    } else {
      const grouped = new Map<string, PrecomputeFlatItem[]>();
      for (const entry of flatEntries) {
        const armName = entry.arm || '未命名实验臂';
        const list = grouped.get(armName);
        if (list) list.push(entry);
        else grouped.set(armName, [entry]);
      }

      const rowsWrap = el('div', { class: 'matrix-rows' });
      for (const [armName, shards] of grouped.entries()) {
        const row = el('div', { class: 'matrix-row' });
        row.appendChild(el('div', { class: 'matrix-row-label', title: armName }, armName));

        const track = el('div', { class: 'cells-track' });
        for (const sh of shards) {
          const st = (sh.status || 'missing').toLowerCase();
          const sqCls =
            st === 'reusable' || st === 'pass'
              ? 'sq-reusable'
              : st === 'invalidated' || st === 'fail'
                ? 'sq-stale'
                : st === 'locked' || st === 'sealed'
                  ? 'sq-locked'
                  : 'sq-missing';
          const shardLabel = sh.shard || 'default';
          const statusText = mapStatusText(st).text;
          const fp = sh.input_fingerprint || '无';
          const linePart = typeof sh.line_count === 'number' ? ` · ${sh.line_count} 行` : '';
          const sizePart =
            typeof sh.size_bytes === 'number' ? ` · ${(sh.size_bytes / 1024).toFixed(1)} KB` : '';
          const detailStr = `${armName} / ${shardLabel} · 状态：${statusText} · 指纹：${fp}${linePart}${sizePart}`;

          const cellBtn = el('button', {
            type: 'button',
            class: `sq-cell ${sqCls}`,
            title: detailStr,
            'aria-label': detailStr,
          });
          if (sqCls === 'sq-locked') {
            cellBtn.appendChild(createLockSvg(11));
          }
          const updateInspector = () => {
            state.inspectorText = detailStr;
            inspectorLabel.textContent = detailStr;
          };
          cellBtn.addEventListener('mouseenter', updateInspector);
          cellBtn.addEventListener('click', updateInspector);
          track.appendChild(cellBtn);
        }
        row.appendChild(track);
        rowsWrap.appendChild(row);
      }
      panel.appendChild(rowsWrap);
    }

    const legend = el('div', { class: 'legend-row' });
    const items: Array<{ cls: string; label: string; lock?: boolean }> = [
      { cls: 'sq-reusable', label: '指纹匹配可直接复用' },
      { cls: 'sq-stale', label: '指纹失效需重算' },
      { cls: 'sq-missing', label: '未开始 / 缺失' },
      { cls: 'sq-locked', label: 'Holdout 封存锁区', lock: true },
    ];
    for (const lg of items) {
      const span = el('span', { class: 'legend-item' });
      const box = el('span', { class: `legend-box ${lg.cls}` });
      if (lg.lock) box.appendChild(createLockSvg(10));
      span.appendChild(box);
      span.appendChild(el('span', undefined, lg.label));
      legend.appendChild(span);
    }
    inspector.appendChild(legend);
  } else {
    const tiles =
      ov.matrix?.redline_grid && ov.matrix.redline_grid.length > 0
        ? ov.matrix.redline_grid
        : DEFAULT_REDLINE_TILES;
    const grid = el('div', { class: 'redline-tiles' });
    for (const tile of tiles) {
      const label = tile.label || tile.key || tile.id || '检查项';
      const st = (tile.status || 'unrun').toLowerCase();
      const mapped = mapStatusText(st);
      const tileCls =
        mapped.cls === 'ok'
          ? 'tile-pass'
          : mapped.cls === 'warn'
            ? 'tile-warn'
            : mapped.cls === 'bad'
              ? 'tile-fail'
              : st === 'locked'
                ? 'tile-locked'
                : '';

      const btn = el('button', { type: 'button', class: `redline-tile ${tileCls}` });
      const tHead = el('div', { class: 'redline-tile-head' });
      tHead.appendChild(el('span', undefined, label));
      tHead.appendChild(el('span', { class: `pill ${mapped.cls}` }, mapped.text));
      btn.appendChild(tHead);

      const subText = tile.detail || '未运行';
      btn.appendChild(el('div', { class: 'redline-tile-sub' }, subText));

      const detailStr = `${label} · 状态：${mapped.text} · ${subText}`;
      btn.addEventListener('mouseenter', () => {
        state.inspectorText = detailStr;
        inspectorLabel.textContent = detailStr;
      });
      btn.addEventListener('click', () => {
        state.inspectorText = detailStr;
        inspectorLabel.textContent = detailStr;
      });
      grid.appendChild(btn);
    }
    panel.appendChild(grid);
  }

  panel.appendChild(inspector);
  return panel;
}

function renderTimelinePanel(ov: DashboardOverview): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  head.appendChild(el('div', { class: 'panel-title' }, '红线体检健康时间线'));
  head.appendChild(el('div', { class: 'panel-sub' }, '绿 = 通过 · 黄 = 提醒 · 红 = 违规/异常'));
  panel.appendChild(head);

  const timelineNote = el('div', { class: 'matrix-inspector' }, '悬停或点击时间线方格，查看对应体检运行结果摘要。');

  const events = ov.timeline || [];
  const grouped = new Map<string, TimelineEvent[]>();
  for (const ev of events) {
    const label =
      ev.label || (ev.subcommand ? `${ev.auditor || 'audit'}:${ev.subcommand}` : ev.auditor) || '未知体检项';
    const list = grouped.get(label);
    if (list) list.push(ev);
    else grouped.set(label, [ev]);
  }

  const rows: Array<{ label: string; runs: TimelineEvent[] }> =
    grouped.size > 0
      ? Array.from(grouped.entries()).map(([label, list]) => ({ label, runs: list.slice().reverse() }))
      : DEFAULT_TIMELINE_AUDITORS.map((au) => ({ label: au, runs: [] }));

  for (const rowData of rows) {
    const row = el('div', { class: 'timeline-row' });
    row.appendChild(el('div', { class: 'timeline-name', title: rowData.label }, rowData.label));

    const track = el('div', { class: 'cells-track' });
    if (rowData.runs.length === 0) {
      for (let i = 0; i < 6; i += 1) {
        track.appendChild(el('span', { class: 'sq-cell sq-missing', title: `${rowData.label} 暂无运行记录` }));
      }
    } else {
      for (const run of rowData.runs) {
        const mapped = mapStatusText(run.status);
        const sqCls =
          mapped.cls === 'ok'
            ? 'sq-pass'
            : mapped.cls === 'warn'
              ? 'sq-warn'
              : mapped.cls === 'bad'
                ? 'sq-fail'
                : 'sq-missing';
        const ts = run.timestamp || '未知时间';
        const rcPart = typeof run.returncode === 'number' ? ` · RC=${run.returncode}` : '';
        const vPart = typeof run.violations_count === 'number' ? ` · 违规 ${run.violations_count}` : '';
        const wPart = typeof run.warnings_count === 'number' ? ` · 提醒 ${run.warnings_count}` : '';
        const info = `${rowData.label} (${ts}) · ${mapped.text}${rcPart}${vPart}${wPart}`;
        const cell = el('button', {
          type: 'button',
          class: `sq-cell ${sqCls}`,
          title: info,
          'aria-label': info,
        });
        cell.addEventListener('mouseenter', () => {
          timelineNote.textContent = info;
        });
        cell.addEventListener('click', () => {
          timelineNote.textContent = info;
        });
        track.appendChild(cell);
      }
    }
    row.appendChild(track);

    let pctText = '--';
    if (rowData.runs.length > 0) {
      const okCount = rowData.runs.filter((r) => mapStatusText(r.status).cls === 'ok').length;
      pctText = `${Math.round((okCount / rowData.runs.length) * 100)}%`;
    }
    row.appendChild(el('div', { class: 'timeline-pct' }, pctText));
    panel.appendChild(row);
  }

  panel.appendChild(timelineNote);
  return panel;
}

function renderOverviewStageBackbone(ov: DashboardOverview): HTMLElement {
  const stagesList = extractStagesList(ov).slice(0, 4);
  const msStats = computeMilestoneStats(ov, stagesList);

  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  const titleWrap = el('div');
  titleWrap.appendChild(el('div', { class: 'panel-title' }, '四阶段骨干与里程碑门禁'));
  titleWrap.appendChild(
    el('div', { class: 'panel-sub' }, '1 立题查新 → 2 跑卡实验 → 3 写 .tex 稿 → 4 模拟审稿'),
  );
  head.appendChild(titleWrap);

  const rightGroup = el('div', { class: 'actions-group' });
  rightGroup.appendChild(
    el(
      'span',
      {
        class: `pill ${
          msStats.fail > 0
            ? 'bad'
            : msStats.warn > 0
              ? 'warn'
              : msStats.hasExplicitOrItems && msStats.done >= msStats.total && msStats.total > 0
                ? 'ok'
                : 'muted'
        }`,
      },
      msStats.labelText,
    ),
  );
  const detailBtn = el('button', { type: 'button', class: 'btn' }, '阶段明细');
  detailBtn.addEventListener('click', () => {
    state.activeTab = 'stages';
    render();
    if (state.overview?.bound !== false) {
      void fetchTabDetail('stages');
    }
  });
  rightGroup.appendChild(detailBtn);
  head.appendChild(rightGroup);
  panel.appendChild(head);

  const grid = el('div', { class: 'backbone-grid' });
  stagesList.forEach((st, idx) => {
    const title = getStageTitle(st, idx);
    const stInfo = mapStageStatus(st);
    const cardCls = `backbone-mini-card${
      stInfo.key === 'done' ? ' stage-done' : stInfo.key === 'active' ? ' stage-active' : ''
    }`;
    const miniCard = el('div', { class: cardCls });

    const mHead = el('div', { class: 'backbone-mini-head' });
    mHead.appendChild(el('span', { class: 'backbone-mini-title', title }, title));
    mHead.appendChild(el('span', { class: `pill ${stInfo.cls}` }, stInfo.text));
    miniCard.appendChild(mHead);

    const msList = Array.isArray(st.milestones) ? st.milestones : [];
    if (msList.length > 0) {
      const pillsWrap = el('div', { class: 'backbone-mini-milestones' });
      for (const m of msList) {
        const mLabel = m.label || '里程碑';
        const mInfo = mapMilestoneStatus(m.status);
        const evText = m.evidence ? m.evidence.trim() : '';
        const tipParts = [`${mLabel}：${mInfo.text}`];
        if (m.artifact_hint) tipParts.push(`期望交付物：${m.artifact_hint}`);
        if (evText) tipParts.push(`证据：${evText}`);

        const pill = el('span', { class: 'milestone-mini-pill', title: tipParts.join(' · ') });
        pill.appendChild(el('span', { class: `dot ${mInfo.dotCls}` }));
        pill.appendChild(el('span', { class: 'milestone-mini-label' }, mLabel));
        pillsWrap.appendChild(pill);
      }
      miniCard.appendChild(pillsWrap);
    } else {
      miniCard.appendChild(el('div', { class: 'panel-sub' }, '暂无里程碑门禁明细'));
    }

    grid.appendChild(miniCard);
  });

  panel.appendChild(grid);
  return panel;
}

function renderStagesTab(ov: DashboardOverview): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const stagesList = extractStagesList(ov);
  const msStats = computeMilestoneStats(ov, stagesList);

  const head = el('div', { class: 'panel-head' });
  const titleWrap = el('div');
  titleWrap.appendChild(el('div', { class: 'panel-title' }, '科研四阶段骨干与 12 项里程碑交付物门禁'));
  titleWrap.appendChild(
    el('div', { class: 'panel-sub' }, '仅依据仓内实际检测到的产物判定状态，未检测到一律标为“未开始”。'),
  );
  head.appendChild(titleWrap);

  const summaryGroup = el('div', { class: 'stage-group-badges' });
  summaryGroup.appendChild(
    el(
      'span',
      {
        class: `pill ${
          msStats.fail > 0
            ? 'bad'
            : msStats.warn > 0
              ? 'warn'
              : msStats.hasExplicitOrItems && msStats.done >= msStats.total && msStats.total > 0
                ? 'ok'
                : 'muted'
        }`,
      },
      msStats.labelText,
    ),
  );
  if (msStats.warn > 0) {
    summaryGroup.appendChild(el('span', { class: 'pill warn' }, `有提醒 ${msStats.warn} 项`));
  }
  if (msStats.fail > 0) {
    summaryGroup.appendChild(el('span', { class: 'pill bad' }, `待修 ${msStats.fail} 项`));
  }
  head.appendChild(summaryGroup);
  panel.appendChild(head);

  if (state.detailLoading && !state.loadedTabs.stages) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '正在加载阶段与里程碑明细...'));
    return panel;
  }

  const stepper = el('div', { class: 'backbone-stepper', 'aria-label': '科研四阶段骨干' });
  stagesList.slice(0, 4).forEach((st, idx) => {
    if (idx > 0) {
      stepper.appendChild(el('span', { class: 'stage-arrow', 'aria-hidden': 'true' }, '→'));
    }
    const title = getStageTitle(st, idx);
    const stInfo = mapStageStatus(st);
    const nodeCls = `stepper-node${
      stInfo.key === 'done' ? ' stage-done' : stInfo.key === 'active' ? ' stage-active' : ''
    }`;
    const node = el('span', { class: nodeCls });
    node.appendChild(el('span', undefined, title));
    const msList = Array.isArray(st.milestones) ? st.milestones : [];
    if (msList.length > 0) {
      const doneCnt = msList.filter((m) => mapMilestoneStatus(m.status).key === 'done').length;
      node.appendChild(el('span', { class: 'stage-step-count' }, `${doneCnt}/${msList.length}`));
    }
    stepper.appendChild(node);
  });
  panel.appendChild(stepper);

  const list = el('div', { class: 'stage-groups-list' });
  stagesList.forEach((st, idx) => {
    const title = getStageTitle(st, idx);
    const stInfo = mapStageStatus(st);
    const cardCls = `stage-group-card${
      stInfo.key === 'done' ? ' stage-done' : stInfo.key === 'active' ? ' stage-active' : ''
    }`;
    const groupCard = el('article', { class: cardCls });

    const groupHead = el('div', { class: 'stage-group-head' });
    const groupTitleWrap = el('div', { class: 'stage-group-title-wrap' });
    groupTitleWrap.appendChild(el('div', { class: 'stage-group-title' }, title));
    groupHead.appendChild(groupTitleWrap);

    const badges = el('div', { class: 'stage-group-badges' });
    const msList = Array.isArray(st.milestones) ? st.milestones : [];
    if (msList.length > 0) {
      const doneCnt = msList.filter((m) => mapMilestoneStatus(m.status).key === 'done').length;
      badges.appendChild(el('span', { class: 'chip' }, `已过关 ${doneCnt} / ${msList.length}`));
    }
    badges.appendChild(el('span', { class: `pill ${stInfo.cls}` }, stInfo.text));
    groupHead.appendChild(badges);
    groupCard.appendChild(groupHead);

    if (msList.length > 0) {
      const msGrid = el('div', { class: 'milestones-grid' });
      for (const m of msList) {
        const mLabel = m.label || '未命名里程碑';
        const mInfo = mapMilestoneStatus(m.status);
        const msCard = el('div', { class: `milestone-card ms-${mInfo.key}` });

        const msHead = el('div', { class: 'milestone-head' });
        msHead.appendChild(el('span', { class: 'milestone-label' }, mLabel));
        msHead.appendChild(el('span', { class: `pill ${mInfo.cls}` }, mInfo.text));
        msCard.appendChild(msHead);

        if (m.artifact_hint) {
          msCard.appendChild(el('div', { class: 'milestone-hint' }, `期望交付物：${m.artifact_hint}`));
        }

        const evText = m.evidence ? m.evidence.trim() : '';
        if (evText) {
          msCard.appendChild(el('div', { class: 'milestone-evidence' }, `仓内证据：${evText}`));
        } else {
          msCard.appendChild(el('div', { class: 'milestone-evidence empty' }, '暂未检测到对应交付物证据'));
        }

        msGrid.appendChild(msCard);
      }
      groupCard.appendChild(msGrid);
    } else {
      groupCard.appendChild(el('div', { class: 'panel-sub' }, '该阶段暂未上报里程碑交付物门禁明细'));
    }

    const sigs = st.signals || [];
    if (sigs.length > 0) {
      const chips = el('div', { class: 'evidence-chips' });
      for (const f of sigs) {
        chips.appendChild(el('span', { class: 'chip' }, f));
      }
      groupCard.appendChild(chips);
    }

    list.appendChild(groupCard);
  });

  panel.appendChild(list);
  return panel;
}

function renderPrecomputeTab(): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  head.appendChild(el('div', { class: 'panel-title' }, '显卡预计算清单与指纹台账'));
  head.appendChild(el('div', { class: 'panel-sub' }, '只读输入指纹、文件体积、行数与修改时间，不读取样本正文或标签。'));
  panel.appendChild(head);

  if (state.detailLoading && !state.loadedTabs.precompute) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '正在加载预计算明细...'));
    return panel;
  }

  const holdout = state.details.holdout;
  if (holdout) {
    const hStatus = holdout.status || 'UNINITIALIZED';
    const hLower = hStatus.toLowerCase();
    const bannerCls =
      hLower.includes('contam') || hLower.includes('malformed') || hLower.includes('unsafe')
        ? 'error'
        : hLower === 'clean'
          ? 'ok'
          : 'warn';
    const hBanner = el('div', { class: `status-banner ${bannerCls}` });
    const splitsText =
      holdout.sealed_splits && holdout.sealed_splits.length > 0
        ? ` · 已封存划分：${holdout.sealed_splits.join(', ')}`
        : '';
    const contamText =
      holdout.contaminated_hashes && holdout.contaminated_hashes.length > 0
        ? ` · 污染哈希：${holdout.contaminated_hashes.join(', ')}`
        : '';
    hBanner.appendChild(
      el(
        'span',
        undefined,
        `Holdout 盲测账本状态：${hStatus} · 记录 ${holdout.entries_count ?? 0} 条${splitsText}${contamText}`,
      ),
    );
    if (holdout.ledger_path) {
      hBanner.appendChild(el('span', { class: 'mono' }, holdout.ledger_path));
    }
    panel.appendChild(hBanner);

    if (holdout.recent_entries && holdout.recent_entries.length > 0) {
      panel.appendChild(el('div', { class: 'section-subhead' }, '最近 Holdout 账本登记元数据（只读）'));
      const hWrap = el('div', { class: 'table-wrap' });
      const hTable = el('table');
      const hHead = el('thead');
      const hTr = el('tr');
      for (const col of ['SHA-256 前缀', 'Split', 'Run Kind', '时间', '备注']) {
        hTr.appendChild(el('th', undefined, col));
      }
      hHead.appendChild(hTr);
      hTable.appendChild(hHead);
      const hBody = el('tbody');
      for (const ent of holdout.recent_entries) {
        const tr = el('tr');
        tr.appendChild(el('td', { class: 'mono' }, ent.dataset_sha256_prefix || '-'));
        tr.appendChild(el('td', { class: 'mono' }, ent.split || '-'));
        tr.appendChild(el('td', { class: 'mono' }, ent.run_kind || '-'));
        tr.appendChild(el('td', { class: 'mono' }, ent.timestamp || '-'));
        tr.appendChild(el('td', undefined, ent.note || '-'));
        hBody.appendChild(tr);
      }
      hTable.appendChild(hBody);
      hWrap.appendChild(hTable);
      panel.appendChild(hWrap);
    }
  }

  const rows = state.details.precompute_entries || [];
  if (rows.length === 0) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '当前工作区暂未发现预计算清单条目。'));
    return panel;
  }

  panel.appendChild(el('div', { class: 'section-subhead' }, `预计算与封存清单（共 ${rows.length} 项）`));
  const wrap = el('div', { class: 'table-wrap' });
  const table = el('table');
  const thead = el('thead');
  const headTr = el('tr');
  for (const col of ['实验臂 / 分片', '状态', '输入指纹', '行数 / 大小', '产物与清单路径']) {
    headTr.appendChild(el('th', undefined, col));
  }
  thead.appendChild(headTr);
  table.appendChild(thead);

  const tbody = el('tbody');
  for (const r of rows) {
    const tr = el('tr');
    const armLabel = [r.arm, r.shard].filter(Boolean).join(' / ') || '未命名';
    tr.appendChild(el('td', { class: 'mono' }, armLabel));

    const stTd = el('td');
    const mapped = mapStatusText(r.status);
    stTd.appendChild(el('span', { class: `pill ${mapped.cls}` }, mapped.text));
    tr.appendChild(stTd);

    tr.appendChild(el('td', { class: 'mono' }, r.input_fingerprint || '-'));

    const statParts: string[] = [];
    if (typeof r.line_count === 'number') statParts.push(`${r.line_count} 行`);
    if (typeof r.size_bytes === 'number') statParts.push(`${(r.size_bytes / 1024).toFixed(1)} KB`);
    tr.appendChild(el('td', undefined, statParts.join(' · ') || '-'));

    const pathParts = [r.artifact_path, r.manifest_path ? `清单: ${r.manifest_path}` : '', r.reason].filter(Boolean);
    tr.appendChild(el('td', { class: 'mono' }, pathParts.join(' · ') || '-'));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  panel.appendChild(wrap);
  return panel;
}

function renderAuditsTab(): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  const titleWrap = el('div');
  titleWrap.appendChild(el('div', { class: 'panel-title' }, '红线体检明细与待人工补填'));
  titleWrap.appendChild(el('div', { class: 'panel-sub' }, '仅允许白名单只读检查；退出码 RC=1 表示正常检出红线问题。'));
  head.appendChild(titleWrap);

  const runBtn = el(
    'button',
    { type: 'button', class: 'btn btn-primary' },
    state.auditRunning ? '复检中...' : '就地复检 Holdout 账本',
  );
  runBtn.disabled = state.auditRunning || !state.hostCaps?.serverTools || !state.overview?.project_root;
  runBtn.addEventListener('click', () => {
    void runHoldoutCheck();
  });
  head.appendChild(runBtn);
  panel.appendChild(head);

  if (state.lastAuditRun) {
    const ar = state.lastAuditRun;
    const isOk = ar.ok === true;
    const isRed = isOk && ar.returncode === 1;
    const box = el('div', { class: 'detail-item' });
    const boxHead = el('div', { class: 'detail-item-head' });
    const auditorLabel = ar.subcommand ? `${ar.auditor || 'audit_dataset'}:${ar.subcommand}` : ar.auditor || 'audit_dataset';
    boxHead.appendChild(el('strong', undefined, `最近一次即时复检：${auditorLabel}`));

    const badgeCls = !isOk ? 'bad' : isRed ? 'bad' : 'ok';
    const badgeText = !isOk
      ? `执行失败 (RC=${ar.returncode ?? '-'})`
      : isRed
        ? '检出红线违规 RC=1'
        : '已通过 RC=0';
    boxHead.appendChild(el('span', { class: `pill ${badgeCls}` }, badgeText));
    box.appendChild(boxHead);

    if (ar.error) {
      box.appendChild(el('div', { class: 'panel-sub' }, `错误详情：${ar.error}`));
    }
    if (ar.report && typeof ar.report === 'object') {
      const rep = ar.report;
      const holdoutSub = rep.holdout as Record<string, unknown> | undefined;
      if (holdoutSub && typeof holdoutSub === 'object') {
        const hStatus = typeof holdoutSub.status === 'string' ? holdoutSub.status : 'UNKNOWN';
        const hEntries = typeof holdoutSub.entries === 'number' ? holdoutSub.entries : undefined;
        const hParts = [`Holdout 账本状态：${hStatus}`];
        if (hEntries !== undefined) hParts.push(`记录数：${hEntries}`);
        if (typeof holdoutSub.ledger === 'string') hParts.push(`账本：${holdoutSub.ledger}`);
        box.appendChild(el('div', undefined, hParts.join(' · ')));
      } else {
        const repPassed = typeof rep.passed === 'boolean' ? `passed=${String(rep.passed)}` : '';
        if (repPassed) box.appendChild(el('div', undefined, repPassed));
      }
    }
    const timeAndPath = [ar.timestamp || ar.cached_at, ar.cached_path ? `缓存：${ar.cached_path}` : '']
      .filter(Boolean)
      .join(' · ');
    if (timeAndPath) {
      box.appendChild(el('div', { class: 'mono' }, timeAndPath));
    }
    panel.appendChild(box);
  }

  if (state.detailLoading && !state.loadedTabs.audits) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '正在加载体检明细...'));
    return panel;
  }

  const auditReports = state.details.audit_reports || {};
  const reportEntries = Object.entries(auditReports);
  const authorItems = state.details.author_needed_items || [];

  if (reportEntries.length > 0) {
    panel.appendChild(el('div', { class: 'section-subhead' }, `已缓存红线体检报告（${reportEntries.length} 份）`));
    const wrap = el('div', { class: 'table-wrap' });
    const table = el('table');
    const thead = el('thead');
    const htr = el('tr');
    for (const col of ['体检项目', '来源', '状态', '退出码', '违规 / 提醒', '时间']) {
      htr.appendChild(el('th', undefined, col));
    }
    thead.appendChild(htr);
    table.appendChild(thead);

    const tbody = el('tbody');
    const findingItems: Array<{ label: string; kind: 'fail' | 'warn'; text: string }> = [];
    for (const [repKey, rec] of reportEntries) {
      const label = rec.subcommand
        ? `${rec.auditor || repKey.split('__')[0]}:${rec.subcommand}`
        : rec.auditor || repKey;
      const sum = summarizeReportCounts(rec);
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, label));
      tr.appendChild(el('td', { class: 'mono' }, rec.source || 'plugin_data'));

      const stTd = el('td');
      const mapped = mapStatusText(sum.status);
      stTd.appendChild(el('span', { class: `pill ${mapped.cls}` }, mapped.text));
      tr.appendChild(stTd);

      tr.appendChild(el('td', { class: 'mono' }, rec.returncode !== undefined ? String(rec.returncode) : '-'));
      tr.appendChild(el('td', undefined, `${sum.violationsCount} / ${sum.warningsCount}`));
      tr.appendChild(el('td', { class: 'mono' }, rec.timestamp || '-'));
      tbody.appendChild(tr);

      for (const vText of sum.violationsList) {
        findingItems.push({ label, kind: 'fail', text: vText });
      }
      for (const wText of sum.warningsList) {
        findingItems.push({ label, kind: 'warn', text: wText });
      }
    }
    table.appendChild(tbody);
    wrap.appendChild(table);
    panel.appendChild(wrap);

    if (findingItems.length > 0) {
      panel.appendChild(el('div', { class: 'section-subhead' }, '违规与提醒详情'));
      const fList = el('div', { class: 'detail-list' });
      for (const fi of findingItems) {
        const item = el('div', { class: 'detail-item' });
        const itemHead = el('div', { class: 'detail-item-head' });
        itemHead.appendChild(el('span', { class: 'mono' }, fi.label));
        itemHead.appendChild(
          el('span', { class: `pill ${fi.kind === 'fail' ? 'bad' : 'warn'}` }, fi.kind === 'fail' ? '违规' : '提醒'),
        );
        item.appendChild(itemHead);
        item.appendChild(el('div', undefined, fi.text));
        fList.appendChild(item);
      }
      panel.appendChild(fList);
    }
  } else {
    panel.appendChild(el('div', { class: 'panel-sub' }, '暂未发现已缓存的 CPU 红线体检报告。'));
  }

  panel.appendChild(
    el('div', { class: 'section-subhead' }, `待人工补填 / 证据缺口（${authorItems.length} 条）`),
  );
  if (authorItems.length === 0) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '暂未发现 AUTHOR_INPUT_NEEDED 或 Evidence needed 待补填条目。'));
  } else {
    const aList = el('div', { class: 'detail-list' });
    for (const a of authorItems) {
      const item = el('div', { class: 'detail-item' });
      const itemHead = el('div', { class: 'detail-item-head' });
      const loc = typeof a.line === 'number' ? `${a.file || '未知文件'}:${a.line}` : a.file || '未知文件';
      itemHead.appendChild(el('span', { class: 'mono' }, loc));
      itemHead.appendChild(el('span', { class: 'pill warn' }, a.kind || 'AUTHOR_INPUT_NEEDED'));
      item.appendChild(itemHead);
      item.appendChild(el('div', undefined, a.snippet || '待补充'));
      aList.appendChild(item);
    }
    panel.appendChild(aList);
  }

  return panel;
}

function renderAnomaliesTab(): HTMLElement {
  const panel = el('section', { class: 'panel' });
  const head = el('div', { class: 'panel-head' });
  head.appendChild(el('div', { class: 'panel-title' }, '实验异常与翻车记录'));
  head.appendChild(el('div', { class: 'panel-sub' }, '兼容解析 YAML 异常单与 [ANOMALY LOG] 7 字段记录块。'));
  panel.appendChild(head);

  if (state.detailLoading && !state.loadedTabs.anomalies) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '正在加载异常记录...'));
    return panel;
  }

  const items = state.details.anomalies || [];
  if (items.length === 0) {
    panel.appendChild(el('div', { class: 'panel-sub' }, '当前工作区暂无异常记录。'));
    return panel;
  }

  const list = el('div', { class: 'detail-list' });
  for (const itemData of items) {
    const item = el('div', { class: 'detail-item' });
    const itemHead = el('div', { class: 'detail-item-head' });
    const title = itemData.step_or_arm || itemData.anomaly_type || '异常记录';
    itemHead.appendChild(el('strong', undefined, title));

    const badgeGroup = el('div', { class: 'actions-group' });
    if (itemData.format) badgeGroup.appendChild(el('span', { class: 'chip' }, itemData.format));
    if (itemData.anomaly_type && itemData.anomaly_type !== title) {
      badgeGroup.appendChild(el('span', { class: 'chip' }, itemData.anomaly_type));
    }
    if (itemData.severity) {
      badgeGroup.appendChild(el('span', { class: 'chip' }, `严重度: ${itemData.severity}`));
    }
    const mapped = mapStatusText(itemData.status || 'warn');
    badgeGroup.appendChild(el('span', { class: `pill ${mapped.cls}` }, itemData.status || mapped.text));
    itemHead.appendChild(badgeGroup);
    item.appendChild(itemHead);

    if (itemData.symptom) {
      item.appendChild(el('div', undefined, `现象：${itemData.symptom}`));
    }
    if (itemData.vram_or_exit_code) {
      item.appendChild(el('div', { class: 'mono' }, `显存 / 退出码：${itemData.vram_or_exit_code}`));
    }
    if (itemData.suspected_cause) {
      item.appendChild(el('div', { class: 'panel-sub' }, `疑似根因：${itemData.suspected_cause}`));
    }
    if (itemData.action_taken) {
      item.appendChild(el('div', { class: 'panel-sub' }, `处置动作：${itemData.action_taken}`));
    }
    if (itemData.impact) {
      item.appendChild(el('div', { class: 'panel-sub' }, `可信度影响：${itemData.impact}`));
    }
    if (itemData.invalidated_outputs) {
      item.appendChild(el('div', { class: 'mono' }, `已作废产物：${itemData.invalidated_outputs}`));
    }
    if (itemData.notes) {
      item.appendChild(el('div', { class: 'panel-sub' }, `备注：${itemData.notes}`));
    }
    const meta = [itemData.timestamp, itemData.source_file].filter(Boolean).join(' · ');
    if (meta) {
      item.appendChild(el('div', { class: 'mono' }, meta));
    }
    list.appendChild(item);
  }
  panel.appendChild(list);
  return panel;
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;
  root.replaceChildren();

  const ov = state.overview;
  root.appendChild(renderTopbar(ov));

  if (ov?.bound !== false && ov?.cards?.audits?.holdout_status === 'HOLDOUT_CONTAMINATION') {
    const alarm = el('div', { class: 'status-banner error' });
    alarm.appendChild(
      el(
        'span',
        undefined,
        '警告：检测到 HOLDOUT_CONTAMINATION（同一数据集 SHA-256 混用探索与确认运行），请立即停止并隔离污染实验！',
      ),
    );
    root.appendChild(alarm);
  }

  if (state.banner) {
    const b = el('div', { class: `status-banner ${state.banner.kind}` });
    b.appendChild(el('span', undefined, state.banner.text));
    const closeBtn = el('button', { type: 'button', class: 'btn' }, '关闭');
    closeBtn.addEventListener('click', () => {
      state.banner = null;
      render();
    });
    b.appendChild(closeBtn);
    root.appendChild(b);
  }

  if (state.loading && !ov) {
    const loadingCard = el('section', { class: 'empty-card' });
    loadingCard.appendChild(el('h2', { class: 'empty-title' }, '正在连接科研看板...'));
    loadingCard.appendChild(el('p', { class: 'empty-desc' }, '正在同步当前项目阶段、预计算指纹与红线体检状态。'));
    root.appendChild(loadingCard);
    return;
  }

  if (!ov || ov.bound === false) {
    root.appendChild(renderEmptyState(ov));
    return;
  }

  const strip = el('div', { class: 'status-strip' });
  strip.appendChild(el('span', { class: 'mono' }, `工作区：${ov.project_root || ov.project_name || '已连接'}`));
  if (ov.updated_at) {
    strip.appendChild(el('span', undefined, `更新于 ${ov.updated_at}`));
  }
  root.appendChild(strip);

  if (state.activeTab === 'overview') {
    root.appendChild(renderSummaryCards(ov));
    root.appendChild(renderOverviewStageBackbone(ov));
    root.appendChild(renderMatrixPanel(ov));
    root.appendChild(renderTimelinePanel(ov));
  } else if (state.activeTab === 'stages') {
    root.appendChild(renderStagesTab(ov));
  } else if (state.activeTab === 'precompute') {
    root.appendChild(renderPrecomputeTab());
  } else if (state.activeTab === 'audits') {
    root.appendChild(renderAuditsTab());
  } else if (state.activeTab === 'anomalies') {
    root.appendChild(renderAnomaliesTab());
  }
}

// Register all handlers BEFORE app.connect() so no notification is missed.
app.ontoolinput = (params) => {
  state.loading = true;
  state.banner = null;
  const args = params.arguments as Record<string, unknown> | undefined;
  const reqTab = args?.tab;
  if (typeof reqTab === 'string' && TAB_ITEMS.some((t) => t.key === reqTab)) {
    state.activeTab = reqTab as TabKey;
  }
  render();
};

app.ontoolresult = (result) => {
  state.loading = false;
  if (result.isError) {
    state.banner = { kind: 'error', text: extractErrorText(result) };
    render();
    return;
  }
  const payload = extractPayload<DashboardOverview>(result);
  const unwrapped = unwrapDashboardPayload(payload);
  if (unwrapped.snapshot) {
    state.overview = unwrapped.snapshot;
    state.details = unwrapped.details || {};
    state.loadedTabs = {};
  }
  if (unwrapped.tab) {
    state.activeTab = unwrapped.tab;
  }
  render();
  if (state.activeTab !== 'overview' && state.overview?.bound !== false) {
    void fetchTabDetail(state.activeTab, true);
  }
};

app.ontoolcancelled = (params) => {
  state.loading = false;
  state.detailLoading = false;
  state.auditRunning = false;
  state.banner = {
    kind: 'warn',
    text: params.reason ? `操作已取消：${params.reason}` : '当前工具调用已取消。',
  };
  render();
};

app.onhostcontextchanged = (ctx) => {
  applyContext(ctx);
};

async function boot(): Promise<void> {
  render();
  try {
    await app.connect();
    state.hostCaps = app.getHostCapabilities();
    applyContext(app.getHostContext());
    render();
  } catch (err) {
    state.loading = false;
    state.banner = { kind: 'error', text: `MCP App 初始化失败：${String(err)}` };
    render();
  }
}

void boot();
