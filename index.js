import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { modelSelectionProjectionDefinition } from '@deepseek-ai/dsh-agent'
import { researchDomain } from './lib/schema.js'
import { RunStore } from './lib/store.js'
import { ResearchOrchestrator } from './lib/orchestrator.js'
import { isAntigravityResourcePath, roleToolDenial } from './lib/prompts.js'
import { libraryIndex, runAudit, runDashboard } from './lib/audit.js'

export const inject = [
  'tools',
  'systemPrompt',
  'sessionController',
  'storageDomain',
  'workspaceRegistry',
  'agentPresets',
  'sessionProjections',
  'agents',
  'webServer',
]

const jsonOutput = {
  schema: { type: 'object', additionalProperties: true },
  render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }],
}

const reviewParameter = {
  type: 'object',
  additionalProperties: false,
  description: 'Formal review audit. stage/lane/findings are required; userRuling only with verbatim user quote; deadlock only after two STOP & FIX rounds. lane is an audit class, not an execution grant.',
  properties: {
    stage: { type: 'string', required: true, enum: ['0_PLAN', '1_CODE', '3_SMOKE', '4_CLOSEOUT'], description: 'Review stage; 0 plan, 1 code/design, 3 smoke/full evidence, 4 closeout.' },
    lane: { type: 'string', required: true, enum: ['FAST_LOCAL', 'EXPLORE_SMALL_N', 'LIGHT_POST_CHECK', 'FULL_BLIND_GATE'], description: 'Audit lane; not the execution grant. Execution still requires decision+forward+verify.' },
    findings: {
      type: 'array', required: true,
      description: 'Ordered findings, max 20 at runtime; order participates in payload hash.',
      items: {
        type: 'object', additionalProperties: false,
        properties: {
          id: { type: 'string', required: true, description: 'Stable Finding ID, e.g. F-1.' },
          severity: { type: 'string', required: true, enum: ['P0', 'P1', 'P2'], description: 'P0/P1 block; P2 is a non-blocking note.' },
          origin: { type: 'string', required: true, enum: ['prior_open', 'regression', 'missed_p0', 'non_blocking'], description: 'prior_open=old finding still open; regression=this diff; missed_p0=existing missed P0; non_blocking=P2 note.' },
          fileLine: { type: 'string', required: true, description: 'Precise file:line or artifact location.' },
          counterexample: { type: 'string', required: true, description: 'Reproducible input/timing or concrete evidence; not a vague preference.' },
        },
      },
    },
    userRuling: {
      type: 'object', additionalProperties: false,
      description: 'Only when lead relayed the user’s verbatim words with a source anchor; otherwise omit.',
      properties: {
        userQuote: { type: 'string', required: true, description: 'Verbatim user quote; do not paraphrase.' },
        scopeLocked: { type: 'string', required: true, description: 'Exact scope the ruling locks.' },
        requiredClaimDisclosure: { type: 'string', required: true, description: 'Claim boundary that must be disclosed.' },
      },
    },
    deadlock: {
      type: 'object', additionalProperties: false,
      description: 'Only after the same finding has two consecutive STOP & FIX rounds; freeze code and GPU.',
      properties: {
        findingId: { type: 'string', required: true, description: 'Must reference a finding in findings.' },
        consecutiveStopFixRounds: { type: 'integer', required: true, description: 'Must be exactly 2.' },
        frozen: { type: 'boolean', required: true, description: 'Must be true.' },
        gpuHold: { type: 'boolean', required: true, description: 'Must be true.' },
        coreDisagreement: { type: 'string', required: true, description: 'The exact disagreement.' },
        evidence: { type: 'string', required: true, description: 'Both sides’ evidence and reproduction output.' },
        impactBoundary: { type: 'string', required: true, description: 'What the disagreement affects.' },
        resolutionPath: { type: 'string', required: true, enum: ['0-compute', 'conditional-narrower', 'user-ruling'], description: 'Three-way resolution path.' },
      },
    },
  },
}

