import { ResearchOrchestrator } from '../../lib/orchestrator.js'
import { RunStore } from '../../lib/store.js'
import { sha256 } from '../../lib/util.js'

export const LEAD_ID = 'session-lead'
export const M = Object.freeze({ provider: 'provider-m', model: 'model-m', reasoningEffort: 'high' })
export const N = Object.freeze({ provider: 'provider-n', model: 'model-n', reasoningEffort: 'low' })
export const COMMIT = 'a'.repeat(40)

export function gateInput(overrides = {}) {
  return {
    decision: 'GO_SMOKE',
    commitSha: COMMIT,
    scope: 'npm test -- smoke',
    summary: 'Smoke scope is evidence-backed.',
    evidence: ['review evidence'],
    q1: 'q1', q2: 'q2', q3: 'q3', q4: 'q4',
    ...overrides,
  }
}

export class FakeStorageDomain {
  constructor() {
    this.records = new Map()
    this.owner = null
    this.openCount = 0
    this.closeCount = 0
    this.beforeTransform = null
    this.failure = null
  }

  get(name) {
    return this.owner?.name === name ? this.owner : undefined
  }

  async open(spec) {
    if (this.owner !== null) {
      const error = new Error('already-open')
      error.code = 'already-open'
      throw error
    }
    this.openCount += 1
    const backend = this
    const table = {
      get(key) { return backend.records.get(key) },
      entries() { return backend.records.entries() },
      async put(key, value) {
        if (backend.failure?.operation === 'put') backend.failure.throw()
        backend.records.set(key, structuredClone(value))
      },
      async update(key, transform) {
        if (!backend.records.has(key)) {
          const error = new Error('missing-key')
          error.code = 'missing-key'
          throw error
        }
        if (backend.beforeTransform !== null) await backend.beforeTransform(key)
        const next = transform(structuredClone(backend.records.get(key)))
        if (backend.failure?.operation === 'update') backend.failure.throw()
        backend.records.set(key, structuredClone(next))
        return structuredClone(next)
      },
    }
    this.owner = {
      name: spec.name,
      table(name) {
        if (name !== 'runs') throw new Error('unknown table')
        return table
      },
      async close() {
        backend.closeCount += 1
        backend.owner = null
      },
    }
    return this.owner
  }
}

export class FakeWorkspace {
  constructor(id, path, sessionIds = []) {
    this.id = id
    this.path = path
    this.sessionIds = [...sessionIds]
    this.attachCalls = []
    this.attachHook = null
  }

  async attachSession(sessionId) {
    this.attachCalls.push(sessionId)
    if (this.attachHook !== null) await this.attachHook(this, sessionId)
    if (!this.sessionIds.includes(sessionId)) this.sessionIds.push(sessionId)
  }
}

export class FakeWorkspaceRegistry {
  constructor(workspaces = []) {
    this.workspaces = workspaces
  }

  list() { return [...this.workspaces] }
  get(id) { return this.workspaces.find(workspace => workspace.id === id) }
}

let eventTime = 1
export class FakeSession {
  constructor(id, { cwd = '/work', agentPreset = 'preset-m', origin, parentSession, isSeeded = false, currentPreset } = {}) {
    this.id = id
    this.header = {
      version: 4,
      id,
      createdAt: 1,
      cwd,
      isSeeded,
      agentPreset,
      ...(origin === undefined ? {} : { origin }),
      ...(parentSession === undefined ? {} : { parentSession }),
    }
    this.currentPreset = currentPreset ?? agentPreset
    this.events = []
    this.seq = 0
    this.agent = null
    this.projection = null
    this.projectionWatermark = -1
    this.cold = false
  }

  append(type, data) {
    const event = { type, seq: this.seq, time: eventTime++, data: structuredClone(data) }
    this.events.push(event)
    this.seq += 1
    this.projection = null
    return event
  }

  summary() {
    return {
      sessionId: this.id,
      updatedAt: this.seq,
      running: false,
      blank: this.events.length === 0,
      cwd: this.header.cwd,
      ...(this.header.origin === undefined ? {} : { origin: this.header.origin }),
      ...(this.header.parentSession === undefined ? {} : { parentSessionId: this.header.parentSession }),
    }
  }
}

export class FakeAgent {
  constructor(session, selection = M) {
    this.id = session.id
    this.session = session
    session.agent = this
    this.options = { ...selection }
    this.selectCalls = []
    this.model = {
      current: () => ({ ...selection }),
      select: next => {
        this.selectCalls.push(structuredClone(next))
        session.append('model/selection', next)
      },
    }
  }
}

export class FakeProjectionHandle {
  constructor() {
    this.stateOfCalls = 0
    this.disposed = false
  }

