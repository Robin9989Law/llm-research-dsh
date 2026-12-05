import test from 'node:test'
import assert from 'node:assert/strict'
import { createHarness } from './helpers/fake.js'
import { assertGateCapacity } from '../lib/gates.js'

test('initial model select failure preserves the planned stage and can recover without another create or global default write', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.createHook = ({ phase, agent }) => {
    if (phase !== 'after') return
    const select = agent.model.select
    agent.model.select = selection => {
      if (once) {
        once = false
        throw new Error('model append failed')
      }
      return select(selection)
    }
  }
  h.sessionController.selectModel = () => { throw new Error('global default must not be written') }
  const first = await h.orchestrator.start({}, h.exec())
  assert.equal(first.status, 'degraded')
  assert.match(first.degradedReason, /model append failed/)
  assert.equal((await h.run()).roles.reviewer.modelAppliedAt, null)
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(recovered.status, 'active')
  assert.equal(h.sessionController.createCalls.filter(call => call.sessionId === 'session-planned-1').length, 1)
})

test('run update failure after create keeps planned id and explicit recover performs no create probe', async () => {
  const h = await createHarness()
  let once = true
  h.sessionController.createHook = ({ phase }) => {
    if (phase !== 'after' || !once) return
    once = false
    h.storageDomain.failure = {
      operation: 'update',
      throw() {
        h.storageDomain.failure = null
        throw new Error('run update failed')
      },
    }
  }
  const first = await h.orchestrator.start({}, h.exec())
  assert.equal(first.status, 'degraded')
  assert.equal((await h.run()).roles.reviewer.stage, 'planned')
  const recovered = await h.orchestrator.recover({}, h.exec())
  assert.equal(recovered.status, 'active')
  assert.equal(h.sessionController.createCalls.filter(call => call.sessionId === 'session-planned-1').length, 1)
})

test('199 gates permits only GO_CLOSEOUT as the final retained gate', () => {
  const run = { gates: Array.from({ length: 199 }, (_, index) => ({ gateId: `g${index}` })) }
  assert.throws(() => assertGateCapacity(run, 'GO_FULL'), /only GO_CLOSEOUT/)
  assert.doesNotThrow(() => assertGateCapacity(run, 'GO_CLOSEOUT'))
  run.gates.push({ gateId: 'closeout' })
  assert.throws(() => assertGateCapacity(run, 'GO_CLOSEOUT'), /200 gates/)
})
