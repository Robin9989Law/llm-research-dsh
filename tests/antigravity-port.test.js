import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createHarness, forwardGate, gateInput, signGate, startActive, M } from './helpers/fake.js'
import {
  assertReviewCombination,
  normalizeReview,
  REVIEW_LANES,
  REVIEW_STAGES,
} from '../lib/review.js'
import { canonicalGateInput, normalizeGateInput } from '../lib/gates.js'
import { gatePayloadHash } from '../lib/envelope.js'
import { AUDIT_SCRIPTS, VENDOR_ROOT, libraryIndex, validateAuditArgs } from '../lib/audit.js'
import {
  ANTIGRAVITY_RESOURCE_DIR,
  isAntigravityResourcePath,
  LEAD_TOOL_DISCOVERY,
  rolePrompt,
  roleToolDenial,
  roleToolDenylist,
} from '../lib/prompts.js'

const DECISIONS = ['GO_PLAN', 'GO_SMOKE', 'GO_FULL', 'GO_CLOSEOUT', 'CONDITIONAL', 'STOP & FIX', 'HOLD']
const BASE_REVIEW = {
  stage: '0_PLAN',
  lane: 'FULL_BLIND_GATE',
  findings: [{
    id: 'F-1',
    severity: 'P1',
    origin: 'prior_open',
    fileLine: 'lib/prompts.js:14',
    counterexample: 'reuse old subagent and claim blind review',
  }],
}

test('role prompts encode coordinator, fresh blind reviewer and delegated GPU discipline', () => {
  const coordinator = rolePrompt('coordinator', 'run-1', 'active')
  assert.match(coordinator, /只负责代码实现/)
  assert.match(coordinator, /严禁本会话评审/)
  assert.match(coordinator, /评审一律派 reviewer/)
  assert.match(coordinator, /实验一律派 gpu/)
  assert.match(coordinator, /reviews\/\*\.md 对你只读/)

  const reviewer = rolePrompt('reviewer', 'run-1', 'active')
  assert.match(reviewer, /全新零先验只读子会话/)
  assert.match(reviewer, /fresh subagent/)
  assert.match(reviewer, /严禁 subagent_fork/)
  assert.match(reviewer, /主上下文不得亲自读码/)

  const gpu = rolePrompt('gpu', 'run-1', 'active')
  assert.match(gpu, /所有同步、0-GPU Pre-Sync、冒烟\/全量、回拉与核验实验任务必须派给子 agent/)
  assert.match(gpu, /EXPLORE_SMALL_N/)
  assert.match(gpu, /先测后评/)
  assert.doesNotMatch(gpu, /包括探索性小规模执行.*必须先调用 research_orchestration_verify/)
  assert.match(gpu, /N>32/)
  assert.match(gpu, /FULL_BLIND_GATE/)
  assert.match(gpu, /不是全工具硬隔离/)

  assert.match(rolePrompt('reviewer', 'run-1', 'closed'), /已 closed.*无执行权/s)
  assert.match(rolePrompt('reviewer', 'run-1', 'starting'), /无执行授权/)
  assert.match(rolePrompt('reviewer', 'run-1', 'degraded'), /无执行授权/)
  assert.equal(rolePrompt('unknown', 'run-1', 'active'), LEAD_TOOL_DISCOVERY)
  assert.match(ANTIGRAVITY_RESOURCE_DIR, /docs\/antigravity\/$/)

  assert.deepEqual(roleToolDenylist('coordinator'), [])
  assert.ok(roleToolDenylist('reviewer').includes('read'))
  assert.ok(roleToolDenylist('reviewer').includes('bash'))
  assert.ok(roleToolDenylist('reviewer').includes('subagent_fork'))
  assert.ok(!roleToolDenylist('reviewer').includes('subagent'))
  assert.ok(roleToolDenylist('gpu').includes('write'))
  assert.ok(roleToolDenylist('gpu').includes('run_code'))
  assert.match(roleToolDenial('reviewer', 'read'), /dispatch this work to a fresh subagent/)
  assert.equal(roleToolDenial('reviewer', 'subagent'), undefined)
  assert.equal(roleToolDenial('coordinator', 'read'), undefined)
  assert.equal(isAntigravityResourcePath(`${ANTIGRAVITY_RESOURCE_DIR}multi-session-research-ops.md`), true)
  assert.equal(isAntigravityResourcePath('/Users/robinlaw/Downloads/测试/科研插件/llm-research-dsh/lib/prompts.js'), false)
})

