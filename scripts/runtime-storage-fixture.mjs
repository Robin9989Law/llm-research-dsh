import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { z } from 'zod'
import { DomainFacility } from '@deepseek-ai/dsh-storage-domain'
import { apply } from '../index.js'
import { ResearchOrchestrator } from '../lib/orchestrator.js'
import { researchDomain, runRecordSchema } from '../lib/schema.js'
import { RunStore } from '../lib/store.js'

const ROLE_STAGES = ['planned', 'created', 'attached', 'model-applied', 'renamed', 'bootstrap-pending', 'bootstrap-accepted']

// The 1.0.0 persisted gate shape had no review field and was strict. A record
// written by 1.1.0 with review must be rejected by that older reader, so a
// downgrade is fail-closed rather than silently dropping audit data.
const legacyGateSchema = z.object({
  decision: z.enum(['GO_SMOKE', 'GO_FULL', 'GO_PLAN', 'CONDITIONAL', 'GO_CLOSEOUT', 'STOP & FIX', 'HOLD']),
  commitSha: z.string().max(64).nullable().optional(),
  scope: z.string().min(1).max(24_000),
  summary: z.string().min(1).max(24_000),
  evidence: z.array(z.string().min(1).max(4_000)).min(1).max(20),
  q1: z.string().min(1).max(4_000).optional(),
  q2: z.string().min(1).max(4_000).optional(),
  q3: z.string().min(1).max(4_000).optional(),
  q4: z.string().min(1).max(4_000).optional(),
  gateId: z.string().min(1).max(256),
  revision: z.number().int().positive(),
  payloadHash: z.string().regex(/^[a-f0-9]{64}$/),
  createdAt: z.string().datetime({ offset: true }),
}).strict()

function plannedRole(sessionId) {
  return {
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
  }
}

function validRun(runId = 'run-runtime-storage') {
  return runRecordSchema.parse({
    version: 1,
    runId,
    status: 'starting',
    leadSessionId: 'session-lead',
    cwd: '/work',
    workspaceId: null,
    agentPreset: 'preset-runtime',
    modelSnapshot: { provider: 'provider', model: 'model', reasoningEffort: 'high' },
    roles: { reviewer: plannedRole('session-reviewer'), gpu: plannedRole('session-gpu') },
    revision: 0,
    gates: [],
    deliveries: [],
    createdAt: '2026-01-01T00:00:00.000Z',
    updatedAt: '2026-01-01T00:00:00.000Z',
    closedAt: null,
    degradedReason: null,
  })
}

/** In-memory KV medium only; DomainFacility, its write chain and RunStore are real ASAR code. */
function realStorageFixture() {
  const records = {}
  const backups = []
  let writes = 0
  const unit = {
    async loadAll() {
      return { global: null, tables: { runs: structuredClone(records) } }
    },
    async putRecord(_table, key, value) {
      writes += 1
      records[key] = structuredClone(value)
    },
    async backupRecord(table, key) {
      const backup = `${table}:${key}`
      backups.push(backup)
      delete records[key]
      return backup
    },
    async close() {},
  }
  const ctx = {
    emit() {},
    logger: { warn() {}, error() {} },
    storage: { backend: { get: () => ({ kv: { open: async () => unit } }) } },
  }
  const facility = new DomainFacility(ctx, { backend: 'memory' })
  return { facility, records, backups, get writes() { return writes } }
}

async function openStore(fixture) {
  const store = new RunStore(fixture.facility, researchDomain)
  await store.open()
  return store
}

function startHarness(store, { snapshot = validRun().modelSnapshot, preset = 'preset-runtime', cwd = '/work' } = {}) {
  let creates = 0
  const lead = {
    id: 'session-lead',
    session: { id: 'session-lead', header: { cwd }, seq: 0 },
    model: { current: () => snapshot },
  }
  const orchestrator = new ResearchOrchestrator({
    store,
    sessionController: {
      async create() { creates += 1; throw new Error('create must not be reached') },
      async list() { return { items: [] } },
    },
    workspaceRegistry: { list: () => [], get: () => undefined },
    agentPresets: { presetForSession: () => preset },
    agents: { turnBoundaryOf: () => ({}) },
    modelSelectionHandle: { stateOf: () => ({}) },
    realpath: async value => value,
  })
  return { orchestrator, exec: { agent: lead, signal: new AbortController().signal }, get creates() { return creates } }
}

