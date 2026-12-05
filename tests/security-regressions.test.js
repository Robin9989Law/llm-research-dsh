import test from 'node:test'
import assert from 'node:assert/strict'
import { createHarness, FakeStorageDomain, FakeWorkspace, signGate, startActive, M, N } from './helpers/fake.js'
import { hasAckSendToolResult } from '../lib/history.js'
import { RunStore } from '../lib/store.js'

const LATE_STAGES = ['attached', 'model-applied', 'renamed', 'bootstrap-pending', 'bootstrap-accepted']

async function degradedAtStage(h, roleName, stage) {
  const active = await startActive(h)
  const run = await h.run()
  const role = run.roles[roleName]
  const oldBootstrap = run.deliveries.find(item => item.messageId === role.bootstrapMessageId)
  run.status = 'degraded'
  role.stage = stage
  if (['attached', 'model-applied', 'renamed'].includes(stage)) {
    run.deliveries = run.deliveries.filter(item => item.messageId !== role.bootstrapMessageId)
    role.bootstrapMessageId = null
    role.bootstrapAcceptedAt = null
    const session = h.sessionController.sessions.get(role.sessionId)
    session.events = session.events.filter(event => event.type !== 'agent/inbox/spliced'
      && !(event.type === 'user/message' && event.data?.source?.rpcId === oldBootstrap?.requestId))
  }
  await h.store.put(run.runId, run)
  return { active, run, role, session: h.sessionController.sessions.get(role.sessionId) }
}

test('recover revalidates reviewer/gpu at every post-planned stage: identity, detach, extra Workspace, cwd, preset, model history and unexpected turn fail closed', async () => {
  for (const roleName of ['reviewer', 'gpu']) {
    for (const stage of LATE_STAGES) {
      for (const fault of ['detach', 'extra-workspace', 'identity', 'cwd', 'preset', 'model-history', 'unexpected-turn']) {
        const workspace = new FakeWorkspace('workspace-1', '/work', ['session-lead'])
        const h = await createHarness({ workspaces: [workspace] })
        const { run, session } = await degradedAtStage(h, roleName, stage)
        if (fault === 'detach') workspace.sessionIds = workspace.sessionIds.filter(id => id !== session.id)
        if (fault === 'extra-workspace') h.workspaceRegistry.workspaces.push(new FakeWorkspace('workspace-extra', '/elsewhere', [session.id]))
        if (fault === 'identity') session.header.id = 'session-other'
        if (fault === 'cwd') session.header.cwd = '/conflict'
        if (fault === 'preset') session.header.agentPreset = 'preset-conflict'
        if (fault === 'model-history') session.events.find(event => event.type === 'model/selection').data = { ...N }
        if (fault === 'unexpected-turn') session.append('turn/start', { turn: 99 })
        const creates = h.sessionController.createCalls.length
        const prompts = h.sessionController.promptCalls.length
        const deliveryIds = run.deliveries.map(item => item.messageId)
        const plannedIds = Object.fromEntries(['reviewer', 'gpu'].map(role => [role, run.roles[role].sessionId]))

        const recovered = await h.orchestrator.recover({}, h.exec())
        const final = await h.run()
        const label = `${roleName}/${stage}/${fault}`
        assert.equal(recovered.status, 'degraded', label)
        assert.equal(final.status, 'degraded', label)
        assert.ok(recovered.degradedReason, label)
        assert.equal(h.sessionController.createCalls.length, creates, `${label}: no recreate`)
        assert.equal(h.sessionController.promptCalls.length, prompts, `${label}: no extra prompt/mint`)
        assert.deepEqual(final.deliveries.map(item => item.messageId), deliveryIds, `${label}: no extra mint`)
        for (const role of ['reviewer', 'gpu']) assert.equal(final.roles[role].sessionId, plannedIds[role], label)
      }
    }
  }
})

test('bootstrap-accepted recover rejects same requestId with a changed envelope hash', async () => {
  for (const roleName of ['reviewer', 'gpu']) {
    const workspace = new FakeWorkspace('workspace-1', '/work', ['session-lead'])
    const h = await createHarness({ workspaces: [workspace] })
    const { run, session } = await degradedAtStage(h, roleName, 'bootstrap-accepted')
    const bootstrap = run.deliveries.find(item => item.messageId === run.roles[roleName].bootstrapMessageId)
    const inbox = session.events.find(event => event.type === 'agent/inbox/spliced'
      && event.data.inserted.some(message => message.source?.rpcId === bootstrap.requestId))
    const message = inbox.data.inserted.find(item => item.source?.rpcId === bootstrap.requestId)
    message.content[0].text += ' tampered'
    assert.equal(message.source.rpcId, bootstrap.requestId)
    const creates = h.sessionController.createCalls.length
    const recovered = await h.orchestrator.recover({}, h.exec())
    assert.equal(recovered.status, 'degraded', roleName)
    assert.match(recovered.degradedReason, /different envelope hash/, roleName)
    assert.equal(h.sessionController.createCalls.length, creates)
    assert.equal((await h.run()).status, 'degraded')
  }
})

