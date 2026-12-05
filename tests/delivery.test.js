import test from 'node:test'
import assert from 'node:assert/strict'
import {
  COMMIT,
  FakeSession,
  addAckToolResult,
  createHarness,
  forwardGate,
  gateInput,
  signGate,
  startActive,
} from './helpers/fake.js'

async function authorized(harness) {
  await startActive(harness)
  const gate = await signGate(harness)
  const forward = await forwardGate(harness, gate.gateId)
  assert.equal(forward.deliveryState, 'accepted')
  const run = await harness.run()
  const gpu = harness.sessionController.sessions.get(run.roles.gpu.sessionId)
  return { gate, forward, run, gpu, gpuExec: harness.exec(gpu) }
}

function verify(harness, gpuExec, forward, gate, overrides = {}) {
  return harness.orchestrator.verify({
    messageId: forward.messageId,
    gateId: gate.gateId,
    commitSha: COMMIT,
    scope: 'npm test -- smoke',
    ...overrides,
  }, gpuExec)
}

test('only reviewer signs; same gateId is idempotent and different payload fails closed', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  const gpuExec = h.exec(h.sessionController.sessions.get(run.roles.gpu.sessionId))
  await assert.rejects(h.orchestrator.gate(gateInput(), h.exec()), /Only reviewer/)
  await assert.rejects(h.orchestrator.gate(gateInput(), gpuExec), /Only reviewer/)
  const input = gateInput({ gateId: 'gate-stable' })
  const reviewerExec = h.exec(h.sessionController.sessions.get(run.roles.reviewer.sessionId))
  const first = await h.orchestrator.gate(input, reviewerExec)
  const retry = await h.orchestrator.gate(input, reviewerExec)
  assert.equal(first.gateId, 'gate-stable')
  assert.equal(retry.revision, first.revision)
  assert.equal((await h.run()).revision, 1)
  await assert.rejects(h.orchestrator.gate({ ...input, scope: 'changed' }, reviewerExec), /different payload/)
  assert.equal((await h.run()).revision, 1)
})

test('GO_PLAN/CONDITIONAL/STOP & FIX/HOLD/GO_CLOSEOUT cannot be forwarded', async () => {
  for (const decision of ['GO_PLAN', 'CONDITIONAL', 'STOP & FIX', 'HOLD', 'GO_CLOSEOUT']) {
    const h = await createHarness()
    await startActive(h)
    const gate = await signGate(h, { decision, commitSha: null, ...(decision === 'HOLD' ? { q1: undefined, q2: undefined, q3: undefined, q4: undefined } : {}) })
    await assert.rejects(forwardGate(h, gate.gateId), /gate|active/i)
    const run = await h.run()
    assert.equal(run.deliveries.some(item => item.kind === 'gate_forward'), false)
    assert.equal(run.currentAuthorization, undefined)
  }
})

test('durable verify binds latest gate, accepted forward, requestId+hash, commit, scope, and run state', async () => {
  const h = await createHarness()
  const { gate, forward, gpuExec } = await authorized(h)
  const valid = await verify(h, gpuExec, forward, gate)
  assert.equal(valid.result, 'valid')
  assert.equal(valid.requestId, forward.requestId)
  assert.match(valid.envelopeHash, /^[a-f0-9]{64}$/)
  assert.equal((await verify(h, gpuExec, forward, gate, { commitSha: 'b'.repeat(40) })).result, 'invalid')
  assert.equal((await verify(h, gpuExec, forward, gate, { scope: 'other' })).result, 'invalid')
})

