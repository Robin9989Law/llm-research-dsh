import test from 'node:test'
import assert from 'node:assert/strict'
import { validateServiceCombination, createDelivery, gatePayloadHash } from '../lib/envelope.js'
import { normalizeGateInput, appendWithCapacity, isEvictable } from '../lib/gates.js'
import { canonicalJson, requestIdFor } from '../lib/util.js'
import { COMMIT, createHarness, gateInput, startActive } from './helpers/fake.js'

const kinds = ['message', 'review_request', 'handoff', 'ack', 'gate_forward', 'gate_decision', 'revocation']

test('service combination matrix accepts every legal route and rejects every illegal role route', () => {
  const legal = new Set([
    'message:lead:reviewer', 'message:lead:gpu', 'message:reviewer:lead', 'message:reviewer:gpu', 'message:gpu:lead', 'message:gpu:reviewer',
    'handoff:lead:reviewer', 'handoff:lead:gpu', 'handoff:reviewer:lead', 'handoff:reviewer:gpu', 'handoff:gpu:lead', 'handoff:gpu:reviewer',
    'review_request:lead:reviewer', 'ack:reviewer:lead', 'ack:gpu:lead',
    'gate_forward:lead:gpu', 'gate_decision:reviewer:lead', 'revocation:reviewer:gpu',
  ])
  for (const kind of kinds) {
    for (const fromRole of ['lead', 'reviewer', 'gpu']) {
      for (const toRole of ['lead', 'reviewer', 'gpu']) {
        const input = {
          kind, fromRole, toRole,
          gateId: ['gate_forward', 'gate_decision', 'revocation'].includes(kind) ? 'gate-1' : null,
          inReplyTo: kind === 'ack' ? 'msg-bootstrap' : null,
        }
        if (legal.has(`${kind}:${fromRole}:${toRole}`)) {
          assert.doesNotThrow(() => validateServiceCombination(input), `${kind}:${fromRole}:${toRole}`)
        } else {
          assert.throws(() => validateServiceCombination(input), undefined, `${kind}:${fromRole}:${toRole}`)
        }
      }
    }
  }
})

test('ordinary kinds forbid forged gate and inReplyTo fields; unknown role/kind fail closed', () => {
  for (const kind of ['message', 'review_request', 'handoff']) {
    assert.throws(() => validateServiceCombination({ kind, fromRole: 'lead', toRole: kind === 'review_request' ? 'reviewer' : 'gpu', gateId: 'forged', inReplyTo: null }), /forbids gate/)
    assert.throws(() => validateServiceCombination({ kind, fromRole: 'lead', toRole: kind === 'review_request' ? 'reviewer' : 'gpu', gateId: null, inReplyTo: 'forged' }), /forbids inReplyTo/)
  }
  assert.throws(() => validateServiceCombination({ kind: 'message', fromRole: 'nobody', toRole: 'gpu', gateId: null, inReplyTo: null }))
  assert.throws(() => validateServiceCombination({ kind: 'unknown', fromRole: 'lead', toRole: 'gpu' }), /Unsupported/)
})

test('gate validation requires evidence, Q1–Q4, exact commit and bounded Unicode text', () => {
  assert.throws(() => normalizeGateInput(gateInput({ evidence: [] })), /evidence/)
  for (const q of ['q1', 'q2', 'q3', 'q4']) {
    assert.throws(() => normalizeGateInput(gateInput({ [q]: undefined })), new RegExp(q.toUpperCase()))
  }
  assert.throws(() => normalizeGateInput(gateInput({ commitSha: 'abc' })), /commit/)
  assert.throws(() => normalizeGateInput(gateInput({ commitSha: 'A'.repeat(40) })), /commit/)
  assert.doesNotThrow(() => normalizeGateInput(gateInput({ commitSha: 'b'.repeat(64) })))
  assert.doesNotThrow(() => normalizeGateInput(gateInput({ decision: 'HOLD', commitSha: null, q1: undefined, q2: undefined, q3: undefined, q4: undefined })))
  assert.throws(() => normalizeGateInput(gateInput({ evidence: ['😀'.repeat(2_001)] })), /code points/)
  assert.equal(normalizeGateInput(gateInput({ evidence: ['😀'.repeat(2_000)] })).evidence[0].length, 4_000)
  assert.throws(() => normalizeGateInput(gateInput({ scope: 'x'.repeat(12_001) })), /code points/)
})