test('final active transform catches reviewer detach while gpu recovery is in progress', async () => {
  const workspace = new FakeWorkspace('workspace-1', '/work', ['session-lead'])
  const h = await createHarness({ workspaces: [workspace] })
  const { run } = await degradedAtStage(h, 'reviewer', 'bootstrap-accepted')
  const gpu = h.sessionController.sessions.get(run.roles.gpu.sessionId)
  const reviewerId = run.roles.reviewer.sessionId
  let detached = false
  h.sessionController.eventsHook = async ({ session }) => {
    if (session === gpu && !detached) {
      workspace.sessionIds = workspace.sessionIds.filter(id => id !== reviewerId)
      detached = true
    }
  }
  const creates = h.sessionController.createCalls.length
  const prompts = h.sessionController.promptCalls.length
  const deliveryIds = run.deliveries.map(item => item.messageId)
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(detached, true, 'interleaving actually ran during gpu history validation')
  assert.equal(recovered.status, 'degraded')
  assert.match(recovered.degradedReason, /before active|direct member/)
  const final = await h.run()
  assert.equal(final.status, 'degraded')
  assert.equal(workspace.sessionIds.includes(reviewerId), false)
  assert.equal(h.sessionController.createCalls.length, creates)
  assert.equal(h.sessionController.promptCalls.length, prompts)
  assert.deepEqual(final.deliveries.map(item => item.messageId), deliveryIds)
})

test('lead snapshot lengths and canonical cwd are rejected before intent/create', async () => {
  for (const [field, value] of [
    ['provider', 'p'.repeat(257)], ['model', 'm'.repeat(257)], ['reasoningEffort', 'r'.repeat(129)],
  ]) {
    const h = await createHarness()
    h.leadAgent.model.current = () => ({ ...M, [field]: value })
    await assert.rejects(h.orchestrator.start({}, h.exec()), /exceeds the durable schema limit/)
    assert.equal((await h.store.list()).length, 0)
    assert.equal(h.sessionController.createCalls.length, 0)
  }
  for (const mode of ['preset', 'cwd']) {
    const h = await createHarness()
    if (mode === 'preset') h.leadSession.currentPreset = 'p'.repeat(513)
    else h.leadSession.header.cwd = `/work/${'x'.repeat(4096)}`
    await assert.rejects(h.orchestrator.start({}, h.exec()), /exceeds the durable schema limit|at most 4096/)
    assert.equal((await h.store.list()).length, 0)
    assert.equal(h.sessionController.createCalls.length, 0)
  }
})

test('RunStore fully parses every put/update before committing authoritative run state', async () => {
  const h = await createHarness()
  await startActive(h)
  const run = await h.run()
  const backend = new FakeStorageDomain()
  let parseCalls = 0
  const store = new RunStore(backend, {
    name: 'schema-test', version: 1,
    tables: { runs: { valueSchema: { parse(value) {
      parseCalls += 1
      if (typeof value.runId !== 'string' || value.runId.length === 0 || value.runId.length > 256
        || typeof value.cwd !== 'string' || value.cwd.length === 0 || value.cwd.length > 4096
        || typeof value.agentPreset !== 'string' || value.agentPreset.length === 0 || value.agentPreset.length > 512
        || typeof value.modelSnapshot?.provider !== 'string' || value.modelSnapshot.provider.length === 0 || value.modelSnapshot.provider.length > 256) {
        throw new Error('complete run schema rejected value')
      }
      return structuredClone(value)
    } } } },
  })
  await store.open()
  await store.put(run.runId, run)
  await assert.rejects(store.put(run.runId, { ...run, modelSnapshot: { ...run.modelSnapshot, provider: 'p'.repeat(257) } }), /schema validation/)
  await assert.rejects(store.update(run.runId, current => {
    current.cwd = 'x'.repeat(4097)
    return current
  }), /schema validation/)
  assert.deepEqual(await store.get(run.runId), run)
  assert.equal(parseCalls, 3, 'put and every update transform are parsed')
  await store.close()
})

function appendSendEvidence(session, ack, { args, result = ack, callId = 'call-retry', rawText, sourceCallId = callId, toolError, messageError } = {}) {
  session.append('tool/call', {
    turn: 1,
    step: 1,
    callId,
    name: 'research_orchestration_send',
    arguments: typeof args === 'string' ? args : JSON.stringify(args),
  })
  session.append('tool/result', {
    turn: 1,
    step: 1,
    ...(toolError === undefined ? {} : { error: toolError }),
    message: {
      role: 'tool',
      toolCallId: callId,
      ...(messageError === undefined ? {} : { isError: messageError }),
      source: { kind: 'tool', callId: sourceCallId },
      content: [{ type: 'text', text: rawText ?? JSON.stringify({
        messageId: result.messageId,
        requestId: result.requestId,
        deliveryState: result.deliveryState,
      }) }],
    },
  })
}