test('role cache resolves all three roles after start, survives restart and marks closed runs', async () => {
  const h = await createHarness()
  const active = await startActive(h)
  const reviewer = h.sessionController.sessions.get(active.roles.reviewer.sessionId)
  const gpu = h.sessionController.sessions.get(active.roles.gpu.sessionId)

  assert.match(h.orchestrator.promptForAgent(h.leadAgent), /role: coordinator/)
  assert.match(h.orchestrator.promptForAgent(reviewer.agent), /role: reviewer/)
  assert.match(h.orchestrator.promptForAgent(gpu.agent), /role: gpu/)
  assert.equal(h.orchestrator.promptForAgent({ id: 'session-unknown' }), LEAD_TOOL_DISCOVERY)
  assert.equal(h.orchestrator.promptForAgent({ session: { id: '' } }), LEAD_TOOL_DISCOVERY)


  const restarted = new h.orchestrator.constructor({
    store: h.store,
    sessionController: h.sessionController,
    workspaceRegistry: h.workspaceRegistry,
    agentPresets: { presetForSession: session => session.currentPreset },
    agents: h.agents,
    modelSelectionHandle: h.modelSelectionHandle,
    realpath: async path => path,
    clock: () => 10_000,
  })
  await restarted.initializeRoleCache()
  assert.match(restarted.promptForAgent(h.leadAgent), /role: coordinator/)
  assert.match(restarted.promptForAgent(reviewer.agent), /role: reviewer/)

  await signGate(h, { decision: 'GO_CLOSEOUT', commitSha: null })
  await h.orchestrator.initializeRoleCache()
  assert.match(h.orchestrator.promptForAgent(h.leadAgent), /已 closed.*无执行权/s)
  assert.match(h.orchestrator.promptForAgent(reviewer.agent), /已 closed.*无执行权/s)
})

test('review normalization is strict, ordered and code-point bounded', () => {
  const review = normalizeReview(BASE_REVIEW, 'GO_PLAN')
  assert.deepEqual(review.findings.map(item => item.id), ['F-1'])
  assert.equal(review.userRuling, undefined)
  assert.equal(review.deadlock, undefined)

  const full = normalizeReview({
    ...BASE_REVIEW,
    findings: [
      BASE_REVIEW.findings[0],
      { ...BASE_REVIEW.findings[0], id: 'F-2', severity: 'P2', origin: 'non_blocking' },
    ],
    userRuling: { userQuote: '探索先测后评', scopeLocked: 'N<=32', requiredClaimDisclosure: '探索性' },
    deadlock: {
      findingId: 'F-1', consecutiveStopFixRounds: 2, frozen: true, gpuHold: true,
      coreDisagreement: 'x', evidence: 'y', impactBoundary: 'z', resolutionPath: 'user-ruling',
    },
  }, 'STOP & FIX')
  assert.deepEqual(full.findings.map(item => item.id), ['F-1', 'F-2'])
  assert.equal(full.userRuling.userQuote, '探索先测后评')
  assert.equal(full.deadlock.consecutiveStopFixRounds, 2)

  assert.throws(() => normalizeReview(null, 'GO_PLAN'), /strict object/)
  assert.throws(() => normalizeReview({}, 'GO_PLAN'), /findings/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, extra: true }, 'GO_PLAN'), /unknown field/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, findings: new Array(21).fill(BASE_REVIEW.findings[0]) }, 'GO_PLAN'), /at most 20/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, findings: [{ ...BASE_REVIEW.findings[0], severity: 'P9' }] }, 'GO_PLAN'), /severity/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, findings: [{ ...BASE_REVIEW.findings[0], origin: 'other' }] }, 'GO_PLAN'), /origin/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, deadlock: { findingId: 'F-1' } }, 'STOP & FIX'), /must be 2/)
  assert.throws(() => normalizeReview({
    ...BASE_REVIEW,
    deadlock: {
      findingId: 'F-9', consecutiveStopFixRounds: 2, frozen: true, gpuHold: true,
      coreDisagreement: 'x', evidence: 'y', impactBoundary: 'z', resolutionPath: 'user-ruling',
    },
  }, 'STOP & FIX'), /must reference an item/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, userRuling: null }, 'GO_PLAN'), /strict object/)
  assert.throws(() => normalizeReview({ ...BASE_REVIEW, findings: [{ ...BASE_REVIEW.findings[0], counterexample: '😀'.repeat(2001) }] }, 'GO_PLAN'), /1–2000/)
  assert.throws(() => normalizeReview({
    ...BASE_REVIEW,
    findings: Array.from({ length: 20 }, (_, index) => ({
      ...BASE_REVIEW.findings[0],
      id: `F-${index}`,
      counterexample: '😀'.repeat(2_000),
    })),
  }, 'GO_PLAN'), /exceeds 65536/)
})

