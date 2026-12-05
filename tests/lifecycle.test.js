import test from 'node:test'
import assert from 'node:assert/strict'
import { RunStore } from '../lib/store.js'
import { FakeStorageDomain } from './helpers/fake.js'

const spec = { name: 'lifecycle-test', version: 1 }
const record = { runId: 'run-1', deliveries: [], gates: [], status: 'active' }

test('already-open fails without stealing or closing another owner handle', async () => {
  const backend = new FakeStorageDomain()
  const external = await backend.open(spec)
  const store = new RunStore(backend, spec)
  await assert.rejects(store.open(), /already open/)
  assert.equal(backend.owner, external)
  assert.equal(backend.closeCount, 0)
  await external.close()
})

test('unknown-state quarantines concurrent calls, closes/reopens, then permits explicit reconciliation reads', async () => {
  const backend = new FakeStorageDomain()
  const store = new RunStore(backend, spec)
  await store.open()
  await store.put(record.runId, record)
  let releaseClose
  const closeBarrier = new Promise(resolve => { releaseClose = resolve })
  const originalClose = backend.owner.close
  let delayClose = true
  backend.owner.close = async () => {
    if (delayClose) {
      delayClose = false
      await closeBarrier
    }
    return originalClose()
  }
  backend.failure = {
    operation: 'update',
    throw() {
      backend.failure = null
      const error = new Error('durable outcome unknown')
      error.code = 'unknown-state'
      throw error
    },
  }
  const writing = store.update(record.runId, current => ({ ...current, status: 'starting' }))
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(store.quarantined, true)
  await assert.rejects(store.get(record.runId), /reopening/)
  releaseClose()
  await assert.rejects(writing, /unknown/)
  assert.equal(backend.closeCount, 1)
  assert.equal(backend.openCount, 2)
  assert.equal(store.quarantined, false)
  assert.equal((await store.get(record.runId)).status, 'active', 'unknown write is not falsely committed')
})

test('unload/reload retains records and close rejects later operations', async () => {
  const backend = new FakeStorageDomain()
  const first = new RunStore(backend, spec)
  await first.open()
  await first.put(record.runId, record)
  await first.close()
  await assert.rejects(first.get(record.runId), /closed|unavailable/)
  const second = new RunStore(backend, spec)
  await second.open()
  assert.deepEqual(await second.get(record.runId), record)
  assert.equal(backend.openCount, 2)
  await second.close()
})

test('single write chain serializes transforms and rejects asynchronous transforms', async () => {
  const backend = new FakeStorageDomain()
  const store = new RunStore(backend, spec)
  await store.open()
  await store.put(record.runId, { ...record, count: 0 })
  await Promise.all(Array.from({ length: 25 }, () => store.update(record.runId, current => {
    current.count += 1
    return current
  })))
  assert.equal((await store.get(record.runId)).count, 25)
  await assert.rejects(store.update(record.runId, async current => current), /synchronous/)
  await store.close()
})

test('reopen failure leaves storage fail-closed instead of retrying in quarantine', async () => {
  const backend = new FakeStorageDomain()
  const store = new RunStore(backend, spec)
  await store.open()
  await store.put(record.runId, record)
  const originalOpen = backend.open.bind(backend)
  let failReopen = true
  backend.open = async value => {
    if (failReopen) {
      failReopen = false
      throw new Error('medium unavailable')
    }
    return originalOpen(value)
  }
  backend.failure = {
    operation: 'update',
    throw() {
      backend.failure = null
      const error = new Error('unknown')
      error.code = 'unknown-state'
      throw error
    },
  }
  await assert.rejects(store.update(record.runId, current => current), /close\/reopen failed/)
  assert.equal(store.available, false)
  assert.equal(store.quarantined, true)
  await assert.rejects(store.get(record.runId), /reopening/)
})