async function acceptedAck(h, roleName) {
  await startActive(h)
  const run = await h.run()
  const session = h.sessionController.sessions.get(run.roles[roleName].sessionId)
  const ack = await h.orchestrator.send({
    kind: 'ack', to: 'lead', inReplyTo: run.roles[roleName].bootstrapMessageId, text: '收到',
  }, h.exec(session))
  assert.equal(ack.deliveryState, 'accepted')
  return { run, session, ack }
}

test('reviewer/gpu lost first ack result recovers ready through immutable messageId retry with strict structured evidence', async () => {
  for (const roleName of ['reviewer', 'gpu']) {
    const h = await createHarness()
    const { session, ack } = await acceptedAck(h, roleName)
    session.append('tool/call', {
      turn: 1, step: 1, callId: 'call-first-lost', name: 'research_orchestration_send',
      arguments: JSON.stringify({ kind: 'ack', to: 'lead', inReplyTo: ack.inReplyTo, text: '收到' }),
    })
    appendSendEvidence(session, ack, { args: { messageId: ack.messageId }, callId: 'call-retry' })
    const recovered = await h.orchestrator.recover({}, h.exec(session))
    assert.equal(recovered.ready.find(item => item.role === roleName).ready, true, roleName)
    assert.notEqual(recovered.roles[roleName].readyAt, null, roleName)
  }
})

test('ack evidence rejects different messageId, wrong requestId, ordinary message retry, free text, mismatched callId and tool errors', async () => {
  for (const roleName of ['reviewer', 'gpu']) {
    for (const fault of ['different-messageId', 'wrong-requestId', 'ordinary-message', 'free-text', 'wrong-callId', 'modified-retry', 'tool-error', 'message-error']) {
      const h = await createHarness()
      const { session, ack } = await acceptedAck(h, roleName)
      const args = fault === 'ordinary-message' ? { kind: 'message', to: 'lead', text: 'x' }
        : fault === 'modified-retry' ? { messageId: ack.messageId, text: 'changed' }
          : { messageId: ack.messageId }
      const result = fault === 'different-messageId' ? { ...ack, messageId: 'msg-other' }
        : fault === 'wrong-requestId' ? { ...ack, requestId: 'request-other' } : ack
      appendSendEvidence(session, ack, {
        args,
        result,
        rawText: fault === 'free-text' ? `accepted ${ack.messageId} ${ack.requestId}` : undefined,
        sourceCallId: fault === 'wrong-callId' ? 'call-other' : 'call-retry',
        toolError: fault === 'tool-error' ? { message: 'send failed' } : undefined,
        messageError: fault === 'message-error' ? true : undefined,
      })
      assert.equal(hasAckSendToolResult({ complete: true, events: session.events }, ack), false, `${roleName}/${fault}`)
      const recovered = await h.orchestrator.recover({}, h.exec(session))
      assert.equal(recovered.ready.find(item => item.role === roleName).ready, false, `${roleName}/${fault}`)
      assert.equal(recovered.roles[roleName].readyAt, null, `${roleName}/${fault}`)
    }
  }
})

test('status currentAuthorization is non-null only for active latest executable gate', async () => {
  const h = await createHarness()
  let failBootstrap = true
  h.sessionController.promptHook = ({ phase }) => {
    if (phase === 'before' && failBootstrap) {
      failBootstrap = false
      throw new Error('bootstrap not admitted')
    }
  }
  const starting = await h.orchestrator.start({}, h.exec())
  assert.equal(starting.status, 'starting')
  assert.equal(starting.currentAuthorization, null)
  await h.orchestrator.recover({}, h.exec())
  const gate = await signGate(h)
  const active = await h.orchestrator.status({}, h.exec())
  assert.deepEqual(active.currentAuthorization, { gateId: gate.gateId, revision: 1, decision: 'GO_SMOKE' })

  const run = await h.run()
  run.status = 'degraded'
  await h.store.put(run.runId, run)
  assert.equal((await h.orchestrator.status({}, h.exec())).currentAuthorization, null)

  run.status = 'active'
  await h.store.put(run.runId, run)
  await signGate(h, { decision: 'GO_CLOSEOUT', commitSha: null })
  const closed = await h.orchestrator.status({}, h.exec())
  assert.equal(closed.status, 'closed')
  assert.equal(closed.currentAuthorization, null)

  run.status = 'starting'
  await h.store.put(run.runId, run)
  assert.equal((await h.orchestrator.status({}, h.exec())).currentAuthorization, null)
})
