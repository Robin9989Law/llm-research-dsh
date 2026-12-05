import test from 'node:test'
import assert from 'node:assert/strict'
import { createHarness, startActive, FakeSession, FakeWorkspace, LEAD_ID, M, N } from './helpers/fake.js'

test('start preallocates ids, serializes reentry, and creates two independent ordinary Sessions once', async () => {
  const h = await createHarness()
  const [left, right] = await Promise.all([
    h.orchestrator.start({}, h.exec()),
    h.orchestrator.start({}, h.exec()),
  ])
  assert.equal(left.status, 'active')
  assert.equal(right.status, 'active')
  assert.equal(h.sessionController.createCalls.length, 2)
  const ids = h.sessionController.createCalls.map(call => call.sessionId)
  assert.deepEqual(ids, ['session-planned-1', 'session-planned-2'])
  assert.notEqual(ids[0], ids[1])
  for (const [index, role] of ['reviewer', 'gpu'].entries()) {
    const session = h.sessionController.sessions.get(ids[index])
    assert.equal(session.header.origin, undefined)
    assert.equal(session.header.parentSession, undefined)
    assert.equal(session.header.isSeeded, false)
    assert.equal(session.header.cwd, '/work')
    assert.equal(session.header.agentPreset, 'preset-m')
    assert.equal(session.events.some(event => event.data?.source?.rpcId?.includes('session-lead')), false)
    assert.deepEqual(session.agent.selectCalls[0], M)
  }
  assert.equal(left.roles.reviewer.readyAt, null)
  assert.equal(left.roles.gpu.readyAt, null)
  assert.notEqual(left.roles.reviewer.bootstrapAcceptedAt, null)
  assert.equal(left.roles.reviewer.ackAcceptedAt, null)
})

test('start renames the lead coordinator before creating role Sessions and uses role/project/run titles', async () => {
  const h = await createHarness()
  const active = await h.orchestrator.start({}, h.exec())
  assert.equal(active.status, 'active')
  const first = h.sessionController.operations[0]
  assert.equal(first.op, 'rename')
  assert.equal(first.sessionId, LEAD_ID)
  assert.match(first.title, /^coordinator · work$/)
  const createIndexes = h.sessionController.operations
    .map((operation, index) => operation.op === 'create' ? index : -1)
    .filter(index => index >= 0)
  assert.equal(createIndexes.length, 2)
  assert.ok(createIndexes.every(index => index > 0), 'both role Sessions are created after the lead rename')
  const titles = h.sessionController.renameCalls.map(call => call.title)
  assert.match(titles[0], /^coordinator · work$/)
  assert.match(titles[1], /^reviewer · work$/)
  assert.match(titles[2], /^gpu · work$/)
})

test('role titles normalize control characters and whitespace in the project name', async () => {
  const h = await createHarness({ leadOptions: { cwd: '/tmp/My  Project\u0001' } })
  await h.orchestrator.start({}, h.exec())
  assert.equal(h.sessionController.renameCalls[0].title, 'coordinator · My Project')
  assert.equal(h.sessionController.renameCalls[1].title, 'reviewer · My Project')
  assert.equal(h.sessionController.renameCalls[2].title, 'gpu · My Project')
})

test('Workspace 0/1/multiple/path mismatch rules are exact and direct membership precedes active', async () => {
  const zero = await createHarness()
  await startActive(zero)
  assert.equal((await zero.run()).workspaceId, null)

  const workspace = new FakeWorkspace('workspace-1', '/work', ['session-lead'])
  const one = await createHarness({ workspaces: [workspace] })
  const active = await startActive(one)
  assert.equal(active.workspaceId, 'workspace-1')
  assert.equal(active.status, 'active')
  for (const role of ['reviewer', 'gpu']) {
    assert.equal(workspace.sessionIds.includes(active.roles[role].sessionId), true)
  }
  assert.equal(workspace.attachCalls.length, 2)

  const multiWorkspaces = [
    new FakeWorkspace('workspace-a', '/work', ['session-lead']),
    new FakeWorkspace('workspace-b', '/work', ['session-lead']),
  ]
  const multi = await createHarness({ workspaces: multiWorkspaces })
  await assert.rejects(multi.orchestrator.start({}, multi.exec()), /direct member of 2/)
  assert.equal(multi.sessionController.createCalls.length, 0)
  assert.equal((await multi.store.list()).length, 0)

  const mismatch = await createHarness({ workspaces: [new FakeWorkspace('workspace-x', '/elsewhere', ['session-lead'])] })
  await assert.rejects(mismatch.orchestrator.start({}, mismatch.exec()), /does not match/)
  assert.equal(mismatch.sessionController.createCalls.length, 0)
  assert.equal((await mismatch.store.list()).length, 0)
})