export function createToolDefinitions(orchestrator) {
  return [
    defineTool({
      name: 'research_orchestration_start',
      description: 'Create or resume the current lead Session’s durable reviewer/gpu run using preallocated top-level Session ids. Renames the lead to coordinator · <project> before creating reviewer/gpu Sessions. Uses the current Session cwd/provider/model/preset; select them before calling. This makes the current lead the coordinator.',
      parameters: {},
      output: jsonOutput,
      execute: (args, exec) => orchestrator.start(args, exec),
    }),
    defineTool({
      name: 'research_orchestration_send',
      description: 'Send a bounded routed message, acknowledge a bootstrap, forward the current executable gate, or retry an unchanged outgoing messageId.',
      parameters: {
        messageId: { type: 'string', description: 'Existing outgoing delivery to retry; all other parameters must be omitted.' },
        kind: { type: 'string', enum: ['message', 'review_request', 'handoff', 'ack', 'gate_forward'], description: 'Route kind; required for a new delivery.' },
        to: { type: 'string', enum: ['lead', 'reviewer', 'gpu'], description: 'Target role in the caller’s current run.' },
        text: { type: 'string', description: 'Up to 12,000 Unicode code points; forbidden for gate_forward.' },
        gateId: { type: 'string', description: 'Current GO_SMOKE/GO_FULL gate for gate_forward.' },
        inReplyTo: { type: 'string', description: 'Required for ack; bootstrap ack must name this role’s bootstrapMessageId.' },
      },
      output: jsonOutput,
      execute: (args, exec) => orchestrator.send(args, exec),
    }),
    defineTool({
      name: 'research_orchestration_gate',
      description: 'Reviewer signs an immutable gate revision and persists its lead decision plus any required GPU revocation atomically.',
      parameters: {
        gateId: { type: 'string', description: 'Reuse only with the identical payload for idempotent notification retry.' },
        decision: { type: 'string', enum: ['GO_SMOKE', 'GO_FULL', 'GO_PLAN', 'CONDITIONAL', 'GO_CLOSEOUT', 'STOP & FIX', 'HOLD'], required: true },
        commitSha: { type: 'string', description: 'Lowercase 40/64 hex SHA; required for GO_SMOKE/GO_FULL.' },
        scope: { type: 'string', required: true, description: 'Exact authorized scope, up to 12,000 Unicode code points.' },
        summary: { type: 'string', required: true, description: 'Decision summary, up to 12,000 Unicode code points.' },
        evidence: { type: 'array', items: { type: 'string' }, required: true, description: '1–20 evidence items, each at most 2,000 Unicode code points.' },
        q1: { type: 'string', description: 'Data and artifact authenticity: are actual inputs, data, code, artifacts, and results present and consistent? For GO_PLAN, assess prerequisite inputs and question/artifact boundaries instead. Required except for HOLD; at most 2,000 Unicode code points.' },
        q2: { type: 'string', description: 'Baseline execution and parameter equivalence: were baseline and candidate actually run with equivalent parameters, conditions, and budgets? For GO_PLAN, assess baseline fairness and explicit budget/comparison scope. Required except for HOLD; at most 2,000 Unicode code points.' },
        q3: { type: 'string', description: 'Claim strength versus evidence: state EXACT when evidence directly supports the claim, or NARROWER when it supports only a narrowed claim, and specify that boundary. Required except for HOLD; at most 2,000 Unicode code points.' },
        q4: { type: 'string', description: 'Active falsification: propose and actually check at least one counterexample or alternative explanation; cite file:line source text or a verifiable SHA-256. Required except for HOLD; at most 2,000 Unicode code points.' },
        review: { ...reviewParameter, description: 'Formal review must provide this audit object. Omit only for legacy replay; null/{} are invalid. All text limits are Unicode code points and canonical JSON is limited to 64 KiB.' },
      },
      output: jsonOutput,
      execute: (args, exec) => orchestrator.gate(args, exec),
    }),
    defineTool({
      name: 'research_orchestration_verify',
      description: 'GPU checks the latest durable gate, accepted forward, target requestId+envelope hash, exact commit/scope, and run state; returns valid, invalid, or unknown.',
      parameters: {
        messageId: { type: 'string', required: true },
        gateId: { type: 'string', required: true },
        commitSha: { type: 'string', required: true },
        scope: { type: 'string', required: true },
      },
      output: jsonOutput,
      execute: (args, exec) => orchestrator.verify(args, exec),
    }),
    defineTool({
      name: 'research_orchestration_recover',
      description: 'Reconcile bounded durable histories and permitted pending/unknown outbox items, resume lead start, and establish ack ready evidence.',
      parameters: {},
      output: jsonOutput,
      execute: (args, exec) => orchestrator.recover(args, exec),
    }),
    defineTool({
      name: 'research_orchestration_status',
      description: 'Read bounded orchestration metadata for the caller’s run; accepted delivery does not mean task completion or remote stop.',
      parameters: {
        offset: { type: 'integer', description: 'Zero-based newest-first delivery offset.' },
        limit: { type: 'integer', description: 'Delivery page size, clamped to 1–100; defaults to 50.' },
      },
      output: jsonOutput,
      execute: (args, exec) => orchestrator.status(args, exec),
    }),
    defineTool({
      name: 'research_audit',
      description: 'Run one vendored llm-research Python audit CLI (dataset, stats, paper, paper card, or rebuttal) with read-only safety checks.',
      parameters: {
        script: { type: 'string', enum: ['audit_paper_card', 'audit_dataset', 'audit_stats', 'audit_paper', 'audit_rebuttal'], required: true, description: 'Vendored audit script to run.' },
        args: { type: 'array', items: { type: 'string' }, description: 'CLI arguments. Known write/network flags are blocked; at most 64 short strings.' },
        cwd: { type: 'string', description: 'Project working directory; defaults to the calling Session cwd.' },
        timeoutMs: { type: 'integer', description: '1,000–120,000 ms; defaults to 30,000.' },
      },
      output: jsonOutput,
      execute: (args, exec) => runAudit(args, exec?.agent?.session?.header?.cwd ?? process.cwd()),
    }),
    defineTool({
      name: 'research_dashboard',
      description: 'Collect the vendored read-only research dashboard snapshot (overview, stages, precompute, audits, anomalies) without reading Holdout contents.',
      parameters: {
        projectRoot: { type: 'string', description: 'Project root to inspect; omit for the registered/default project.' },
        tab: { type: 'string', enum: ['overview', 'stages', 'precompute', 'audits', 'anomalies'], description: 'Dashboard tab to collect.' },
        dataDir: { type: 'string', description: 'Optional plugin data directory for the project registry and cache.' },
        cwd: { type: 'string', description: 'Working directory for the bridge; defaults to the calling Session cwd.' },
      },
      output: jsonOutput,
      execute: (args, exec) => runDashboard(args, exec?.agent?.session?.header?.cwd ?? process.cwd()),
    }),
    defineTool({
      name: 'research_library',
      description: 'Return absolute paths to all six vendored skills, five audit CLIs, dashboard bridge/assets, and rule files.',
      parameters: {},
      output: jsonOutput,
      execute: () => libraryIndex(),
    }),
  ]
}

