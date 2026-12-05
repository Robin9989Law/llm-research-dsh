import { createHash, randomUUID } from 'node:crypto'
import { fail } from './errors.js'

export const ROLES = Object.freeze(['lead', 'reviewer', 'gpu'])
export const ACTIVE_RUN_STATES = Object.freeze(['starting', 'active', 'degraded'])
export const MAX_TEXT_CODE_POINTS = 12_000
export const MAX_EVIDENCE_ITEMS = 20
export const MAX_EVIDENCE_CODE_POINTS = 2_000
export const MAX_DELIVERIES = 500
export const MAX_ORDINARY_DELIVERIES = 498
export const MAX_GATES = 200

export function nowIso(clock = () => Date.now()) {
  return new Date(clock()).toISOString()
}

export function newRunId() {
  return `run-${randomUUID()}`
}

export function newSessionId() {
  return `session-${randomUUID()}`
}

export function newMessageId() {
  return `msg-${randomUUID()}`
}

export function newGateId() {
  return `gate-${randomUUID()}`
}

export function requestIdFor(messageId) {
  return `research-orchestration-${messageId}`
}

export function codePointLength(text) {
  return [...text].length
}

export function truncateCodePoints(text, maximum) {
  return [...String(text)].slice(0, maximum).join('')
}

export function boundedText(value, name, { required = true, max = MAX_TEXT_CODE_POINTS } = {}) {
  if (typeof value !== 'string' || (required && value.trim().length === 0)) {
    fail('invalid-text', `${name} must be ${required ? 'a non-empty' : 'a'} string`)
  }
  if (codePointLength(value) > max) {
    fail('text-too-long', `${name} exceeds ${max} Unicode code points`, { max })
  }
  return value
}

export function optionalBoundedText(value, name, options) {
  return value === undefined ? undefined : boundedText(value, name, options)
}

/** Stable JSON with recursively sorted object keys; undefined object fields are omitted. */
export function canonicalJson(value) {
  if (value === undefined) throw new TypeError('canonical JSON cannot represent undefined')
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return JSON.stringify(value)
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new TypeError('canonical JSON requires finite numbers')
    return JSON.stringify(value)
  }
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`
  if (typeof value === 'object') {
    const entries = Object.entries(value)
      .filter(([, entry]) => entry !== undefined)
      .sort(([left], [right]) => left.localeCompare(right))
    return `{${entries.map(([key, entry]) => `${JSON.stringify(key)}:${canonicalJson(entry)}`).join(',')}}`
  }
  throw new TypeError(`canonical JSON cannot represent ${typeof value}`)
}

export function sha256(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex')
}

export function clone(value) {
  return value === undefined ? undefined : structuredClone(value)
}

export function sameSelection(left, right) {
  return left?.provider === right?.provider
    && left?.model === right?.model
    && left?.reasoningEffort === right?.reasoningEffort
}

export class KeyedMutex {
  #tails = new Map()

  async run(key, operation) {
    const previous = this.#tails.get(key) ?? Promise.resolve()
    let release
    const current = new Promise(resolve => { release = resolve })
    const tail = previous.then(() => current)
    this.#tails.set(key, tail)
    await previous
    try {
      return await operation()
    } finally {
      release()
      if (this.#tails.get(key) === tail) this.#tails.delete(key)
    }
  }
}

export function assertRole(role) {
  if (!ROLES.includes(role)) fail('unknown-role', `Unknown orchestration role: ${String(role)}`)
  return role
}

export function isPlainObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function takeBounded(items, offset = 0, limit = 50) {
  const safeOffset = Number.isInteger(offset) && offset >= 0 ? offset : 0
  const safeLimit = Number.isInteger(limit) ? Math.max(1, Math.min(100, limit)) : 50
  return {
    items: items.slice(safeOffset, safeOffset + safeLimit),
    offset: safeOffset,
    limit: safeLimit,
    total: items.length,
    hasMore: safeOffset + safeLimit < items.length,
  }
}