  stateOf(session) {
    this.stateOfCalls += 1
    if (session.projection === null || session.projectionWatermark < session.seq - 1) {
      let pending = null
      let lastUsed = null
      for (const event of session.events) {
        if (event.type === 'model/selection') pending = structuredClone(event.data)
        if (event.type === 'request/header') {
          lastUsed = structuredClone(event.data.header.config)
          if (JSON.stringify(pending) === JSON.stringify(lastUsed)) pending = null
        }
      }
      session.projection = { pending, lastUsed }
      session.projectionWatermark = session.seq - 1
    }
    return structuredClone(session.projection)
  }

  async dispose() { this.disposed = true }
}

export class FakeAgents {
  constructor() {
    this.turnBoundaryCalls = 0
  }

  turnBoundaryOf(session) {
    this.turnBoundaryCalls += 1
    let lastTurn = 0
    let openTurnStartSeq = null
    let lastStepStartSeq = null
    let lastStepBoundary = null
    for (const event of session.events) {
      if (event.type === 'turn/start') {
        lastTurn = event.data.turn
        openTurnStartSeq = event.seq
      } else if (event.type === 'turn/end') {
        openTurnStartSeq = null
      } else if (event.type === 'step/start') {
        lastStepStartSeq = event.seq
        lastStepBoundary = { kind: 'start', seq: event.seq }
      } else if (event.type === 'step/end') {
        lastStepBoundary = { kind: 'end', seq: event.seq }
      }
    }
    return { lastTurn, openTurnStartSeq, lastStepStartSeq, lastStepBoundary }
  }
}

export class FakeSessionController {
  constructor(workspaceRegistry) {
    this.workspaceRegistry = workspaceRegistry
    this.sessions = new Map()
    this.createCalls = []
    this.renameCalls = []
    this.operations = []
    this.promptCalls = []
    this.eventsCalls = []
    this.createHook = null
    this.renameHook = null
    this.promptHook = null
    this.eventsHook = null
    this.resolveHook = null
    this.createdIds = []
  }

  add(session, selection = M) {
    this.sessions.set(session.id, session)
    return new FakeAgent(session, selection)
  }

  async create(request) {
    this.operations.push({ op: 'create', sessionId: request.sessionId })
    this.createCalls.push(structuredClone(request))
    this.createdIds.push(request.sessionId)
    if (this.createHook !== null) {
      const early = await this.createHook({ phase: 'before', request, controller: this })
      if (early !== undefined) return early
    }
    const session = new FakeSession(request.sessionId, {
      cwd: request.cwd ?? this.workspaceRegistry.get(request.workspaceId)?.path,
      agentPreset: request.agentPreset,
    })
    const agent = this.add(session, M)
    if (request.workspaceId !== undefined) {
      await this.workspaceRegistry.get(request.workspaceId).attachSession(session.id)
    }
    const result = { sessionId: session.id, agentPreset: request.agentPreset }
    if (this.createHook !== null) {
      const override = await this.createHook({ phase: 'after', request, session, agent, controller: this, result })
      if (override !== undefined) return override
    }
    return result
  }

  async rename(request) {
    this.operations.push({ op: 'rename', sessionId: request.sessionId, title: request.title })
    this.renameCalls.push(structuredClone(request))
    const session = this.sessions.get(request.sessionId)
    if (session === undefined) throw notFound(request.sessionId)
    session.append('session/title', { title: request.title })
    if (this.renameHook !== null) await this.renameHook({ request, session })
    return { title: request.title, seq: session.seq - 1 }
  }

  async resolveAgent(sessionId) {
    if (this.resolveHook !== null) await this.resolveHook(sessionId)
    const session = this.sessions.get(sessionId)
    if (session === undefined) return { error: notFound(sessionId) }
    if (session.agent === null) new FakeAgent(session, N)
    session.cold = false
    return { agent: session.agent }
  }

  async list() {
    return { items: [...this.sessions.values()].map(session => session.summary()) }
  }

  follow(request) {
    const session = this.sessions.get(request.address.sessionId)
    if (session === undefined) throw notFound(request.address.sessionId)
    return (async function * opening() {
      yield {
        type: 'snapshot',
        header: session.header,
        cursor: session.seq - 1,
        records: session.events.map(event => ({ type: 'event', event })),
        hasMore: false,
        projections: { asOfSeq: session.seq - 1, values: {} },
      }
    })()
  }

  async events(request) {
    this.eventsCalls.push(structuredClone(request))
    const session = this.sessions.get(request.address.sessionId)
    if (session === undefined) throw notFound(request.address.sessionId)
    const cut = request.throughSeq ?? session.seq - 1
    const snapshot = session.events.filter(event => event.seq <= cut)
    if (this.eventsHook !== null) {
      await this.eventsHook({ request, session, cut, snapshot })
    }
    const eligible = snapshot.filter(event => request.beforeSeq === undefined || event.seq < request.beforeSeq)
    const size = request.maxMessages ?? 100
    const page = eligible.slice(Math.max(0, eligible.length - size))
    return {
      cursor: cut,
      records: page.map(event => ({ type: 'event', event })),
      hasMore: eligible.length > page.length,
    }
  }