test('ordinary message embedding a gate and hand-created envelope cannot authorize execution', async () => {
  const h = await createHarness()
  const { gate, forward, run, gpu, gpuExec } = await authorized(h)
  const ordinary = await h.orchestrator.send({
    kind: 'message', to: 'gpu', text: JSON.stringify(gateInput({ gateId: gate.gateId })),
  }, h.exec())
  assert.equal((await verify(h, gpuExec, ordinary, gate)).result, 'invalid')

  gpu.append('user/message', {
    id: 'manual-forgery',
    role: 'user',
    source: { kind: 'user', rpcId: forward.requestId },
    content: [{ type: 'text', text: `${forward.envelope ?? ''}{"forged":true}` }],
  })
  const runRecord = await h.run()
  const stored = runRecord.deliveries.find(item => item.messageId === forward.messageId)
  const forged = gpu.events.at(-1)
  forged.data.content[0].text = stored.envelope.slice(0, -1) + ' '
  const result = await verify(h, gpuExec, forward, gate)
  assert.equal(result.result, 'invalid')
  assert.match(result.reason, /different envelope hash/)
  assert.equal((await h.run()).status, 'degraded')
})

test('every later revision revokes old verify/forward; old message replay stays invalid', async () => {
  const h = await createHarness()
  const { gate, forward, gpuExec } = await authorized(h)
  assert.equal((await verify(h, gpuExec, forward, gate)).result, 'valid')
  const next = await signGate(h, { decision: 'GO_PLAN', commitSha: null })
  assert.equal(next.revision, 2)
  assert.equal((await verify(h, gpuExec, forward, gate)).result, 'invalid')
  const before = h.sessionController.promptCalls.length
  const retry = await h.orchestrator.send({ messageId: forward.messageId }, h.exec())
  assert.equal(retry.deliveryState, 'accepted', 'accepted inbox fact is retained')
  assert.equal(retry.authorizationState, 'superseded')
  assert.equal(h.sessionController.promptCalls.length, before)
  assert.equal((await h.run()).deliveries.find(item => item.messageId === forward.messageId).supersededAt !== null, true)
})

test('pending GO followed by STOP/HOLD/GO_PLAN/new GO/closeout never reprompts on recover', async () => {
  for (const decision of ['STOP & FIX', 'HOLD', 'GO_PLAN', 'GO_FULL', 'GO_CLOSEOUT']) {
    const h = await createHarness()
    const { gate, forward, gpu } = await authorized(h)
    const run = await h.run()
    const stored = run.deliveries.find(item => item.messageId === forward.messageId)
    stored.deliveryState = 'pending'
    stored.acceptedAt = null
    gpu.events = gpu.events.filter(event => !event.data?.inserted?.some(message => message.source?.rpcId === stored.requestId))
    await h.store.put(run.runId, run)
    const next = await signGate(h, {
      decision,
      commitSha: decision === 'GO_FULL' ? 'c'.repeat(64) : null,
      ...(decision === 'HOLD' ? { q1: undefined, q2: undefined, q3: undefined, q4: undefined } : {}),
    })
    assert.equal(next.revision, 2)
    const before = h.sessionController.promptCalls.length
    await h.orchestrator.recover({}, h.exec())
    const final = await h.run()
    const old = final.deliveries.find(item => item.messageId === forward.messageId)
    assert.equal(old.deliveryState, 'superseded', decision)
    assert.equal(h.sessionController.promptCalls.filter(call => call.requestId === old.requestId).length, 1, decision)
    assert.equal(final.status, decision === 'GO_CLOSEOUT' ? 'closed' : 'active')
    assert.equal(final.deliveries.some(item => item.kind === 'revocation'), true, decision)
    assert.ok(h.sessionController.promptCalls.length >= before, decision)
  }
})

test('unknown GO followed by a new revision permits history reconciliation only, never another prompt', async () => {
  for (const retainHistory of [true, false]) {
    const h = await createHarness()
    const { forward, gpu } = await authorized(h)
    const run = await h.run()
    const stored = run.deliveries.find(item => item.messageId === forward.messageId)
    stored.deliveryState = 'unknown'
    stored.acceptedAt = null
    if (!retainHistory) gpu.events = gpu.events.filter(event => !event.data?.inserted?.some(message => message.source?.rpcId === stored.requestId))
    await h.store.put(run.runId, run)
    await signGate(h, { decision: 'HOLD', commitSha: null, q1: undefined, q2: undefined, q3: undefined, q4: undefined })
    const before = h.sessionController.promptCalls.filter(call => call.requestId === stored.requestId).length
    const result = await h.orchestrator.send({ messageId: stored.messageId }, h.exec())
    const after = h.sessionController.promptCalls.filter(call => call.requestId === stored.requestId).length
    assert.equal(after, before)
    assert.equal(result.authorizationState, 'superseded')
    assert.equal(result.deliveryState, retainHistory ? 'accepted' : 'unknown')
  }
})