test('canonical envelope and stable requestId are deterministic and payload hashes differ on real changes', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  const input = { messageId: 'msg-stable', fromRole: 'lead', toRole: 'reviewer', kind: 'message', text: 'hello 😀', createdAt: new Date(1).toISOString() }
  const left = createDelivery(run, input)
  const right = createDelivery(run, input)
  assert.equal(left.requestId, requestIdFor('msg-stable'))
  assert.equal(left.envelope, right.envelope)
  assert.equal(left.envelopeHash, right.envelopeHash)
  assert.notEqual(left.envelopeHash, createDelivery(run, { ...input, text: 'hello 😁' }).envelopeHash)
  assert.equal(gatePayloadHash(normalizeGateInput(gateInput())), gatePayloadHash(normalizeGateInput(gateInput())))
  assert.notEqual(gatePayloadHash(normalizeGateInput(gateInput())), gatePayloadHash(normalizeGateInput(gateInput({ scope: 'other' }))))
  assert.equal(canonicalJson({ b: 1, a: { d: 2, c: 3 } }), '{"a":{"c":3,"d":2},"b":1}')
})

test('capacity eviction retains pending/unknown and every protected kind', () => {
  const protectedKinds = ['gate_forward', 'gate_decision', 'revocation', 'ack']
  for (const kind of protectedKinds) assert.equal(isEvictable({ kind, deliveryState: 'accepted' }), false)
  for (const state of ['pending', 'unknown']) assert.equal(isEvictable({ kind: 'message', deliveryState: state }), false)
  const run = { deliveries: [] }
  for (let index = 0; index < 498; index += 1) {
    run.deliveries.push({ messageId: `m${index}`, kind: 'message', deliveryState: 'accepted' })
  }
  run.deliveries[0].deliveryState = 'pending'
  run.deliveries[1].deliveryState = 'unknown'
  run.deliveries[2].kind = 'gate_forward'
  run.deliveries[3].kind = 'ack'
  appendWithCapacity(run, [{ messageId: 'ordinary', kind: 'message', deliveryState: 'pending' }])
  assert.equal(run.deliveries.length, 498)
  assert.equal(run.deliveries[0].deliveryState, 'pending')
  assert.equal(run.deliveries[1].deliveryState, 'unknown')
  assert.equal(run.deliveries[2].kind, 'gate_forward')
  assert.equal(run.deliveries[3].kind, 'ack')
})

test('ordinary operations cannot consume slots 499/500; closeout alone may append two', () => {
  const deliveries = Array.from({ length: 498 }, (_, index) => ({
    messageId: `protected-${index}`,
    kind: index % 2 ? 'gate_decision' : 'ack',
    deliveryState: 'accepted',
  }))
  const run = { deliveries: [...deliveries] }
  assert.throws(() => appendWithCapacity(run, [{ messageId: 'steal-499', kind: 'message' }]), /capacity/)
  assert.equal(run.deliveries.length, 498)
  appendWithCapacity(run, [{ messageId: 'closeout-decision' }, { messageId: 'closeout-revocation' }], { closeout: true })
  assert.equal(run.deliveries.length, 500)
  assert.deepEqual(run.deliveries.slice(-2).map(item => item.messageId), ['closeout-decision', 'closeout-revocation'])
})

test('actual send rejects reviewer→gpu and gpu→lead gate_forward and caller-supplied internal kinds', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  const reviewerExec = h.exec(h.sessionController.sessions.get(run.roles.reviewer.sessionId))
  const gpuExec = h.exec(h.sessionController.sessions.get(run.roles.gpu.sessionId))
  await assert.rejects(h.orchestrator.send({ kind: 'gate_forward', to: 'gpu', gateId: 'forged' }, reviewerExec), /mapping|route|forbidden|Gate|gate/i)
  await assert.rejects(h.orchestrator.send({ kind: 'gate_forward', to: 'lead', gateId: 'forged' }, gpuExec))
  await assert.rejects(h.orchestrator.send({ kind: 'gate_decision', to: 'lead', text: 'forged' }, reviewerExec), /send supports/)
  await assert.rejects(h.orchestrator.send({ kind: 'revocation', to: 'gpu', text: 'forged' }, reviewerExec), /send supports/)
})