export async function runRuntimeStorageFixture() {
  assert.equal(researchDomain.invalidRecords, undefined)
  assert.deepEqual(ROLE_STAGES.slice(-1), ['bootstrap-accepted'])

  const roundTrip = realStorageFixture()
  const first = await openStore(roundTrip)
  const original = validRun()
  const legacyGate = {
    decision: 'GO_PLAN',
    commitSha: null,
    scope: 'legacy scope',
    summary: 'legacy gate without review',
    evidence: ['legacy evidence'],
    q1: 'q1', q2: 'q2', q3: 'q3', q4: 'q4',
    gateId: 'gate-legacy',
    revision: 1,
    payloadHash: 'a'.repeat(64),
    createdAt: '2026-01-01T00:00:01.000Z',
  }
  const reviewedGate = {
    ...legacyGate,
    gateId: 'gate-reviewed',
    revision: 2,
    payloadHash: 'b'.repeat(64),
    review: {
      stage: '0_PLAN',
      lane: 'FULL_BLIND_GATE',
      findings: [{
        id: 'F-1', severity: 'P1', origin: 'prior_open',
        fileLine: 'lib/prompts.js:14', counterexample: 'reuse old subagent',
      }],
    },
  }
  original.gates = [legacyGate, reviewedGate]
  await first.put(original.runId, original)
  await first.close()
  const second = await openStore(roundTrip)
  const reopened = await second.get(original.runId)
  assert.equal(reopened.runId, original.runId)
  assert.equal(reopened.roles.reviewer.sessionId, original.roles.reviewer.sessionId)
  assert.equal(reopened.roles.gpu.sessionId, original.roles.gpu.sessionId)
  assert.deepEqual(reopened.roles, original.roles)
  assert.equal(reopened.gates[0].review, undefined)
  assert.deepEqual(reopened.gates[1].review, reviewedGate.review)
  assert.equal(legacyGateSchema.safeParse(reopened.gates[0]).success, true)
  assert.equal(legacyGateSchema.safeParse(reopened.gates[1]).success, false, '1.0.0 reader rejects review-bearing gates')

  const writesBeforeInvalid = roundTrip.writes
  await assert.rejects(second.put('run-invalid', { ...original, runId: 'run-invalid', cwd: 'x'.repeat(4097) }), /schema validation/)
  await assert.rejects(second.update(original.runId, current => ({ ...current, agentPreset: 'x'.repeat(513) })), /schema validation/)
  assert.equal(roundTrip.writes, writesBeforeInvalid, 'invalid writes never reach the durable medium')
  assert.equal((await second.get(original.runId)).agentPreset, original.agentPreset)
  await second.close()

  const rejected = []
  for (const [field, value] of [
    ['provider', 'p'.repeat(257)],
    ['model', 'm'.repeat(257)],
    ['reasoningEffort', 'r'.repeat(129)],
  ]) {
    const fixture = realStorageFixture()
    const store = await openStore(fixture)
    const harness = startHarness(store, { snapshot: { ...validRun().modelSnapshot, [field]: value } })
    await assert.rejects(harness.orchestrator.start({}, harness.exec), /exceeds the durable schema limit/)
    assert.equal(harness.creates, 0)
    assert.deepEqual(await store.list(), [])
    assert.equal(fixture.writes, 0)
    rejected.push(field)
    await store.close()
  }
  for (const [field, options] of [
    ['preset', { preset: 'p'.repeat(513) }],
    ['cwd', { cwd: `/work/${'x'.repeat(4096)}` }],
  ]) {
    const fixture = realStorageFixture()
    const store = await openStore(fixture)
    const harness = startHarness(store, options)
    await assert.rejects(harness.orchestrator.start({}, harness.exec), /exceeds the durable schema limit|at most 4096/)
    assert.equal(harness.creates, 0)
    assert.deepEqual(await store.list(), [])
    assert.equal(fixture.writes, 0)
    rejected.push(field)
    await store.close()
  }

  const corrupt = realStorageFixture()
  const beforeCorruption = await openStore(corrupt)
  await beforeCorruption.put('run-corrupt', validRun('run-corrupt'))
  await beforeCorruption.close()
  corrupt.records['run-corrupt'].modelSnapshot.provider = 'p'.repeat(257)
  assert.equal(runRecordSchema.safeParse(corrupt.records['run-corrupt']).success, false)
  let creates = 0
  let projections = 0
  await assert.rejects(apply({
    storageDomain: corrupt.facility,
    sessionProjections: { async register() { projections += 1; throw new Error('must not register') } },
    sessionController: { async create() { creates += 1; throw new Error('must not create') } },
    tools: { register() { throw new Error('must not register tools') } },
    systemPrompt: { section() { throw new Error('must not register prompt') } },
    workspaceRegistry: { list: () => [], get: () => undefined },
    agentPresets: { presetForSession: () => 'preset-runtime' },
    agents: { turnBoundaryOf: () => ({}) },
    effect() { throw new Error('must not install effects') },
  }), error => error?.code === 'invalid-record')
  assert.equal(creates, 0)
  assert.equal(projections, 0)
  assert.deepEqual(corrupt.backups, [], 'authoritative corruption is never backup-and-skip')
  await corrupt.facility.closeAll()

  return {
    ok: true,
    realDomainFacility: true,
    realRunStore: true,
    domain: researchDomain.name,
    domainVersion: researchDomain.version,
    invalidRecords: researchDomain.invalidRecords ?? null,
    validRoundTrip: {
      runId: reopened.runId,
      reviewerSessionId: reopened.roles.reviewer.sessionId,
      gpuSessionId: reopened.roles.gpu.sessionId,
      mappingPreserved: true,
      legacyGateUpgrade: true,
      reviewGateRoundTrip: true,
      reviewDowngradeFailClosed: true,
    },
    rejectedBeforeIntent: rejected,
    invalidWritesRefused: true,
    invalidWritesReachedMedium: false,
    corruptReopen: {
      errorCode: 'invalid-record',
      rolesCreated: creates,
      projectionsRegistered: projections,
      backups: corrupt.backups,
    },
  }
}

const invokedPath = process.argv[1] === undefined ? null : resolve(process.argv[1])
if (invokedPath === fileURLToPath(import.meta.url)) {
  const result = await runRuntimeStorageFixture()
  console.log(JSON.stringify(result))
}