test('gate and forward concurrency linearizes: an admitted old forward is subsequently superseded', async () => {
  const h = await createHarness()
  await startActive(h)
  const gate = await signGate(h)
  let enteredResolve
  const entered = new Promise(resolve => { enteredResolve = resolve })
  let release
  const barrier = new Promise(resolve => { release = resolve })
  h.sessionController.promptHook = async ({ phase, request }) => {
    if (phase === 'before' && request.content[0].text.includes('"kind":"gate_forward"')) {
      enteredResolve()
      await barrier
    }
  }
  const forwarding = forwardGate(h, gate.gateId)
  await entered
  const stopping = signGate(h, { decision: 'HOLD', commitSha: null, q1: undefined, q2: undefined, q3: undefined, q4: undefined })
  await Promise.resolve()
  release()
  const forward = await forwarding
  await stopping
  assert.equal(forward.deliveryState, 'accepted')
  const old = (await h.run()).deliveries.find(item => item.messageId === forward.messageId)
  assert.equal(old.authorizationState, 'superseded')
  assert.equal(old.deliveryState, 'accepted', 'admission fact is retained rather than rewritten')
  const run = await h.run()
  const gpuExec = h.exec(h.sessionController.sessions.get(run.roles.gpu.sessionId))
  assert.equal((await verify(h, gpuExec, forward, gate)).result, 'invalid')
})

test('bounded incomplete target history returns unknown rather than valid or definite absence', async () => {
  const h = await createHarness()
  const { gate, forward, gpu, gpuExec } = await authorized(h)
  const run = await h.run()
  const stored = run.deliveries.find(item => item.messageId === forward.messageId)
  gpu.events = gpu.events.filter(event => !event.data?.inserted?.some(message => message.source?.rpcId === stored.requestId))
  h.orchestrator.history.budget = { maxPages: 1, maxEvents: 1, pageSize: 1 }
  const result = await verify(h, gpuExec, forward, gate)
  assert.equal(result.result, 'unknown')
  assert.match(result.reason, /Bounded/)
})

test('prompt-before/admitted-before-metadata/response crashes retry with stable requestId and immutable payload', async () => {
  for (const failure of ['before', 'metadata', 'response']) {
    const h = await createHarness()
    await startActive(h)
    if (failure === 'before') {
      let once = true
      h.sessionController.promptHook = ({ phase }) => {
        if (phase === 'before' && once) {
          once = false
          throw new Error('pre-admission crash')
        }
      }
    } else {
      let once = true
      h.sessionController.promptHook = ({ phase }) => {
        if (phase === 'after' && once) {
          once = false
          if (failure === 'metadata') {
            h.storageDomain.failure = {
              operation: 'update',
              throw() {
                h.storageDomain.failure = null
                throw new Error('metadata write failed')
              },
            }
            return
          }
          throw new Error('response lost')
        }
      }
    }
    const sent = await h.orchestrator.send({ kind: 'message', to: 'reviewer', text: 'recover me' }, h.exec())
    assert.equal(sent.deliveryState, 'unknown', failure)
    const original = (await h.run()).deliveries.find(item => item.messageId === sent.messageId)
    const prompts = h.sessionController.promptCalls.filter(call => call.requestId === sent.requestId).length
    await assert.rejects(h.orchestrator.send({ messageId: sent.messageId, text: 'changed' }, h.exec()), /cannot modify/)
    const recovered = await h.orchestrator.send({ messageId: sent.messageId }, h.exec())
    assert.equal(recovered.deliveryState, 'accepted', failure)
    assert.equal(recovered.requestId, original.requestId)
    assert.equal(recovered.envelopeHash, undefined, 'summary remains bounded and does not expose full envelope')
    const final = (await h.run()).deliveries.find(item => item.messageId === sent.messageId)
    assert.equal(final.envelopeHash, original.envelopeHash)
    assert.ok(h.sessionController.promptCalls.filter(call => call.requestId === sent.requestId).length >= prompts)
  }
})

