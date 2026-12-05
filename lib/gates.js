import { boundedText, canonicalJson, codePointLength, MAX_EVIDENCE_ITEMS, MAX_GATES, MAX_ORDINARY_DELIVERIES, MAX_DELIVERIES } from './util.js'
import { fail } from './errors.js'
import { normalizeReview } from './review.js'

export const EXECUTABLE_DECISIONS = Object.freeze(['GO_SMOKE', 'GO_FULL'])
export const DECISIONS = Object.freeze([
  'GO_SMOKE', 'GO_FULL', 'GO_PLAN', 'CONDITIONAL', 'GO_CLOSEOUT', 'STOP & FIX', 'HOLD',
])

export function normalizeGateInput(input) {
  if (typeof input !== 'object' || input === null || Array.isArray(input)) {
    fail('invalid-gate', 'Gate payload must be an object')
  }
  if (!DECISIONS.includes(input.decision)) fail('invalid-gate', 'Unsupported gate decision')
  const normalized = {
    decision: input.decision,
    commitSha: input.commitSha ?? null,
    scope: boundedText(input.scope, 'scope'),
    summary: boundedText(input.summary, 'summary'),
    evidence: Array.isArray(input.evidence) ? [...input.evidence] : fail('invalid-gate', 'evidence must be an array'),
  }
  if (normalized.evidence.length < 1 || normalized.evidence.length > MAX_EVIDENCE_ITEMS) {
    fail('invalid-gate', `evidence must contain 1–${MAX_EVIDENCE_ITEMS} items`)
  }
  normalized.evidence = normalized.evidence.map((item, index) => boundedText(item, `evidence[${index}]`, { max: 2_000 }))
  if (normalized.decision !== 'HOLD') {
    for (const key of ['q1', 'q2', 'q3', 'q4']) {
      normalized[key] = boundedText(input[key], key.toUpperCase(), { max: 2_000 })
    }
  }
  const review = normalizeReview(input.review, normalized.decision)
  if (review !== undefined) normalized.review = review
  if (isExecutableDecision(normalized.decision)) {
    if (typeof normalized.commitSha !== 'string' || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(normalized.commitSha)) {
      fail('invalid-commit', 'GO_SMOKE/GO_FULL requires a lowercase 40- or 64-character hex commit SHA')
    }
  } else if (normalized.commitSha !== null
    && (typeof normalized.commitSha !== 'string' || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(normalized.commitSha))) {
    fail('invalid-commit', 'commitSha must be null or a lowercase 40- or 64-character hex SHA')
  }
  return normalized
}

export function isExecutableDecision(decision) {
  return EXECUTABLE_DECISIONS.includes(decision)
}

export function latestGate(run) {
  return run.gates.at(-1) ?? null
}

export function gateById(run, gateId) {
  return run.gates.find(gate => gate.gateId === gateId) ?? null
}

export function isCurrentExecutableGate(run, gate) {
  return gate !== null
    && gate.revision === run.revision
    && latestGate(run)?.gateId === gate.gateId
    && isExecutableDecision(gate.decision)
}

export function assertForwardable(run, gateId) {
  if (run.status !== 'active') fail('run-not-active', `gate_forward requires an active run (current: ${run.status})`)
  const gate = gateById(run, gateId)
  if (!isCurrentExecutableGate(run, gate)) {
    fail('gate-not-current', 'Only the latest GO_SMOKE/GO_FULL gate can be forwarded', {
      gateId,
      revision: run.revision,
    })
  }
  return gate
}

export function assertGateCapacity(run, decision) {
  if (run.gates.length >= MAX_GATES) fail('gate-capacity', 'This run already has 200 gates; close it and start a new run')
  if (run.gates.length >= MAX_GATES - 1 && decision !== 'GO_CLOSEOUT') {
    fail('gate-capacity', 'With 199 gates, only GO_CLOSEOUT is allowed')
  }
}

export function supersedeOldForwards(run, timestamp) {
  for (const delivery of run.deliveries) {
    if (delivery.kind !== 'gate_forward' || delivery.authorizationState === 'superseded') continue
    delivery.authorizationState = 'superseded'
    delivery.supersededAt = timestamp
    if (delivery.deliveryState === 'pending') delivery.deliveryState = 'superseded'
  }
}

/** Pure capacity/eviction step executed inside the run record update transform. */
export function appendWithCapacity(run, additions, { closeout = false } = {}) {
  const limit = closeout ? MAX_DELIVERIES : MAX_ORDINARY_DELIVERIES
  if (closeout && additions.length > 2) fail('closeout-capacity', 'GO_CLOSEOUT may append at most two notifications')
  let requiredEvictions = run.deliveries.length + additions.length - limit
  if (requiredEvictions > 0) {
    const retained = []
    for (const delivery of run.deliveries) {
      if (requiredEvictions > 0 && isEvictable(delivery)) {
        requiredEvictions -= 1
        continue
      }
      retained.push(delivery)
    }
    run.deliveries = retained
  }
  if (requiredEvictions > 0 || run.deliveries.length + additions.length > limit) {
    fail('delivery-capacity', `Delivery capacity ${limit} is protected; recover pending items or close the run`, {
      deliveries: run.deliveries.length,
      additions: additions.length,
      limit,
    })
  }
  run.deliveries.push(...additions)
}

export function isEvictable(delivery) {
  return delivery.deliveryState === 'accepted'
    && !['gate_forward', 'gate_decision', 'revocation', 'ack'].includes(delivery.kind)
}

export function assertGateMatches(gate, inputHash) {
  if (gate.payloadHash !== inputHash) {
    fail('gate-id-conflict', 'The same gateId cannot be reused with a different payload', {
      gateId: gate.gateId,
    })
  }
}

export function canonicalGateInput(input) {
  return canonicalJson(normalizeGateInput(input))
}

export function assertTextCodePoints(value, maximum, name) {
  if (codePointLength(value) > maximum) fail('text-too-long', `${name} exceeds ${maximum} code points`)
}
