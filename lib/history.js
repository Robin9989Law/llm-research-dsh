import { errorCode } from './errors.js'
import { sameSelection, sha256 } from './util.js'
import { textFromContent } from './envelope.js'

export const DEFAULT_HISTORY_BUDGET = Object.freeze({ maxPages: 24, maxEvents: 4096, pageSize: 100 })

export class HistoryReader {
  constructor(sessionController, budget = {}) {
    this.sessionController = sessionController
    this.budget = { ...DEFAULT_HISTORY_BUDGET, ...budget }
  }

  async readBounded(sessionId, { throughSeq, signal, budget } = {}) {
    const limits = { ...this.budget, ...budget }
    const events = []
    let beforeSeq
    let complete = false
    let pages = 0
    let cut = throughSeq
    for (; pages < limits.maxPages; pages += 1) {
      const request = {
        address: { kind: 'session', sessionId },
        maxMessages: limits.pageSize,
        ...(cut === undefined ? {} : { throughSeq: cut }),
        ...(beforeSeq === undefined ? {} : { beforeSeq }),
      }
      const page = await this.sessionController.events(request, signal ?? new AbortController().signal)
      if (cut === undefined) cut = page.cursor
      const records = page.records ?? []
      for (const record of records) {
        const event = record?.type === 'event' ? record.event : record
        if (event && typeof event.type === 'string') events.push(event)
      }
      if (!page.hasMore) {
        complete = true
        pages += 1
        break
      }
      const earliest = records[0]?.type === 'event' ? records[0].event?.seq : records[0]?.seq
      if (!Number.isSafeInteger(earliest) || earliest <= 0 || events.length > limits.maxEvents) break
      beforeSeq = earliest
      if (events.length >= limits.maxEvents) break
    }
    events.sort((left, right) => left.seq - right.seq)
    return {
      events,
      complete: complete && events.length <= limits.maxEvents,
      pages,
      eventCount: events.length,
      throughSeq: cut ?? -1,
    }
  }

  async opening(sessionId, signal) {
    const controller = new AbortController()
    const onAbort = () => controller.abort(signal.reason)
    if (signal !== undefined) {
      if (signal.aborted) throw signal.reason
      signal.addEventListener('abort', onAbort, { once: true })
    }
    try {
      const stream = this.sessionController.follow({
        address: { kind: 'session', sessionId },
        activate: false,
        maxMessages: 20,
      }, controller.signal)
      for await (const frame of stream) {
        if (frame.type === 'snapshot') return frame
        throw new Error(`Unexpected opening frame: ${String(frame.type)}`)
      }
      return null
    } finally {
      controller.abort()
      signal?.removeEventListener('abort', onAbort)
    }
  }

  async summaries(signal) {
    const result = await this.sessionController.list({}, signal ?? new AbortController().signal)
    return result.items
  }

  async inspectPlanned(sessionId, signal) {
    const summaries = await this.summaries(signal)
    const summary = summaries.find(item => item.sessionId === sessionId) ?? null
    if (summary === null) {
      try {
        const history = await this.readBounded(sessionId, { signal, budget: { maxPages: 1, maxEvents: 1, pageSize: 1 } })
        if (history.eventCount === 0 && history.complete) return { state: 'absent' }
      } catch (error) {
        if (isSessionNotFound(error)) return { state: 'absent' }
        return { state: 'unknown', error }
      }
      return { state: 'unknown', error: new Error('Session is absent from list but has durable events') }
    }
    try {
      const opening = await this.opening(sessionId, signal)
      if (opening === null) return { state: 'unknown', error: new Error('Session opening snapshot was empty') }
      return { state: 'present', summary, opening }
    } catch (error) {
      if (isSessionNotFound(error)) return { state: 'absent' }
      return { state: 'unknown', error }
    }
  }
}

export function isSessionNotFound(error) {
  return ['session/not-found', 'SESSION_QUERY_SESSION_NOT_FOUND'].includes(errorCode(error))
}

export function requestMatchesInEvents(events, delivery) {
  const matches = []
  for (const event of events) {
    if (event.type === 'user/message') {
      const match = matchMessage(event.data, event, delivery)
      if (match !== null) matches.push(match)
    } else if (event.type === 'agent/inbox/spliced') {
      for (const message of event.data?.inserted ?? []) {
        const match = matchMessage(message, event, delivery)
        if (match !== null) matches.push(match)
      }
    }
  }
  return matches
}

function matchMessage(message, event, delivery) {
  const source = message?.source
  if (source?.kind !== 'user' || source.rpcId !== delivery.requestId) return null
  const text = textFromContent(message.content)
  return {
    event,
    message,
    hash: text === null ? null : sha256(text),
    accepted: text === delivery.envelope,
  }
}

