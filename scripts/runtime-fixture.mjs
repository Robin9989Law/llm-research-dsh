import assert from 'node:assert/strict'
import { modelSelectionProjectionDefinition } from '@deepseek-ai/dsh-agent'
import { apply, createToolDefinitions, inject } from '../index.js'
import { runRecordSchema } from '../lib/schema.js'

assert.equal(modelSelectionProjectionDefinition.key, 'modelSelection')
assert.equal(typeof modelSelectionProjectionDefinition.apply, 'function')
const emptyRole = sessionId => ({
  sessionId,
  actualSessionId: null,
  stage: 'planned',
  bootstrapMessageId: null,
  bootstrapAcceptedAt: null,
  ackMessageId: null,
  ackAcceptedAt: null,
  readyAt: null,
  modelAppliedAt: null,
  modelEvidenceSeq: null,
  presetEvidence: null,
  lastError: null,
})
const parsedRecord = runRecordSchema.parse({
  version: 1,
  runId: 'run-runtime',
  status: 'starting',
  leadSessionId: 'session-lead',
  cwd: '/work',
  workspaceId: null,
  agentPreset: 'preset-runtime',
  modelSnapshot: { provider: 'provider', model: 'model', reasoningEffort: 'high' },
  roles: { reviewer: emptyRole('session-reviewer'), gpu: emptyRole('session-gpu') },
  revision: 0,
  gates: [],
  deliveries: [],
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-01T00:00:00.000Z',
  closedAt: null,
  degradedReason: null,
})
assert.equal(parsedRecord.version, 1)

const tools = new Map()
const sections = []
const routes = []
const disposers = []
const records = new Map()
const projectionRegistrations = []
const domain = {
  name: 'llm_research_orchestration',
  table(name) {
    assert.equal(name, 'runs')
    return {
      get: key => records.get(key),
      entries: () => records.entries(),
      async put(key, value) { records.set(key, structuredClone(value)) },
      async update(key, transform) {
        const next = transform(structuredClone(records.get(key)))
        records.set(key, structuredClone(next))
        return next
      },
    }
  },
  async close() {},
}
const ctx = {
  storageDomain: {
    get: () => undefined,
    open: async spec => {
      assert.equal(spec.name, 'llm_research_orchestration')
      assert.equal(spec.version, 1)
      assert.equal(typeof spec.tables.runs.valueSchema.parse, 'function')
      return domain
    },
  },
  sessionProjections: {
    async register(definition) {
      // Simulate the built-in owner already sharing this exact projection key.
      projectionRegistrations.push(definition.key)
      assert.equal(definition, modelSelectionProjectionDefinition)
      return {
        stateOf: () => ({ pending: null, lastUsed: null }),
        async dispose() {},
      }
    },
  },
  tools: {
    register(definition) {
      assert.equal(tools.has(definition.name), false)
      tools.set(definition.name, definition)
      return () => tools.delete(definition.name)
    },
    guard() {
      return () => {}
    },
  },
  systemPrompt: {
    section(section) {
      sections.push(section)
      return () => {}
    },
  },
  webServer: {
    register(route) {
      routes.push(route)
      return () => {}
    },
  },
  sessionController: {},
  workspaceRegistry: { list: () => [], get: () => undefined },
  agentPresets: { presetForSession: () => 'preset-test' },
  agents: {
    turnBoundaryOf: () => ({
      lastTurn: 0,
      openTurnStartSeq: null,
      lastStepStartSeq: null,
      lastStepBoundary: null,
    }),
  },
  effect(callback) {
    const dispose = callback()
    disposers.push(dispose)
    return dispose
  },
  on() {
    return () => {}
  },
}

// An existing registration of the same public definition must not block this plugin.
await ctx.sessionProjections.register(modelSelectionProjectionDefinition)
await apply(ctx)
assert.deepEqual(projectionRegistrations, ['modelSelection', 'modelSelection'])
assert.deepEqual([...tools.keys()].sort(), [
  'research_audit',
  'research_dashboard',
  'research_library',
  'research_orchestration_gate',
  'research_orchestration_recover',
  'research_orchestration_send',
  'research_orchestration_start',
  'research_orchestration_status',
  'research_orchestration_verify',
])
assert.deepEqual(inject, [
  'tools', 'systemPrompt', 'sessionController', 'storageDomain',
  'workspaceRegistry', 'agentPresets', 'sessionProjections', 'agents', 'webServer',
])
assert.equal(sections.length, 1)
assert.deepEqual(routes.map(route => route.path).sort(), ['/llm-research/dashboard', '/llm-research/dashboard.html'])
assert.equal(typeof sections[0].text, 'function')
assert.match(sections[0].text({ scope: { id: 'session-unknown' } }), /Accepted delivery is not task completion/)
for (const definition of tools.values()) {
  assert.equal(typeof definition.execute, 'function')
  assert.equal(definition.isConcurrencySafe, undefined)
  const parameterNames = Object.keys(definition.parameters.properties ?? {})
  for (const forbidden of ['caller', 'from', 'sessionId']) {
    assert.equal(parameterNames.includes(forbidden), false, `${definition.name} exposes forged identity parameter ${forbidden}`)
  }
}

const fakeOrchestrator = Object.fromEntries([
  'start', 'send', 'gate', 'verify', 'recover', 'status',
].map(name => [name, async () => ({ name })]))
const definitions = createToolDefinitions(fakeOrchestrator)
const exampleArgs = {
  research_orchestration_start: {},
  research_orchestration_send: { kind: 'message', to: 'reviewer', text: 'hello' },
  research_orchestration_gate: { decision: 'HOLD', scope: 'scope', summary: 'summary', evidence: ['evidence'] },
  research_orchestration_verify: { messageId: 'msg', gateId: 'gate', commitSha: 'a'.repeat(40), scope: 'scope' },
  research_orchestration_recover: {},
  research_orchestration_status: {},
  research_library: {},
  research_audit: { script: 'audit_paper_card', args: ['--help'] },
  research_dashboard: { tab: 'overview' },
}
for (const definition of definitions) {
  if (['research_audit', 'research_dashboard'].includes(definition.name)) continue
  const value = await definition.execute(exampleArgs[definition.name], { signal: new AbortController().signal })
  assert.equal(typeof value.name, 'string')
  assert.equal(definition.output.schema.type, 'object')
  assert.equal(definition.output.render({}, value)[0].type, 'text')
}
const registeredToolCount = tools.size
for (const dispose of disposers.reverse()) await dispose()
console.log(JSON.stringify({
  ok: true,
  tools: registeredToolCount,
  sharedProjectionRegistrations: projectionRegistrations.length,
  modelSelectionExport: true,
  publicTurnBoundaryService: typeof ctx.agents.turnBoundaryOf === 'function',
}))