test('gate persistence survives lead/GPU notification failures and recover does not re-sign', async () => {
  const h = await createHarness()
  await startActive(h)
  const failedKinds = new Set()
  h.sessionController.promptHook = ({ phase, request }) => {
    if (phase !== 'after') return
    const text = request.content[0].text
    for (const kind of ['gate_decision', 'revocation']) {
      if (text.includes(`\"kind\":\"${kind}\"`) && !failedKinds.has(kind)) {
        failedKinds.add(kind)
        throw new Error(`${kind} response lost`)
      }
    }
  }
  const first = await signGate(h)
  assert.equal(first.gatePersisted, true)
  assert.equal(first.deliveries[0].deliveryState, 'unknown')
  const second = await signGate(h, { decision: 'STOP & FIX', commitSha: null })
  assert.equal(second.gatePersisted, true)
  assert.equal(second.deliveries.some(item => item.kind === 'revocation' && item.deliveryState === 'unknown'), true)
  const revision = (await h.run()).revision
  const count = (await h.run()).deliveries.length
  await h.orchestrator.recover({}, h.exec())
  const final = await h.run()
  assert.equal(final.revision, revision)
  assert.equal(final.deliveries.length, count)
  assert.equal(final.deliveries.filter(item => ['gate_decision', 'revocation'].includes(item.kind)).every(item => item.deliveryState === 'accepted'), true)
})

test('starting bootstrap ack is accepted but not ready until two-sided tool/result and requestId evidence', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.promptHook = ({ phase, request }) => {
    if (phase === 'before' && once && request.content[0].text.includes('独立 reviewer')) {
      once = false
      throw new Error('bootstrap not admitted')
    }
  }
  const started = await h.orchestrator.start({}, h.exec())
  assert.equal(started.status, 'starting')
  let run = await h.run()
  const reviewer = h.sessionController.sessions.get(run.roles.reviewer.sessionId)
  const ack = await h.orchestrator.send({
    kind: 'ack', to: 'lead', inReplyTo: run.roles.reviewer.bootstrapMessageId, text: '收到，开始独立评审。',
  }, h.exec(reviewer))
  assert.equal(ack.deliveryState, 'accepted')
  run = await h.run()
  assert.notEqual(run.roles.reviewer.ackAcceptedAt, null)
  assert.equal(run.roles.reviewer.readyAt, null)
  const idleRecover = await h.orchestrator.recover({}, h.exec(reviewer))
  assert.equal(idleRecover.roles.reviewer.readyAt, null)
  addAckToolResult(reviewer, ack)
  const recovered = await h.orchestrator.recover({}, h.exec(reviewer))
  assert.equal(recovered.roles.reviewer.readyAt !== null, true)
  assert.notEqual(recovered.roles.reviewer.readyAt, recovered.roles.reviewer.ackAcceptedAt)
  await assert.rejects(h.orchestrator.send({ kind: 'ack', to: 'lead', inReplyTo: ack.inReplyTo, text: 'forge' }, {}), /agent-bound/)
})

