import { clone } from './util.js'
import { errorCode, errorMessage, fail, OrchestrationError } from './errors.js'

/** Owns exactly one storageDomain handle and serializes every lifecycle/read/write operation. */
export class RunStore {
  #storageDomain
  #spec
  #domain = null
  #chain = Promise.resolve()
  #available = false
  #quarantine = false
  #closing = false
  #generation = 0

  constructor(storageDomain, spec) {
    this.#storageDomain = storageDomain
    this.#spec = spec
  }

  get available() {
    return this.#available && !this.#quarantine && !this.#closing
  }

  get quarantined() {
    return this.#quarantine
  }

  async open() {
    if (this.#domain !== null) fail('already-open', `Domain "${this.#spec.name}" is already owned by this plugin`)
    if (this.#storageDomain.get(this.#spec.name) !== undefined) {
      fail('already-open', `Domain "${this.#spec.name}" is already open by another owner`)
    }
    // A rejected open transfers no handle to us; in particular, never close another owner's handle.
    this.#domain = await this.#storageDomain.open(this.#spec)
    this.#available = true
    this.#closing = false
  }

  async get(runId) {
    return this.#enqueue(async () => clone(this.#table().get(runId) ?? null))
  }

  async list() {
    return this.#enqueue(async () => [...this.#table().entries()].map(([, record]) => clone(record)))
  }

  async put(runId, record) {
    return this.#enqueue(async () => {
      const next = this.#parseRecord(clone(record))
      await this.#table().put(runId, next)
      return clone(next)
    })
  }

  async update(runId, transform) {
    return this.#enqueue(async () => {
      const updated = await this.#table().update(runId, current => {
        const next = transform(clone(current))
        if (next === undefined || typeof next.then === 'function') {
          throw new TypeError('Run update transforms must be synchronous and return a record')
        }
        // The real storageDomain commits transforms without parsing. Validate at
        // this last synchronous boundary so invalid authoritative state never lands.
        return this.#parseRecord(next)
      })
      return clone(updated)
    })
  }

  async close() {
    this.#closing = true
    this.#available = false
    await this.#chain
    const domain = this.#domain
    this.#domain = null
    if (domain !== null) await domain.close()
  }

  #parseRecord(record) {
    const schema = this.#spec.tables?.runs?.valueSchema
    if (schema === undefined) return record
    try {
      return schema.parse(record)
    } catch (error) {
      fail('invalid-run-record', `Run record failed schema validation; write refused: ${errorMessage(error)}`)
    }
  }

  #table() {
    if (!this.available || this.#domain === null) {
      fail('storage-unavailable', 'Research orchestration storage is unavailable or reopening')
    }
    return this.#domain.table('runs')
  }

  #enqueue(operation) {
    if (this.#closing) return Promise.reject(new OrchestrationError('storage-closed', 'Research orchestration storage is closed'))
    if (this.#quarantine) return Promise.reject(new OrchestrationError('storage-quarantine', 'Research orchestration storage is reopening after unknown-state'))
    if (!this.#available) return Promise.reject(new OrchestrationError('storage-unavailable', 'Research orchestration storage is not open'))
    const generation = this.#generation
    const result = this.#chain.then(async () => {
      if (generation !== this.#generation) {
        throw new OrchestrationError('storage-reopened', 'Storage reopened; retry through research_orchestration_recover')
      }
      try {
        return await operation()
      } catch (error) {
        if (errorCode(error) === 'unknown-state') await this.#recoverUnknownState(error)
        throw error
      }
    })
    this.#chain = result.catch(() => {})
    return result
  }

  async #recoverUnknownState(cause) {
    this.#quarantine = true
    this.#available = false
    this.#generation += 1
    const previous = this.#domain
    this.#domain = null
    let reopened
    try {
      if (previous !== null) await previous.close()
      reopened = await this.#storageDomain.open(this.#spec)
      this.#domain = reopened
      this.#available = true
      this.#quarantine = false
    } catch (reopenError) {
      if (reopened !== undefined) await reopened.close().catch(() => {})
      this.#domain = null
      this.#quarantine = true
      throw new OrchestrationError('storage-quarantine', `Storage unknown-state (${errorMessage(cause)}); close/reopen failed: ${errorMessage(reopenError)}`)
    }
  }
}