  async prompt(request) {
    this.promptCalls.push(structuredClone(request))
    const session = this.sessions.get(request.sessionId)
    if (session === undefined) throw notFound(request.sessionId)
    if (this.promptHook !== null) await this.promptHook({ phase: 'before', request, session })
    const duplicate = session.events.some(event => requestMatchesEvent(event, request.requestId))
    if (!duplicate) {
      session.append('agent/inbox/spliced', {
        inserted: [{
          id: `inbox-${request.requestId}`,
          content: structuredClone(request.content),
          source: { kind: 'user', rpcId: request.requestId },
        }],
        removed: [],
        target: request.mode === 'steer' ? 'next-step' : 'next-turn',
      })
    }
    if (this.promptHook !== null) await this.promptHook({ phase: 'after', request, session, duplicate })
    return { accepted: true }
  }
}

function requestMatchesEvent(event, requestId) {
  if (event.type === 'user/message') return event.data.source?.rpcId === requestId
  if (event.type === 'agent/inbox/spliced') return event.data.inserted.some(message => message.source?.rpcId === requestId)
  return false
}

function notFound(sessionId) {
  const error = new Error(`Session ${sessionId} not found`)
  error.code = 'session/not-found'
  return error
}

export async function createHarness({ workspaces = [], leadOptions = {}, selection = M } = {}) {
  const workspaceRegistry = new FakeWorkspaceRegistry(workspaces)
  const sessionController = new FakeSessionController(workspaceRegistry)
  const leadSession = new FakeSession(LEAD_ID, leadOptions)
  const leadAgent = sessionController.add(leadSession, selection)
  const storageDomain = new FakeStorageDomain()
  const store = new RunStore(storageDomain, { name: 'test-research', version: 1 })
  await store.open()
  const modelSelectionHandle = new FakeProjectionHandle()
  const agents = new FakeAgents()
  let tick = 100
  let runCounter = 0
  let sessionCounter = 0
  let messageCounter = 0
  let gateCounter = 0
  const orchestrator = new ResearchOrchestrator({
    store,
    sessionController,
    workspaceRegistry,
    agentPresets: { presetForSession: session => session.currentPreset },
    agents,
    modelSelectionHandle,
    clock: () => ++tick * 1000,
    realpath: async path => path,
    ids: {
      run: () => `run-${++runCounter}`,
      session: () => `session-planned-${++sessionCounter}`,
      message: () => `msg-${++messageCounter}`,
      gate: () => `gate-${++gateCounter}`,
    },
    historyBudget: { maxPages: 24, maxEvents: 4096, pageSize: 100 },
  })
  return {
    orchestrator,
    store,
    storageDomain,
    sessionController,
    workspaceRegistry,
    leadAgent,
    leadSession,
    modelSelectionHandle,
    agents,
    exec(session = leadSession) {
      if (session.agent === null) new FakeAgent(session, M)
      return { agent: session.agent, signal: new AbortController().signal }
    },
    async run() {
      return (await store.list())[0]
    },
  }
}

export async function startActive(harness) {
  const result = await harness.orchestrator.start({}, harness.exec())
  if (result.status !== 'active') throw new Error(`start did not become active: ${JSON.stringify(result)}`)
  return result
}

export async function signGate(harness, overrides = {}) {
  const run = await harness.run()
  return harness.orchestrator.gate(gateInput(overrides), harness.exec(harness.sessionController.sessions.get(run.roles.reviewer.sessionId)))
}

export async function forwardGate(harness, gateId) {
  return harness.orchestrator.send({ kind: 'gate_forward', to: 'gpu', gateId }, harness.exec())
}

export function addAckToolResult(session, ack) {
  const callId = `call-${ack.messageId}`
  session.append('tool/call', {
    turn: 1,
    step: 1,
    callId,
    name: 'research_orchestration_send',
    arguments: JSON.stringify({ kind: 'ack', to: 'lead', inReplyTo: ack.inReplyTo, text: '收到' }),
  })
  session.append('tool/result', {
    turn: 1,
    step: 1,
    message: {
      role: 'tool',
      toolCallId: callId,
      source: { kind: 'tool', callId },
      content: [{ type: 'text', text: JSON.stringify({ messageId: ack.messageId, requestId: ack.requestId, deliveryState: 'accepted' }) }],
    },
  })
}

export function envelopeHash(delivery) {
  return sha256(delivery.envelope)
}