test('create returning a different id records the actual side effect and never mints a replacement', async () => {
  const h = await createHarness()
  h.sessionController.createHook = ({ phase, result }) => phase === 'after' ? { ...result, sessionId: 'session-unexpected' } : undefined
  const result = await h.orchestrator.start({}, h.exec())
  assert.equal(result.status, 'degraded')
  assert.match(result.error, /different sessionId/)
  const run = await h.run()
  assert.equal(run.roles.reviewer.actualSessionId, 'session-unexpected')
  assert.equal(run.roles.reviewer.stage, 'planned')
  await h.orchestrator.recover({}, h.exec())
  assert.equal(h.sessionController.createCalls.length, 1)
  assert.deepEqual(h.sessionController.createdIds, ['session-planned-1'])
})

test('create durable before response crash resumes the same planned id without create probing', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.createHook = ({ phase }) => {
    if (phase === 'after' && once) {
      once = false
      throw new Error('create response lost')
    }
  }
  const first = await h.orchestrator.start({}, h.exec())
  assert.equal(first.status, 'degraded')
  assert.equal((await h.run()).roles.reviewer.stage, 'planned')
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(recovered.status, 'active')
  assert.equal(h.sessionController.createCalls.filter(call => call.sessionId === 'session-planned-1').length, 1)
  assert.equal(h.sessionController.createCalls.length, 2, 'gpu is created once after reviewer recovery')
})

test('planned-existing with an unexplained turn fails closed without rename, bootstrap, or another create', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.createHook = ({ phase, session }) => {
    if (phase === 'after' && once) {
      once = false
      session.append('turn/start', { turn: 1 })
      throw new Error('create response lost')
    }
  }
  await h.orchestrator.start({}, h.exec())
  const beforePrompts = h.sessionController.promptCalls.length
  const result = await h.orchestrator.recover({}, h.exec())
  assert.equal(result.status, 'degraded')
  assert.match(result.degradedReason, /planned stage|ownership|turn/i)
  assert.equal(h.sessionController.createCalls.length, 1)
  assert.equal(h.sessionController.renameCalls.filter(call => call.sessionId !== LEAD_ID).length, 0)
  assert.equal(h.sessionController.promptCalls.length, beforePrompts)
})

test('attach failure and attach-durable/response-lost both recover by direct membership, never by create', async () => {
  for (const durable of [false, true]) {
    const workspace = new FakeWorkspace('workspace-1', '/work', ['session-lead'])
    const h = await createHarness({ workspaces: [workspace] })
    let once = true
    workspace.attachHook = async (target, sessionId) => {
      if (once) {
        once = false
        if (durable) target.sessionIds.push(sessionId)
        throw new Error('attach response failed')
      }
    }
    await h.orchestrator.start({}, h.exec())
    const recovered = await h.orchestrator.recover({}, h.exec())
    assert.equal(recovered.status, 'active', `durable=${durable}`)
    assert.equal(h.sessionController.createCalls.length, 2)
    assert.deepEqual(h.sessionController.createdIds, ['session-planned-1', 'session-planned-2'])
    assert.equal(workspace.sessionIds.filter(id => id === 'session-planned-1').length, 1)
  }
})