export async function apply(ctx) {
  const store = new RunStore(ctx.storageDomain, researchDomain)
  await store.open()
  let modelSelectionHandle
  try {
    modelSelectionHandle = await ctx.sessionProjections.register(modelSelectionProjectionDefinition)
  } catch (error) {
    await store.close()
    throw error
  }
  ctx.effect(() => async () => {
    await modelSelectionHandle.dispose()
    await store.close()
  }, 'llm-research-orchestration: storage and projection lifecycle')

  const orchestrator = new ResearchOrchestrator({
    store,
    sessionController: ctx.sessionController,
    workspaceRegistry: ctx.workspaceRegistry,
    agentPresets: ctx.agentPresets,
    agents: ctx.agents,
    modelSelectionHandle,
  })
  await orchestrator.initializeRoleCache()
  ctx.effect(() => ctx.tools.guard(execution => {
    const role = orchestrator.roleForAgent(execution.agent)
    if ((role === 'reviewer' || role === 'gpu') && execution.name === 'read'
      && isAntigravityResourcePath(execution.arguments?.file_path)) {
      return undefined
    }
    return roleToolDenial(role, execution.name)
  }), 'llm-research-orchestration: role tool guard')
  for (const definition of createToolDefinitions(orchestrator)) {
    ctx.effect(() => ctx.tools.register(definition), `llm-research-orchestration: ${definition.name}`)
  }
  ctx.effect(() => ctx.systemPrompt.section({
    name: 'research-orchestration-discovery',
    order: 740,
    text: ({ scope }) => orchestrator.promptForAgent(scope),
  }), 'llm-research-orchestration: role-aware discovery')
  registerDashboardRoutes(ctx)
}

function registerDashboardRoutes(ctx) {
  if (ctx.webServer === undefined) return
  const htmlPath = fileURLToPath(new URL('./client/dashboard.html', import.meta.url))
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/llm-research/dashboard.html',
    handler: (req, res) => {
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.statusCode = 405
        res.setHeader('allow', 'GET, HEAD')
        res.end()
        return
      }
      try {
        const html = readFileSync(htmlPath, 'utf8')
        res.statusCode = 200
        res.setHeader('content-type', 'text/html; charset=utf-8')
        res.end(html)
      } catch (error) {
        res.statusCode = 500
        res.end(String(error.message ?? error))
      }
    },
  }), 'llm-research-orchestration: dashboard html')
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: '/llm-research/dashboard',
    handler: async (req, res) => {
      if (req.method !== 'GET') {
        res.statusCode = 405
        res.setHeader('allow', 'GET')
        res.end()
        return
      }
      try {
        const url = new URL(req.url ?? '/', 'http://dsh.local')
        const result = await runDashboard({
          projectRoot: url.searchParams.get('projectRoot') ?? undefined,
          tab: url.searchParams.get('tab') ?? 'overview',
          cwd: process.cwd(),
        })
        res.statusCode = 200
        res.setHeader('content-type', 'application/json; charset=utf-8')
        res.end(JSON.stringify(result))
      } catch (error) {
        res.statusCode = 500
        res.setHeader('content-type', 'application/json; charset=utf-8')
        res.end(JSON.stringify({ error: String(error.message ?? error) }))
      }
    },
  }), 'llm-research-orchestration: dashboard data')
}