test('all 112 stage × decision × lane combinations follow the two conjunctive matrices', () => {
  const stagesByDecision = {
    GO_PLAN: ['0_PLAN'],
    GO_SMOKE: ['1_CODE', '3_SMOKE'],
    GO_FULL: ['3_SMOKE'],
    GO_CLOSEOUT: ['4_CLOSEOUT'],
    CONDITIONAL: REVIEW_STAGES,
    'STOP & FIX': REVIEW_STAGES,
    HOLD: REVIEW_STAGES,
  }
  const lanesByDecision = {
    GO_PLAN: ['FULL_BLIND_GATE'],
    GO_SMOKE: ['FULL_BLIND_GATE', 'EXPLORE_SMALL_N'],
    GO_FULL: ['FULL_BLIND_GATE'],
    GO_CLOSEOUT: REVIEW_LANES,
    CONDITIONAL: REVIEW_LANES,
    'STOP & FIX': REVIEW_LANES,
    HOLD: REVIEW_LANES,
  }
  let accepted = 0
  let rejected = 0
  for (const decision of DECISIONS) {
    for (const stage of REVIEW_STAGES) {
      for (const lane of REVIEW_LANES) {
        const review = { ...BASE_REVIEW, stage, lane }
        const expected = stagesByDecision[decision].includes(stage) && lanesByDecision[decision].includes(lane)
        if (expected) {
          assert.doesNotThrow(() => assertReviewCombination(decision, review), `${decision}/${stage}/${lane}`)
          accepted += 1
        } else {
          assert.throws(() => assertReviewCombination(decision, review), `${decision}/${stage}/${lane}`)
          rejected += 1
        }
      }
    }
  }
  assert.equal(accepted, 58)
  assert.equal(rejected, 54)
})

test('review is omitted from legacy gate payloads and participates in hash/envelope when present', () => {
  const legacy = {
    decision: 'GO_PLAN', commitSha: null, scope: 's', summary: 'm', evidence: ['e'],
    q1: 'a', q2: 'b', q3: 'c', q4: 'd',
  }
  const legacyCanonical = canonicalGateInput(legacy)
  assert.doesNotMatch(legacyCanonical, /"review"/)
  assert.equal(gatePayloadHash(legacy), '53ddfca013c790d7c23126b1002d3263401b4c1f1c7545313ea78e9d32ac19ce')
  assert.equal(gatePayloadHash(legacy), gatePayloadHash({ ...legacy }))

  const withReview = normalizeGateInput({ ...legacy, review: BASE_REVIEW })
  assert.deepEqual(withReview.review, BASE_REVIEW)
  assert.notEqual(gatePayloadHash(legacy), gatePayloadHash(withReview))
  assert.match(gatePayloadHash(withReview), /^[a-f0-9]{64}$/)
})