test('rename failure retains the stage and recover reuses the same role/model/bootstrap ids', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.renameHook = ({ request }) => {
    if (once && request.title.startsWith('reviewer ')) {
      once = false
      throw new Error('rename failed')
    }
  }
  const first = await h.orchestrator.start({}, h.exec())
  assert.equal(first.status, 'degraded')
  const reviewerId = (await h.run()).roles.reviewer.sessionId
  const modelWrites = h.sessionController.sessions.get(reviewerId).agent.selectCalls.length
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(recovered.status, 'active')
  assert.equal(h.sessionController.createCalls.length, 2)
  assert.equal(h.sessionController.sessions.get(reviewerId).agent.selectCalls.length, modelWrites)
  assert.equal(h.sessionController.renameCalls.filter(call => call.sessionId === reviewerId).length, 2)
})

test('bootstrap admission followed by response failure is unknown, then reconciles with the same requestId', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.promptHook = ({ phase }) => {
    if (phase === 'after' && once) {
      once = false
      throw new Error('accepted response lost')
    }
  }
  const first = await h.orchestrator.start({}, h.exec())
  assert.equal(first.status, 'starting')
  const run = await h.run()
  const bootstrap = run.deliveries[0]
  assert.equal(bootstrap.deliveryState, 'unknown')
  assert.equal(run.roles.reviewer.bootstrapAcceptedAt, null)
  const prompts = h.sessionController.promptCalls.length
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(recovered.status, 'active')
  assert.equal(h.sessionController.promptCalls.length, prompts + 1, 'only gpu bootstrap needs a first prompt')
  const final = await h.run()
  assert.equal(final.deliveries[0].requestId, bootstrap.requestId)
  assert.equal(final.deliveries[0].deliveryState, 'accepted')
  assert.notEqual(final.roles.reviewer.bootstrapAcceptedAt, null)
})

test('missing provider/model or null preset rejects before intent and every Session side effect', async () => {
  for (const mode of ['model', 'preset']) {
    const h = await createHarness()
    if (mode === 'model') h.leadAgent.model.current = () => undefined
    else h.leadSession.currentPreset = null
    await assert.rejects(h.orchestrator.start({}, h.exec()), mode === 'model' ? /provider\/model/ : /preset-free/)
    assert.equal(h.sessionController.createCalls.length, 0)
    assert.equal(h.sessionController.promptCalls.length, 0)
    assert.equal((await h.store.list()).length, 0)
  }
})

test('lead blank-stage preset selection is snapshotted, and later role preset N is not reset', async () => {
  const h = await createHarness({ leadOptions: { agentPreset: 'preset-old', currentPreset: 'preset-after-blank' } })
  const active = await startActive(h)
  assert.equal(active.agentPreset, 'preset-after-blank')
  const reviewer = h.sessionController.sessions.get(active.roles.reviewer.sessionId)
  reviewer.currentPreset = 'preset-independent'
  await h.orchestrator.recover({}, h.exec())
  assert.equal(reviewer.currentPreset, 'preset-independent')
  assert.equal(reviewer.header.agentPreset, 'preset-after-blank')
})

test('durable initial M with missing run marker plus later N is reconciled without rewriting M or global default', async () => {
  const h = await createHarness()
  const active = await startActive(h)
  const reviewer = h.sessionController.sessions.get(active.roles.reviewer.sessionId)
  assert.deepEqual(reviewer.agent.selectCalls, [M])
  reviewer.agent.model.select(N)
  const run = await h.run()
  run.status = 'degraded'
  run.roles.reviewer.stage = 'attached'
  run.roles.reviewer.modelAppliedAt = null
  run.roles.reviewer.modelEvidenceSeq = null
  await h.store.put(run.runId, run)
  h.sessionController.selectModel = () => { throw new Error('global default must not be written') }
  await h.orchestrator.recover({}, h.exec())
  assert.deepEqual(reviewer.agent.selectCalls, [M, N])
  assert.equal(reviewer.events.filter(event => event.type === 'model/selection').length, 2)
})

