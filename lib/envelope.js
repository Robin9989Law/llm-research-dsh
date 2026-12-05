import { assertRole, canonicalJson, requestIdFor, sha256 } from './util.js'
import { fail } from './errors.js'

export const ENVELOPE_VERSION = 1

export function gatePayload(gate) {
  return {
    decision: gate.decision,
    commitSha: gate.commitSha ?? null,
    scope: gate.scope,
    summary: gate.summary,
    evidence: [...gate.evidence],
    ...(gate.decision === 'HOLD' ? {} : {
      q1: gate.q1,
      q2: gate.q2,
      q3: gate.q3,
      q4: gate.q4,
    }),
    ...(gate.review === undefined ? {} : { review: gate.review }),
  }
}

export function gatePayloadHash(gate) {
  return sha256(canonicalJson(gatePayload(gate)))
}

export function buildDeliveryEnvelope(run, delivery, gate = null) {
  return {
    protocol: 'llm-research-orchestration',
    version: ENVELOPE_VERSION,
    runId: run.runId,
    messageId: delivery.messageId,
    requestId: delivery.requestId,
    kind: delivery.kind,
    from: { role: delivery.fromRole, sessionId: delivery.fromSessionId },
    to: { role: delivery.toRole, sessionId: delivery.toSessionId },
    gateId: delivery.gateId,
    revision: delivery.revision,
    inReplyTo: delivery.inReplyTo,
    text: delivery.text,
    ...(gate === null ? {} : { gate: gatePayload(gate) }),
  }
}

export function encodeDelivery(run, delivery, gate = null) {
  const envelope = canonicalJson(buildDeliveryEnvelope(run, delivery, gate))
  return { envelope, envelopeHash: sha256(envelope) }
}

export function createDelivery(run, {
  messageId,
  fromRole,
  toRole,
  kind,
  text,
  gate = null,
  gateId = null,
  revision = null,
  inReplyTo = null,
  mode = 'queue',
  createdAt,
}) {
  const fromSessionId = sessionForRole(run, fromRole)
  const toSessionId = sessionForRole(run, toRole)
  const draft = {
    messageId,
    requestId: requestIdFor(messageId),
    runId: run.runId,
    fromSessionId,
    fromRole,
    toSessionId,
    toRole,
    kind,
    text,
    gateId,
    revision,
    inReplyTo,
    mode,
    deliveryState: 'pending',
    authorizationState: 'current',
    supersededAt: null,
    createdAt,
    acceptedAt: null,
    evidenceSeq: null,
    lastAttemptAt: null,
    lastError: null,
  }
  const encoded = encodeDelivery(run, draft, gate)
  return { ...draft, ...encoded }
}

export function sessionForRole(run, role) {
  if (role === 'lead') return run.leadSessionId
  if (role === 'reviewer' || role === 'gpu') return run.roles[role].sessionId
  fail('unknown-role', `Unknown orchestration role: ${String(role)}`)
}

export function validateServiceCombination({ kind, fromRole, toRole, gateId, inReplyTo }) {
  assertRole(fromRole)
  assertRole(toRole)
  if (fromRole === toRole) fail('invalid-route', 'A delivery must target another role')
  switch (kind) {
    case 'message':
    case 'handoff':
      requireNoGate(gateId)
      requireNoReply(inReplyTo)
      return
    case 'review_request':
      if (fromRole !== 'lead' || toRole !== 'reviewer') {
        fail('invalid-route', 'review_request is lead → reviewer only')
      }
      requireNoGate(gateId)
      requireNoReply(inReplyTo)
      return
    case 'ack':
      if (fromRole === 'lead' || toRole !== 'lead' || typeof inReplyTo !== 'string') {
        fail('invalid-route', 'ack is reviewer/gpu → lead and requires inReplyTo')
      }
      requireNoGate(gateId)
      return
    case 'gate_forward':
      if (fromRole !== 'lead' || toRole !== 'gpu' || typeof gateId !== 'string') {
        fail('invalid-route', 'gate_forward is lead → gpu and requires gateId')
      }
      requireNoReply(inReplyTo)
      return
    case 'gate_decision':
      if (fromRole !== 'reviewer' || toRole !== 'lead' || typeof gateId !== 'string') {
        fail('invalid-route', 'gate_decision is reviewer → lead and requires gateId')
      }
      requireNoReply(inReplyTo)
      return
    case 'revocation':
      if (fromRole !== 'reviewer' || toRole !== 'gpu' || typeof gateId !== 'string') {
        fail('invalid-route', 'revocation is reviewer → gpu and requires gateId')
      }
      requireNoReply(inReplyTo)
      return
    default:
      fail('invalid-kind', `Unsupported delivery kind: ${String(kind)}`)
  }
}

function requireNoGate(gateId) {
  if (gateId !== null && gateId !== undefined) fail('invalid-gate', 'This delivery kind forbids gate payload')
}

function requireNoReply(inReplyTo) {
  if (inReplyTo !== null && inReplyTo !== undefined) fail('invalid-reply', 'This delivery kind forbids inReplyTo')
}

export function textFromContent(content) {
  if (!Array.isArray(content) || content.length !== 1 || content[0]?.type !== 'text'
    || typeof content[0].text !== 'string') return null
  return content[0].text
}