test('agent-less/subagent/unknown/conflicting mappings fail closed for every privileged operation', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  const reviewer = h.sessionController.sessions.get(run.roles.reviewer.sessionId)
  await assert.rejects(h.orchestrator.status({}, {}), /agent-bound/)
  const subagent = new FakeSession('session-subagent', { origin: 'subagent', parentSession: 'session-lead' })
  h.sessionController.add(subagent)
  await assert.rejects(h.orchestrator.status({}, h.exec(subagent)), /Subagent/)
  const unknown = new FakeSession('session-unknown')
  h.sessionController.add(unknown)
  await assert.rejects(h.orchestrator.status({}, h.exec(unknown)), /no durable/)
  const conflict = structuredClone(run)
  conflict.runId = 'run-conflict'
  conflict.createdAt = run.createdAt
  await h.store.put(conflict.runId, conflict)
  await assert.rejects(h.orchestrator.status({}, h.exec()), /conflicting active/)
  await assert.rejects(h.orchestrator.gate(gateInput(), h.exec(reviewer)), /conflicting active/)
})

test('498 protected deliveries plus pending/unknown old forward close out atomically with exactly two reserved notifications', async () => {
  const h = await createHarness()
  const { forward } = await authorized(h)
  const run = await h.run()
  const old = run.deliveries.find(item => item.messageId === forward.messageId)
  old.deliveryState = 'unknown'
  old.acceptedAt = null
  const originals = run.deliveries
  while (run.deliveries.length < 498) {
    const index = run.deliveries.length
    run.deliveries.push({
      ...structuredClone(originals[0]),
      messageId: `protected-${index}`,
      requestId: `request-${index}`,
      kind: index % 2 ? 'ack' : 'gate_decision',
      deliveryState: 'accepted',
      authorizationState: 'current',
      gateId: 'gate-1',
    })
  }
  await h.store.put(run.runId, run)
  const failedNotifications = new Set()
  h.sessionController.promptHook = ({ phase, request }) => {
    if (phase !== 'after') return
    for (const kind of ['gate_decision', 'revocation']) {
      if (request.content[0].text.includes(`\"kind\":\"${kind}\"`) && !failedNotifications.has(kind)) {
        failedNotifications.add(kind)
        throw new Error(`closeout ${kind} response lost`)
      }
    }
  }
  const closeout = await signGate(h, { decision: 'GO_CLOSEOUT', commitSha: null })
  assert.equal(closeout.gatePersisted, true)
  assert.equal(closeout.deliveries.length, 2)
  assert.equal(closeout.deliveries.every(item => item.deliveryState === 'unknown'), true)
  const closed = await h.run()
  assert.equal(closed.status, 'closed')
  assert.equal(closed.deliveries.length, 500)
  assert.equal(closed.deliveries.find(item => item.messageId === old.messageId).authorizationState, 'superseded')
  assert.equal(closed.deliveries.slice(-2).every(item => ['gate_decision', 'revocation'].includes(item.kind)), true)
  await assert.rejects(h.orchestrator.send({ kind: 'message', to: 'reviewer', text: 'must not use reserve' }, h.exec()), /active/)
  const count = closed.deliveries.length
  await h.orchestrator.recover({}, h.exec())
  const recovered = await h.run()
  assert.equal(recovered.deliveries.length, count)
  assert.equal(recovered.deliveries.slice(-2).every(item => item.deliveryState === 'accepted'), true)
})

test('send transform rechecks run state after a closeout commit and cannot append from stale active pre-read', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  let enteredResolve
  const entered = new Promise(resolve => { enteredResolve = resolve })
  let release
  const barrier = new Promise(resolve => { release = resolve })
  let once = true
  h.storageDomain.beforeTransform = async () => {
    if (once) {
      once = false
      enteredResolve()
      await barrier
    }
  }
  const sending = h.orchestrator.send({ kind: 'message', to: 'reviewer', text: 'late send' }, h.exec())
  await entered
  const closed = structuredClone(h.storageDomain.records.get(run.runId))
  closed.status = 'closed'
  closed.closedAt = new Date(200_000).toISOString()
  h.storageDomain.records.set(run.runId, closed)
  release()
  await assert.rejects(sending, /active/)
  assert.equal((await h.run()).deliveries.some(item => item.text === 'late send'), false)
})