test('start final live fence rejects independent N appended after a fixed empty events cut', async () => {
  const h = await createHarness()
  let enteredResolve
  const entered = new Promise(resolve => { enteredResolve = resolve })
  let release
  const barrier = new Promise(resolve => { release = resolve })
  const counts = new Map()
  let injected = false
  h.sessionController.eventsHook = async ({ session, snapshot }) => {
    if (!session.id.startsWith('session-planned-')) return
    const count = (counts.get(session.id) ?? 0) + 1
    counts.set(session.id, count)
    if (count === 2 && snapshot.length === 0 && !injected) {
      injected = true
      enteredResolve()
      await barrier
    }
  }
  const starting = h.orchestrator.start({}, h.exec())
  await entered
  const reviewer = h.sessionController.sessions.get('session-planned-1')
  reviewer.agent.model.select(N)
  release()
  const result = await starting
  assert.equal(result.status, 'degraded')
  assert.match(result.degradedReason, /Live modelSelection/)
  assert.deepEqual(reviewer.agent.selectCalls, [N])
  assert.equal(reviewer.events.filter(event => event.type === 'model/selection' && event.data.model === M.model).length, 0)
})

test('recover final live fence rejects N, live=M without durable proof, and a new turn/step', async () => {
  for (const injection of ['N', 'M', 'turn', 'step']) {
    const h = await createHarness()
    const active = await startActive(h)
    const reviewer = h.sessionController.sessions.get(active.roles.reviewer.sessionId)
    const run = await h.run()
    run.status = 'degraded'
    run.roles.reviewer.stage = 'attached'
    run.roles.reviewer.modelAppliedAt = null
    run.roles.reviewer.modelEvidenceSeq = null
    await h.store.put(run.runId, run)
    reviewer.events = []
    reviewer.seq = 0
    reviewer.projection = null
    reviewer.agent.selectCalls = []
    let enteredResolve
    const entered = new Promise(resolve => { enteredResolve = resolve })
    let release
    const barrier = new Promise(resolve => { release = resolve })
    let emptyReads = 0
    h.sessionController.eventsHook = async ({ session, snapshot }) => {
      // attached recovery first performs the mandatory identity/history recheck;
      // inject on the following initial-model read to exercise the live fence,
      // not the separately tested durable model-history conflict branch.
      if (session === reviewer && snapshot.length === 0 && ++emptyReads === 2) {
        enteredResolve()
        await barrier
      }
    }
    const recovering = h.orchestrator.recover({}, h.exec())
    await entered
    if (injection === 'N') reviewer.agent.model.select(N)
    if (injection === 'M') reviewer.agent.model.select(M)
    if (injection === 'turn') reviewer.append('turn/start', { turn: 1 })
    if (injection === 'step') reviewer.append('step/start', { turn: 0, step: 1 })
    release()
    const result = await recovering
    assert.equal(result.status, 'degraded', injection)
    assert.match(result.degradedReason, /Live modelSelection/, injection)
    const expected = injection === 'N' ? [N] : injection === 'M' ? [M] : []
    assert.deepEqual(reviewer.agent.selectCalls, expected, injection)
  }
})

test('lazy shared modelSelection and turnBoundary reads fold current cursor on cold resume', async () => {
  const h = await createHarness()
  const active = await startActive(h)
  const gpu = h.sessionController.sessions.get(active.roles.gpu.sessionId)
  gpu.agent = null
  gpu.cold = true
  gpu.projection = null
  gpu.projectionWatermark = -1
  gpu.append('model/selection', N)
  gpu.append('turn/start', { turn: 1 })
  const resolved = await h.sessionController.resolveAgent(gpu.id)
  assert.equal(resolved.agent.session, gpu)
  assert.equal(gpu.cold, false)
  assert.deepEqual(h.modelSelectionHandle.stateOf(gpu).pending, N)
  assert.equal(h.agents.turnBoundaryOf(gpu).lastTurn, 1)
  assert.equal(gpu.projectionWatermark, gpu.seq - 1)
})