test('structured review persists through gate, forward and verify without widening authorization', async () => {
  const h = await createHarness()
  await startActive(h)
  const review = { ...BASE_REVIEW, stage: '1_CODE' }
  const gate = await signGate(h, { review })
  const run = await h.run()
  const storedGate = run.gates.at(-1)
  assert.deepEqual(storedGate.review, review)
  const status = await h.orchestrator.status({}, h.exec())
  assert.equal(status.recentGates[0].reviewPresent, true)
  assert.deepEqual(status.recentGates[0].review, { stage: '1_CODE', lane: 'FULL_BLIND_GATE', findingsCount: 1 })

  const forwarded = await forwardGate(h, gate.gateId)
  const gpu = h.sessionController.sessions.get(run.roles.gpu.sessionId)
  const verified = await h.orchestrator.verify({
    messageId: forwarded.messageId,
    gateId: gate.gateId,
    commitSha: storedGate.commitSha,
    scope: storedGate.scope,
  }, h.exec(gpu))
  assert.equal(verified.result, 'valid')

  const reviewer = h.sessionController.sessions.get(run.roles.reviewer.sessionId)
  await assert.rejects(
    h.orchestrator.gate(gateInput({
      gateId: gate.gateId,
      review: { ...review, findings: [{ ...review.findings[0], counterexample: 'changed payload' }] },
    }), h.exec(reviewer)),
    /cannot be reused with a different payload/,
  )
})

test('migrated resources respect line/byte/token budgets and ship the upstream MIT notice verbatim', () => {
  const budgets = {
    'multi-session-research-ops.md': { lines: 180, bytes: 16 * 1024 },
    'handoff-templates.md': { lines: 240, bytes: 20 * 1024 },
    'gpu-experiment-ops.md': { lines: 180, bytes: 16 * 1024 },
    'epistemic-discipline.md': { lines: 40, bytes: 4 * 1024 },
    'research-redlines.md': { lines: 180, bytes: 16 * 1024 },
    'workspace-layout.md': { lines: 80, bytes: 8 * 1024 },
  }
  for (const [file, budget] of Object.entries(budgets)) {
    const text = readFileSync(join(ANTIGRAVITY_RESOURCE_DIR, file), 'utf8')
    const bytes = Buffer.byteLength(text, 'utf8')
    assert.ok(text.trim().length > 0, file)
    assert.ok(text.split('\n').length <= budget.lines, `${file} line budget`)
    assert.ok(bytes <= budget.bytes, `${file} byte budget`)
    assert.ok(Math.ceil(bytes / 2) <= 10_240, `${file} conservative token budget`)
  }
  const notice = readFileSync(join(ANTIGRAVITY_RESOURCE_DIR, 'licenses/nature-skills-MIT-notices.txt'))
  assert.equal(createHash('sha256').update(notice).digest('hex'), '53353dbaf718970fc50d0f37422997463b89175ce69e9d61cb8fc84bcd66fa66')
  assert.match(notice.toString('utf8'), /MIT License/)
})



test('vendored audit wrapper blocks write/network flags and exposes all six skills', () => {
  assert.throws(() => validateAuditArgs(['--write-macros']), /blocked/)
  assert.throws(() => validateAuditArgs(['--record-holdout']), /blocked/)
  assert.throws(() => validateAuditArgs(['--verify-doi']), /offline-fixture/)
  assert.throws(() => validateAuditArgs(['--write-macr']), /blocked/)
  assert.throws(() => validateAuditArgs(['--record-hold']), /blocked/)
  assert.throws(() => validateAuditArgs(['--verify']), /offline-fixture/)
  assert.doesNotThrow(() => validateAuditArgs(['--verify-doi', '--offline-fixture']))
  assert.throws(() => validateAuditArgs([123]), /must be a string/)
  const index = libraryIndex()
  assert.equal(index.skills.length, 6)
  assert.equal(index.auditScripts.length, 5)
  for (const script of Object.values(AUDIT_SCRIPTS)) assert.equal(existsSync(`${VENDOR_ROOT}/${script}`), true, script)
  assert.equal(existsSync(index.dashboardAssets), true)
  assert.equal(existsSync(index.rules), true)
})