export function reconcileRequestHistory(history, delivery) {
  const matches = requestMatchesInEvents(history.events, delivery)
  const conflict = matches.find(match => !match.accepted)
  const accepted = matches.find(match => match.accepted)
  return {
    state: conflict !== undefined ? 'conflict'
      : accepted !== undefined ? 'accepted'
        : history.complete ? 'absent' : 'unknown',
    evidenceSeq: accepted?.event.seq ?? conflict?.event.seq ?? null,
    matches: matches.length,
    complete: history.complete,
    pages: history.pages,
    eventCount: history.eventCount,
  }
}

export async function scanRequest(reader, sessionId, delivery, signal) {
  const history = await reader.readBounded(sessionId, { signal })
  return { ...reconcileRequestHistory(history, delivery), history }
}

export function analyzeInitialModelHistory(history, snapshot) {
  if (!history.complete) return { kind: 'unknown', reason: 'Bounded durable history is incomplete' }
  const selections = history.events.filter(event => event.type === 'model/selection')
  const turns = history.events.filter(event => event.type === 'turn/start' || event.type === 'step/start')
  if (turns.length > 0) {
    return { kind: 'conflict', reason: `A pre-bootstrap turn/step exists at seq ${turns[0].seq}` }
  }
  if (selections.length > 0) {
    const first = selections[0]
    if (!sameSelection(first.data, snapshot)) {
      return { kind: 'conflict', reason: `First durable model selection at seq ${first.seq} is not the lead snapshot` }
    }
    return { kind: 'applied', evidenceSeq: first.seq, laterSelections: selections.length - 1 }
  }
  const headers = history.events.filter(event => event.type === 'request/header')
  if (headers.length > 0) {
    return { kind: 'conflict', reason: `A model request exists at seq ${headers[0].seq} without the initial model selection` }
  }
  return { kind: 'empty' }
}

/** Synchronous final fence. No await or asynchronous call may be inserted here. */
export function selectInitialModelWithLiveFence(agent, snapshot, modelSelectionHandle, agents) {
  const live = modelSelectionHandle.stateOf(agent.session)
  const boundary = agents.turnBoundaryOf(agent.session)
  const empty = live.pending === null && live.lastUsed === null
    && boundary.lastTurn === 0
    && boundary.openTurnStartSeq === null
    && boundary.lastStepStartSeq === null
    && boundary.lastStepBoundary === null
  if (!empty) return { selected: false, live, boundary }
  agent.model.select(snapshot)
  return { selected: true, live, boundary }
}

export function hasAckSendToolResult(history, ack) {
  if (!history.complete || typeof ack?.messageId !== 'string' || typeof ack?.requestId !== 'string') return false
  const sendCalls = new Map()
  for (const event of history.events) {
    if (event.type !== 'tool/call' || event.data?.name !== 'research_orchestration_send') continue
    const callId = event.data?.callId
    if (typeof callId !== 'string' || callId.length === 0) continue
    let args
    try { args = JSON.parse(event.data.arguments) } catch { continue }
    if (!isPlainObject(args)) continue
    const originalAck = args.kind === 'ack' && args.inReplyTo === ack.inReplyTo
    // A messageId retry is immutable: it cannot restate or alter any send field.
    const immutableRetry = args.messageId === ack.messageId
      && Object.keys(args).every(key => key === 'messageId')
    if (originalAck || immutableRetry) {
      if (sendCalls.has(callId)) return false
      sendCalls.set(callId, event.seq)
    }
  }
  for (const event of history.events) {
    if (event.type !== 'tool/result') continue
    if (event.data !== null && typeof event.data === 'object' && Object.hasOwn(event.data, 'error')) continue
    const message = event.data?.message
    if (message?.isError === true) continue
    const callId = message?.toolCallId ?? message?.source?.callId
    const sourceCallId = message?.source?.callId
    if (typeof callId !== 'string' || !sendCalls.has(callId)) continue
    if (sourceCallId !== undefined && sourceCallId !== callId) continue
    const callSeq = sendCalls.get(callId)
    if (!Number.isSafeInteger(event.seq) || !Number.isSafeInteger(callSeq) || event.seq <= callSeq) continue
    if (!Array.isArray(message?.content)) continue
    const textParts = message.content.filter(part => part?.type === 'text')
    if (textParts.length !== 1 || typeof textParts[0].text !== 'string') continue
    let result
    try { result = JSON.parse(textParts[0].text) } catch { continue }
    if (!isPlainObject(result) || result.messageId !== ack.messageId
      || result.requestId !== ack.requestId || result.deliveryState !== 'accepted') continue
    return true
  }
  return false
}

function isPlainObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
