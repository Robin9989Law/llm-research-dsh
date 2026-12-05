import { realpath as nodeRealpath } from 'node:fs/promises'
import { basename } from 'node:path'
import {
  ACTIVE_RUN_STATES,
  KeyedMutex,
  ROLES,
  assertRole,
  boundedText,
  clone,
  codePointLength,
  newGateId,
  newMessageId,
  newRunId,
  newSessionId,
  nowIso,
  sameSelection,
  takeBounded,
  truncateCodePoints,
} from './util.js'
import { errorCode, errorMessage } from './errors.js'
import { createDelivery, gatePayloadHash, sessionForRole, validateServiceCombination } from './envelope.js'
import {
  appendWithCapacity,
  assertForwardable,
  assertGateCapacity,
  assertGateMatches,
  gateById,
  isCurrentExecutableGate,
  isExecutableDecision,
  latestGate,
  normalizeGateInput,
  supersedeOldForwards,
} from './gates.js'
import {
  HistoryReader,
  analyzeInitialModelHistory,
  hasAckSendToolResult,
  reconcileRequestHistory,
  scanRequest,
  selectInitialModelWithLiveFence,
} from './history.js'
import { gpuBootstrap, reviewerBootstrap, LEAD_TOOL_DISCOVERY, rolePrompt } from './prompts.js'
import { OrchestrationError, fail } from './errors.js'

const ROLE_STAGES = [
  'planned', 'created', 'attached', 'model-applied', 'renamed', 'bootstrap-pending', 'bootstrap-accepted',
]
const SEND_KINDS = ['message', 'review_request', 'handoff', 'ack', 'gate_forward']
const SESSION_TITLE_MAX = 120
const SESSION_PROJECT_MAX = 48

function sessionTitle(role, run) {
  const rawProject = basename(run.cwd) || 'project'
  const project = [...rawProject
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()]
    .slice(0, SESSION_PROJECT_MAX)
    .join('') || 'project'
  return `${role} · ${project}`.slice(0, SESSION_TITLE_MAX)
}

export class ResearchOrchestrator {
  #roleCacheRuns
  #roleCache
  #roleCacheReady
  #roleCacheGeneration

  constructor({
    store,
    sessionController,
    workspaceRegistry,
    agentPresets,
    agents,
    modelSelectionHandle,
    clock = () => Date.now(),
    realpath = nodeRealpath,
    ids = {},
    historyBudget,
  }) {
    this.store = store
    this.sessionController = sessionController
    this.workspaceRegistry = workspaceRegistry
    this.agentPresets = agentPresets
    this.agents = agents
    this.modelSelectionHandle = modelSelectionHandle
    this.clock = clock
    this.realpath = realpath
    this.ids = {
      run: ids.run ?? newRunId,
      session: ids.session ?? newSessionId,
      message: ids.message ?? newMessageId,
      gate: ids.gate ?? newGateId,
    }
    this.history = new HistoryReader(sessionController, historyBudget)
    this.leadMutex = new KeyedMutex()
    this.runMutex = new KeyedMutex()
    this.#roleCacheRuns = new Map()
    this.#roleCache = new Map()
    this.#roleCacheReady = false
    this.#roleCacheGeneration = 0
  }

  async initializeRoleCache() {
    const generation = ++this.#roleCacheGeneration
    let runs
    try {
      runs = await this.store.list()
    } catch (error) {
      this.#roleCacheReady = false
      this.#roleCache.clear()
      this.#roleCacheRuns.clear()
      throw error
    }
    if (generation === this.#roleCacheGeneration) {
      this.#roleCacheRuns = new Map(runs.map(run => [run.runId, this.#cacheEntry(run)]))
      this.#rebuildRoleCache()
      this.#roleCacheReady = true
    }
  }

  promptForAgent(scope) {
    if (!this.#roleCacheReady) return LEAD_TOOL_DISCOVERY
    const sessionId = scope?.session?.id ?? scope?.id
    if (typeof sessionId !== 'string' || sessionId.length === 0) return LEAD_TOOL_DISCOVERY
    const entry = this.#roleCache.get(sessionId)
    if (entry === undefined || entry === null) return LEAD_TOOL_DISCOVERY
    return `${LEAD_TOOL_DISCOVERY}\n\n${rolePrompt(entry.role, entry.runId, entry.status)}`
  }

  roleForSessionId(sessionId) {
    if (!this.#roleCacheReady || typeof sessionId !== 'string') return null
    return this.#roleCache.get(sessionId)?.role ?? null
  }

  roleForAgent(agent) {
    return this.roleForSessionId(agent?.session?.id ?? agent?.id)
  }

  #publishRoleCacheRun(run) {
    this.#roleCacheGeneration += 1
    this.#roleCacheRuns.set(run.runId, this.#cacheEntry(run))
    this.#rebuildRoleCache()
    this.#roleCacheReady = true
  }

  #cacheEntry(run) {
    return {
      runId: run.runId,
      leadSessionId: run.leadSessionId,
      roles: {
        reviewer: { sessionId: run.roles.reviewer.sessionId },
        gpu: { sessionId: run.roles.gpu.sessionId },
      },
      status: run.status,
      updatedAt: run.updatedAt,
    }
  }

  #rebuildRoleCache() {
    const memberships = new Map()
    for (const run of this.#roleCacheRuns.values()) {
      for (const [role, sessionId] of [
        ['coordinator', run.leadSessionId],
        ['reviewer', run.roles.reviewer.sessionId],
        ['gpu', run.roles.gpu.sessionId],
      ]) {
        const list = memberships.get(sessionId) ?? []
        list.push({ role, runId: run.runId, status: run.status, updatedAt: run.updatedAt })
        memberships.set(sessionId, list)
      }
    }
    this.#roleCache.clear()
    for (const [sessionId, entries] of memberships) {
      const live = entries.filter(entry => ACTIVE_RUN_STATES.includes(entry.status))
      if (live.length > 1) {
        this.#roleCache.set(sessionId, null)
      } else if (live.length === 1) {
        this.#roleCache.set(sessionId, live[0])
      } else {
        const closed = entries.filter(entry => entry.status === 'closed')
          .sort((left, right) => right.updatedAt.localeCompare(left.updatedAt))
        this.#roleCache.set(sessionId, closed[0] ?? null)
      }
    }
  }

  now() {
    return nowIso(this.clock)
  }

  async start(args, exec) {
    const result = await this.#start(args, exec)
    await this.#refreshRoleCacheBestEffort()
    return result
  }

  async #refreshRoleCacheBestEffort() {
    try {
      await this.initializeRoleCache()
    } catch {
      // The durable mutation already committed. Keep the operation result and
      // fail closed for prompt identity until a later status/recover rebuilds.
      this.#roleCacheReady = false
      this.#roleCache.clear()
      this.#roleCacheRuns.clear()
    }
  }

  async #start(_args, exec) {
    const lead = this.#liveOrdinaryAgent(exec, true)
    return this.leadMutex.run(lead.session.id, async () => {
      const runs = await this.store.list()
      const activeMemberships = this.#membershipsFor(runs, lead.session.id, false)
      const leadRuns = activeMemberships.filter(item => item.role === 'lead')
      if (leadRuns.length > 1) fail('mapping-conflict', 'This lead has multiple active runs')
      const foreign = activeMemberships.find(item => item.role !== 'lead')
      if (foreign !== undefined) fail('mapping-conflict', 'A reviewer/gpu Session cannot become lead of another active run')
      if (leadRuns.length === 1) {
        const run = leadRuns[0].run
        if (run.status === 'active') return this.#statusView(run)
        return this.#resumeStartWithinLeadLock(run.runId, lead)
      }

      // The complete model/preset snapshot is validated before run intent or any Session side effect.
      const snapshot = this.#readLeadSnapshot(lead)
      const cwd = await this.#canonicalCwd(lead.session.header.cwd)
      const workspace = await this.#workspaceForLead(lead.session.id, cwd)
      const timestamp = this.now()
      const run = {
        version: 1,
        runId: this.ids.run(),
        status: 'starting',
        leadSessionId: lead.session.id,
        cwd,
        workspaceId: workspace?.id ?? null,
        agentPreset: snapshot.agentPreset,
        modelSnapshot: snapshot.model,
        roles: {
          reviewer: this.#plannedRole(this.ids.session()),
          gpu: this.#plannedRole(this.ids.session()),
        },
        revision: 0,
        gates: [],
        deliveries: [],
        createdAt: timestamp,
        updatedAt: timestamp,
        closedAt: null,
        degradedReason: null,
      }
      await this.store.put(run.runId, run)
      this.#publishRoleCacheRun(run)
      return this.#resumeStartWithinLeadLock(run.runId, lead)
    })
  }

  async send(args, exec) {
    const caller = await this.#callerFromExec(exec)
    this.#assertCallerRun(caller.run, caller.role)
    return this.runMutex.run(caller.run.runId, async () => {
      if (args.messageId !== undefined) {
        for (const key of ['kind', 'to', 'text', 'gateId', 'inReplyTo']) {
          if (args[key] !== undefined) fail('retry-immutable', 'A messageId retry cannot modify kind/to/text/gateId/inReplyTo')
        }
        const run = await this.#requireRun(caller.run.runId)
        const delivery = this.#delivery(run, args.messageId)
        if (delivery.fromRole !== caller.role) fail('forbidden', 'A caller may retry only its own outgoing delivery')
        return this.#deliverExistingWithinRunLock(run.runId, delivery.messageId, {
          reconcileFirst: true,
          signal: exec.signal,
        })
      }

      const kind = args.kind
      if (!SEND_KINDS.includes(kind)) fail('invalid-kind', 'send supports message/review_request/handoff/ack/gate_forward')
      const toRole = assertRole(args.to)
      if (kind === 'gate_forward' && args.text !== undefined) {
        fail('invalid-text', 'gate_forward text is generated from the durable gate; do not supply text')
      }
      const text = kind === 'gate_forward' ? null : boundedText(args.text, 'text')
      const messageId = this.ids.message()
      const timestamp = this.now()
      const persisted = await this.store.update(caller.run.runId, run => {
        this.#assertSendAdmission(run, caller.role, kind, args.inReplyTo ?? null)
        validateServiceCombination({
          kind,
          fromRole: caller.role,
          toRole,
          gateId: args.gateId ?? null,
          inReplyTo: args.inReplyTo ?? null,
        })
        let gate = null
        if (kind === 'gate_forward') {
          gate = assertForwardable(run, args.gateId)
        }
        if (kind === 'ack') this.#assertAckTarget(run, caller.role, args.inReplyTo)
        const generatedText = kind === 'gate_forward'
          ? `Lead forwards durable ${gate.decision} gate ${gate.gateId} at revision ${gate.revision}; GPU must verify messageId/gateId/commit/scope before any experiment.`
          : text
        const delivery = createDelivery(run, {
          messageId,
          fromRole: caller.role,
          toRole,
          kind,
          text: generatedText,
          gate,
          gateId: gate?.gateId ?? null,
          revision: gate?.revision ?? null,
          inReplyTo: args.inReplyTo ?? null,
          createdAt: timestamp,
        })
        appendWithCapacity(run, [delivery])
        if (kind === 'ack' && args.inReplyTo === run.roles[caller.role]?.bootstrapMessageId) {
          run.roles[caller.role].ackMessageId = messageId
        }
        run.updatedAt = timestamp
        return run
      })
      return this.#deliverExistingWithinRunLock(persisted.runId, messageId, {
        reconcileFirst: false,
        signal: exec.signal,
      })
    })
  }

  async gate(args, exec) {
    const caller = await this.#callerFromExec(exec)
    if (caller.role !== 'reviewer') fail('forbidden', 'Only reviewer can sign a gate')
    const normalized = normalizeGateInput(args)
    const gateId = args.gateId ?? this.ids.gate()
    boundedText(gateId, 'gateId', { max: 256 })
    const inputHash = gatePayloadHash(normalized)
    return this.runMutex.run(caller.run.runId, async () => {
      let run = await this.#requireRun(caller.run.runId)
      let gate = gateById(run, gateId)
      let notificationIds
      if (gate !== null) {
        assertGateMatches(gate, inputHash)
        notificationIds = run.deliveries
          .filter(delivery => delivery.gateId === gateId && ['gate_decision', 'revocation'].includes(delivery.kind))
          .map(delivery => delivery.messageId)
      } else {
        const timestamp = this.now()
        const previous = latestGate(run)
        run = await this.store.update(run.runId, current => {
          if (current.status !== 'active') fail('run-not-active', `New gates require an active run (current: ${current.status})`)
          assertGateCapacity(current, normalized.decision)
          const revision = current.revision + 1
          gate = {
            ...normalized,
            gateId,
            revision,
            payloadHash: inputHash,
            createdAt: timestamp,
          }
          current.revision = revision
          current.gates.push(gate)
          supersedeOldForwards(current, timestamp)
          const decision = createDelivery(current, {
            messageId: this.ids.message(),
            fromRole: 'reviewer',
            toRole: 'lead',
            kind: 'gate_decision',
            text: `Reviewer signed ${gate.decision} at revision ${revision}: ${truncateCodePoints(gate.summary, 2_000)}`,
            gate,
            gateId,
            revision,
            createdAt: timestamp,
          })
          const additions = [decision]
          if (isExecutableDecision(previous?.decision) || normalized.decision === 'STOP & FIX'
            || normalized.decision === 'HOLD') {
            additions.push(createDelivery(current, {
              messageId: this.ids.message(),
              fromRole: 'reviewer',
              toRole: 'gpu',
              kind: 'revocation',
              text: `Revision ${revision} (${normalized.decision}) supersedes earlier execution authorization${previous === null ? '' : ` from revision ${previous.revision}`}. This is not proof that remote execution stopped.`,
              gate,
              gateId,
              revision,
              mode: 'steer',
              createdAt: timestamp,
            }))
          }
          appendWithCapacity(current, additions, { closeout: normalized.decision === 'GO_CLOSEOUT' })
          notificationIds = additions.map(delivery => delivery.messageId)
          if (normalized.decision === 'GO_CLOSEOUT') {
            current.status = 'closed'
            current.closedAt = timestamp
          }
          current.updatedAt = timestamp
          return current
        })
      }
      this.#publishRoleCacheRun(run)
      const deliveries = []
      for (const messageId of notificationIds) {
        deliveries.push(await this.#deliverExistingWithinRunLock(run.runId, messageId, {
          reconcileFirst: true,
          signal: exec.signal,
        }))
      }
      return {
        gatePersisted: true,
        runId: run.runId,
        runState: (await this.#requireRun(run.runId)).status,
        gateId,
        revision: gate.revision,
        payloadHash: gate.payloadHash,
        deliveries: deliveries.map(deliverySummary),
      }
    })
  }

  async verify(args, exec) {
    const caller = await this.#callerFromExec(exec)
    if (caller.role !== 'gpu') fail('forbidden', 'Only gpu can verify GPU execution authorization')
    const messageId = boundedText(args.messageId, 'messageId', { max: 256 })
    const gateId = boundedText(args.gateId, 'gateId', { max: 256 })
    const commitSha = boundedText(args.commitSha, 'commitSha', { max: 64 })
    const scope = boundedText(args.scope, 'scope')
    return this.runMutex.run(caller.run.runId, async () => {
      let run = await this.#requireRun(caller.run.runId)
      let basic = this.#verifyDurable(run, caller, { messageId, gateId, commitSha, scope })
      if (basic.result !== 'valid') return basic
      const delivery = this.#delivery(run, messageId)
      const scanned = await scanRequest(this.history, delivery.toSessionId, delivery, exec.signal)
      if (scanned.state === 'unknown') {
        return verifyResult('unknown', 'Bounded target history has not excluded or confirmed requestId+envelope hash', run, delivery)
      }
      if (scanned.state !== 'accepted') {
        if (scanned.state === 'conflict') await this.#degrade(run.runId, 'requestId exists with a different envelope hash')
        return verifyResult('invalid', scanned.state === 'conflict'
          ? 'Target requestId has a different envelope hash'
          : 'Accepted outbox has no matching target requestId+envelope hash in bounded complete history', run, delivery)
      }
      // Recheck all authorization facts after history I/O while still holding the per-run authorization lock.
      run = await this.#requireRun(run.runId)
      basic = this.#verifyDurable(run, caller, { messageId, gateId, commitSha, scope })
      return basic.result === 'valid'
        ? { ...basic, requestId: delivery.requestId, envelopeHash: delivery.envelopeHash, evidenceSeq: scanned.evidenceSeq }
        : basic
    })
  }

  async recover(args, exec) {
    const result = await this.#recover(args, exec)
    await this.#refreshRoleCacheBestEffort()
    return result
  }

  async #recover(_args, exec) {
    const caller = await this.#callerFromExec(exec)
    const operation = async () => {
      if (caller.role === 'lead' && ['starting', 'degraded'].includes(caller.run.status)) {
        const lead = this.#liveOrdinaryAgent(exec, true)
        await this.#resumeStartWithinLeadLock(caller.run.runId, lead)
      }
      const current = await this.#requireRun(caller.run.runId)
      const candidates = current.deliveries.filter(delivery => {
        if (delivery.deliveryState === 'accepted' || delivery.deliveryState === 'superseded') return false
        return caller.role === 'lead' || delivery.fromRole === caller.role
      })
      const reconciliations = []
      for (const delivery of candidates) {
        reconciliations.push(await this.runMutex.run(current.runId, () => this.#deliverExistingWithinRunLock(
          current.runId,
          delivery.messageId,
          { reconcileFirst: true, signal: exec.signal },
        )))
      }
      const ready = []
      for (const role of ['reviewer', 'gpu']) {
        if (caller.role !== 'lead' && caller.role !== role) continue
        ready.push(await this.#reconcileReady(current.runId, role, exec.signal))
      }
      return {
        ...this.#statusView(await this.#requireRun(current.runId)),
        reconciliations: reconciliations.map(deliverySummary),
        ready,
      }
    }
    return caller.role === 'lead'
      ? this.leadMutex.run(caller.run.leadSessionId, operation)
      : operation()
  }

  async status(args, exec) {
    const result = await this.#status(args, exec)
    await this.#refreshRoleCacheBestEffort()
    return result
  }

  async #status(args, exec) {
    const caller = await this.#callerFromExec(exec)
    const run = await this.#requireRun(caller.run.runId)
    return this.#statusView(run, args)
  }

  #liveOrdinaryAgent(exec, requireCwd) {
    const agent = exec?.agent
    const session = agent?.session
    const sessionId = session?.id
    if (typeof sessionId !== 'string' || sessionId.length === 0) {
      fail('agent-required', 'Orchestration tools require an agent-bound ordinary top-level Session')
    }
    const header = session.header ?? {}
    if (header.origin === 'subagent' || header.parentSession !== undefined || header.isSeeded === true) {
      fail('top-level-required', 'Subagent, fork-seeded, and parented Sessions cannot use orchestration tools')
    }
    if (requireCwd && (typeof header.cwd !== 'string' || header.cwd.trim().length === 0)) {
      fail('cwd-required', 'The lead Session must have a cwd')
    }
    return agent
  }

  async #callerFromExec(exec) {
    const agent = this.#liveOrdinaryAgent(exec, false)
    const runs = await this.store.list()
    const active = this.#membershipsFor(runs, agent.session.id, false)
    if (active.length > 1) fail('mapping-conflict', 'This Session has conflicting active run/role mappings')
    if (active.length === 1) return active[0]
    const closed = this.#membershipsFor(runs, agent.session.id, true)
      .filter(item => item.run.status === 'closed')
      .sort((left, right) => right.run.updatedAt.localeCompare(left.run.updatedAt))
    if (closed.length === 0) fail('unknown-session', 'This Session has no durable orchestration role mapping')
    return closed[0]
  }

  #membershipsFor(runs, sessionId, includeClosed) {
    const memberships = []
    for (const run of runs) {
      if (!includeClosed && !ACTIVE_RUN_STATES.includes(run.status)) continue
      const roles = ROLES.filter(role => sessionForRole(run, role) === sessionId)
      for (const role of roles) memberships.push({ run, role })
    }
    return memberships
  }

  #assertCallerRun(run, role) {
    if (!ROLES.includes(role) || sessionForRole(run, role) === undefined) fail('mapping-conflict', 'Invalid durable caller mapping')
  }

  #readLeadSnapshot(agent) {
    const current = agent.model?.current?.()
    if (typeof current?.provider !== 'string' || current.provider.trim().length === 0
      || typeof current.model !== 'string' || current.model.trim().length === 0) {
      fail('model-snapshot-invalid', 'Lead must have a complete provider/model snapshot before any start side effect')
    }
    if (current.reasoningEffort !== undefined
      && (typeof current.reasoningEffort !== 'string' || current.reasoningEffort.trim().length === 0)) {
      fail('model-snapshot-invalid', 'Lead reasoningEffort must be a non-empty string when present')
    }
    this.#assertSnapshotLength(current.provider, 'provider', 256)
    this.#assertSnapshotLength(current.model, 'model', 256)
    if (current.reasoningEffort !== undefined) {
      this.#assertSnapshotLength(current.reasoningEffort, 'reasoningEffort', 128)
    }
    const agentPreset = this.agentPresets.presetForSession(agent.session)
    if (typeof agentPreset !== 'string' || agentPreset.trim().length === 0) {
      fail('preset-required', 'preset-free lead is unsupported; select a non-null preset before start')
    }
    this.#assertSnapshotLength(agentPreset, 'preset', 512)
    return {
      agentPreset,
      model: {
        provider: current.provider,
        model: current.model,
        ...(current.reasoningEffort === undefined ? {} : { reasoningEffort: current.reasoningEffort }),
      },
    }
  }

  #assertSnapshotLength(value, name, max) {
    if (value.length > max) fail('model-snapshot-invalid', `Lead ${name} exceeds the durable schema limit of ${max}`)
  }

  async #canonicalCwd(cwd) {
    if (typeof cwd !== 'string' || cwd.length === 0) fail('cwd-required', 'A non-empty cwd is required')
    const canonical = await this.realpath(cwd)
    if (typeof canonical !== 'string' || canonical.length === 0 || canonical.length > 4096) {
      fail('cwd-invalid', 'Canonical cwd must be non-empty and at most 4096 characters')
    }
    return canonical
  }

  async #workspaceForLead(leadId, canonicalCwd) {
    const matches = this.workspaceRegistry.list().filter(workspace => workspace.sessionIds.includes(leadId))
    if (matches.length > 1) fail('workspace-conflict', `Lead is a direct member of ${matches.length} Workspaces`)
    if (matches.length === 0) return null
    const workspacePath = await this.realpath(matches[0].path)
    if (workspacePath !== canonicalCwd) {
      fail('workspace-conflict', `Workspace path ${workspacePath} does not match lead cwd ${canonicalCwd}`)
    }
    return matches[0]
  }

  #plannedRole(sessionId) {
    return {
      sessionId,
      actualSessionId: null,
      stage: 'planned',
      bootstrapMessageId: null,
      bootstrapAcceptedAt: null,
      ackMessageId: null,
      ackAcceptedAt: null,
      readyAt: null,
      modelAppliedAt: null,
      modelEvidenceSeq: null,
      presetEvidence: null,
      lastError: null,
    }
  }

  async #resumeStartWithinLeadLock(runId, lead) {
    let run = await this.#requireRun(runId)
    if (run.leadSessionId !== lead.session.id) fail('mapping-conflict', 'Stored run lead does not match caller')
    if (run.status === 'active' || run.status === 'closed') return this.#statusView(run)
    try {
      // The coordinator title is established before any reviewer/gpu Session is
      // created, so the project always opens with a stable role name.
      await this.sessionController.rename({
        sessionId: lead.session.id,
        title: sessionTitle('coordinator', run),
      })
    } catch (error) {
      await this.#degrade(runId, errorMessage(error))
      return {
        ...this.#statusView(await this.#requireRun(runId)),
        error: errorMessage(error),
      }
    }
    for (const role of ['reviewer', 'gpu']) {
      try {
        const outcome = await this.#ensureRole(runId, role, lead)
        if (outcome === 'pending') return this.#statusView(await this.#requireRun(runId))
      } catch (error) {
        await this.#degrade(runId, errorMessage(error), role)
        return {
          ...this.#statusView(await this.#requireRun(runId)),
          error: errorMessage(error),
        }
      }
    }
    try {
      run = await this.store.update(runId, current => {
        if (current.status === 'closed') return current
        // Final synchronous fence in the same atomic active transition. No I/O
        // may be inserted between these registry reads and the durable commit.
        this.#assertFinalRoleMemberships(current)
        current.status = 'active'
        current.degradedReason = null
        current.updatedAt = this.now()
        return current
      })
    } catch (error) {
      await this.#degrade(runId, errorMessage(error))
      return {
        ...this.#statusView(await this.#requireRun(runId)),
        error: errorMessage(error),
      }
    }
    return this.#statusView(run)
  }

  async #ensureRole(runId, roleName, lead) {
    let run = await this.#requireRun(runId)
    let role = run.roles[roleName]

    // Every recovery stage, including bootstrap-accepted, re-proves identity,
    // cwd, preset, direct Workspace membership and bounded history. Only a
    // genuinely absent planned Session may be created.
    const inspected = await this.history.inspectPlanned(role.sessionId)
    if (inspected.state === 'unknown') fail('session-existence-unknown', `Cannot determine whether ${roleName} exists: ${errorMessage(inspected.error)}`)
    if (inspected.state === 'absent' && role.stage !== 'planned') {
      fail('session-identity-unknown', `${roleName} Session disappeared after ${role.stage}; no replacement will be minted`)
    }
    if (role.stage === 'planned') {
      if (role.actualSessionId !== null) {
        fail('planned-id-conflict', 'A previous create returned a different id; automatic creation is permanently stopped for this role')
      }
      if (inspected.state === 'present') {
        await this.#validateExistingRole(run, roleName, inspected)
        await this.#advanceRole(runId, roleName, 'created')
      } else {
        const request = {
          sessionId: role.sessionId,
          agentPreset: run.agentPreset,
          ...(run.workspaceId === null ? { cwd: run.cwd } : { workspaceId: run.workspaceId }),
        }
        const created = await this.sessionController.create(request)
        if (created.sessionId !== role.sessionId) {
          await this.store.update(runId, current => {
            current.roles[roleName].actualSessionId = created.sessionId ?? null
            current.roles[roleName].lastError = `create returned ${created.sessionId} instead of planned ${role.sessionId}`
            current.updatedAt = this.now()
            return current
          })
          fail('planned-id-conflict', `create returned a different sessionId; actual ${created.sessionId} was recorded and no replacement will be minted`)
        }
        if (created.agentPreset !== run.agentPreset) {
          fail('preset-conflict', `create returned preset ${String(created.agentPreset)} instead of ${run.agentPreset}`)
        }
        await this.#advanceRole(runId, roleName, 'created')
      }
    } else {
      await this.#validateExistingRole(run, roleName, inspected)
    }

    run = await this.#requireRun(runId)
    role = run.roles[roleName]
    if (role.stage === 'created') {
      const inspected = await this.history.inspectPlanned(role.sessionId)
      if (inspected.state !== 'present') fail('session-identity-unknown', `Created ${roleName} cannot be read safely; no second create will be attempted`)
      await this.#validateExistingRole(run, roleName, inspected)
      if (run.workspaceId !== null) {
        const workspace = this.workspaceRegistry.get(run.workspaceId)
        if (workspace === undefined) fail('workspace-conflict', 'Target Workspace disappeared')
        if (!workspace.sessionIds.includes(role.sessionId)) {
          await workspace.attachSession(role.sessionId)
        }
        const attached = this.workspaceRegistry.get(run.workspaceId)
        if (attached === undefined || !attached.sessionIds.includes(role.sessionId)) {
          fail('workspace-attach-failed', 'Workspace attach did not establish direct membership')
        }
      }
      await this.#advanceRole(runId, roleName, 'attached')
    }

    run = await this.#requireRun(runId)
    role = run.roles[roleName]
    if (role.stage === 'attached') {
      await this.#ensureInitialModel(run, roleName)
      await this.#advanceRole(runId, roleName, 'model-applied')
    }

    run = await this.#requireRun(runId)
    role = run.roles[roleName]
    if (role.stage === 'model-applied') {
      await this.sessionController.rename({
        sessionId: role.sessionId,
        title: sessionTitle(roleName, run),
      })
      await this.#advanceRole(runId, roleName, 'renamed')
    }

    run = await this.#requireRun(runId)
    role = run.roles[roleName]
    if (role.stage === 'renamed') {
      const messageId = this.ids.message()
      const timestamp = this.now()
      await this.store.update(runId, current => {
        if (current.status !== 'starting' && current.status !== 'degraded') {
          fail('run-not-starting', 'Bootstrap can be created only while starting/recovering')
        }
        const target = current.roles[roleName]
        if (target.stage !== 'renamed' || target.bootstrapMessageId !== null) {
          fail('bootstrap-conflict', 'Bootstrap was already allocated or the role stage changed')
        }
        const text = roleName === 'reviewer'
          ? reviewerBootstrap({ runId, sessionId: target.sessionId, bootstrapMessageId: messageId })
          : gpuBootstrap({ runId, sessionId: target.sessionId, bootstrapMessageId: messageId })
        const delivery = createDelivery(current, {
          messageId,
          fromRole: 'lead',
          toRole: roleName,
          kind: 'handoff',
          text,
          createdAt: timestamp,
        })
        appendWithCapacity(current, [delivery])
        target.bootstrapMessageId = messageId
        target.stage = 'bootstrap-pending'
        current.updatedAt = timestamp
        return current
      })
    }

    role = (await this.#requireRun(runId)).roles[roleName]
    if (role.stage === 'bootstrap-pending') {
      const delivered = await this.runMutex.run(runId, () => this.#deliverExistingWithinRunLock(
        runId,
        role.bootstrapMessageId,
        { reconcileFirst: true },
      ))
      if (delivered.deliveryState !== 'accepted') return 'pending'
    }
    return 'done'
  }

  async #advanceRole(runId, roleName, expectedStage) {
    const expectedIndex = ROLE_STAGES.indexOf(expectedStage)
    await this.store.update(runId, current => {
      const role = current.roles[roleName]
      const currentIndex = ROLE_STAGES.indexOf(role.stage)
      if (currentIndex < expectedIndex - 1) fail('role-stage-conflict', `Cannot advance ${roleName} from ${role.stage} to ${expectedStage}`)
      if (currentIndex < expectedIndex) role.stage = expectedStage
      role.lastError = null
      current.updatedAt = this.now()
      return current
    })
  }

  #assertFinalRoleMemberships(run) {
    const workspaces = this.workspaceRegistry.list()
    for (const roleName of ['reviewer', 'gpu']) {
      const role = run.roles[roleName]
      if (role.stage !== 'bootstrap-accepted') {
        fail('role-stage-conflict', `Final active requires ${roleName} stage=bootstrap-accepted (current: ${role.stage})`)
      }
      const memberships = workspaces.filter(workspace => workspace.sessionIds.includes(role.sessionId))
      if (run.workspaceId === null) {
        if (memberships.length > 0) fail('workspace-conflict', `${roleName} has an unexpected direct Workspace before active`)
      } else {
        const target = this.workspaceRegistry.get(run.workspaceId)
        if (target === undefined || !target.sessionIds.includes(role.sessionId)) {
          fail('workspace-conflict', `${roleName} is not a direct member of target Workspace before active`)
        }
        if (memberships.some(workspace => workspace.id !== run.workspaceId)) {
          fail('workspace-conflict', `${roleName} has a Workspace outside the durable target before active`)
        }
      }
    }
  }

  async #validateExistingRole(run, roleName, inspected) {
    const role = run.roles[roleName]
    const header = inspected.opening.header
    if (header.id !== role.sessionId || header.origin === 'subagent'
      || header.parentSession !== undefined || header.isSeeded !== false) {
      fail('session-identity-conflict', `Planned ${roleName} is not an ordinary unseeded top-level Session`)
    }
    if (header.agentPreset !== run.agentPreset) {
      fail('preset-conflict', `Planned ${roleName} preset does not match the durable lead snapshot`)
    }
    const cwd = await this.#canonicalCwd(header.cwd)
    if (cwd !== run.cwd) fail('session-identity-conflict', `Planned ${roleName} cwd does not match lead`)
    const memberships = this.workspaceRegistry.list()
      .filter(workspace => workspace.sessionIds.includes(role.sessionId))
    if ((run.workspaceId === null && memberships.length > 0)
      || (run.workspaceId !== null && memberships.some(workspace => workspace.id !== run.workspaceId))) {
      fail('workspace-conflict', 'Planned-existing role has a direct Workspace membership outside the durable target')
    }
    if (run.workspaceId !== null) {
      const workspace = this.workspaceRegistry.get(run.workspaceId)
      if (workspace === undefined) fail('workspace-conflict', 'Target Workspace disappeared')
      if ((await this.realpath(workspace.path)) !== run.cwd) fail('workspace-conflict', 'Target Workspace path changed')
      if (ROLE_STAGES.indexOf(role.stage) >= ROLE_STAGES.indexOf('attached')
        && !workspace.sessionIds.includes(role.sessionId)) {
        fail('workspace-conflict', `${roleName} is not a direct member of target Workspace at ${role.stage}`)
      }
    }
    const history = await this.history.readBounded(role.sessionId)
    if (!history.complete) fail('history-unknown', 'Cannot bounded-reconcile role Session history')
    const roleStage = role.stage
    if (ROLE_STAGES.indexOf(roleStage) >= ROLE_STAGES.indexOf('model-applied') || role.modelAppliedAt !== null) {
      const firstSelection = history.events.find(event => event.type === 'model/selection')
      if (firstSelection === undefined || !sameSelection(firstSelection.data, run.modelSnapshot)) {
        fail('model-history-conflict', `${roleName} durable initial model selection is missing or differs from the lead snapshot`)
      }
      const requestBeforeSelection = history.events.find(event => event.type === 'request/header' && event.seq < firstSelection.seq)
      if (requestBeforeSelection !== undefined) fail('model-history-conflict', `${roleName} has a model request before its initial selection`)
    }
    if (roleStage === 'planned' && history.events.length > 0) {
      fail('session-ownership-unknown', 'A planned-existing Session with durable events cannot be claimed at the planned stage')
    }
    const bootstrapStage = ['bootstrap-pending', 'bootstrap-accepted'].includes(roleStage)
    if (!bootstrapStage) {
      const turn = history.events.find(event => ['turn/start', 'step/start', 'user/message', 'agent/inbox/spliced'].includes(event.type))
      if (turn !== undefined) fail('session-ownership-unknown', `Existing ${roleName} has an unexpected turn/inbox event at seq ${turn.seq}`)
    } else if (role.bootstrapMessageId !== null) {
      const bootstrap = this.#delivery(run, role.bootstrapMessageId)
      let bootstrapSeq = null
      for (const event of history.events) {
        if (event.type === 'user/message') {
          if (event.data.source?.rpcId !== bootstrap.requestId) {
            fail('session-ownership-unknown', 'Role has an unrelated user event')
          }
          bootstrapSeq ??= event.seq
        }
        if (event.type === 'agent/inbox/spliced') {
          const matching = (event.data.inserted ?? []).filter(message => message.source?.rpcId === bootstrap.requestId)
          if (matching.length !== (event.data.inserted ?? []).length) {
            fail('session-ownership-unknown', 'Role has an unrelated inbox event')
          }
          if (matching.length > 0) bootstrapSeq ??= event.seq
        }
      }
      const turnStarts = history.events.filter(event => event.type === 'turn/start')
      const steps = history.events.filter(event => event.type === 'step/start')
      if (bootstrapSeq === null && (turnStarts.length > 0 || steps.length > 0)) {
        fail('session-ownership-unknown', 'Role has a turn before its correlated bootstrap inbox evidence')
      }
      if (turnStarts.length > 1 || [...turnStarts, ...steps].some(event => bootstrapSeq === null || event.seq <= bootstrapSeq)
        || turnStarts.some(turn => !steps.some(step => step.seq > turn.seq))) {
        fail('session-ownership-unknown', 'Role has an unexpected or duplicate turn/step outside its bootstrap')
      }
      const reconciled = reconcileRequestHistory(history, bootstrap)
      if (reconciled.state === 'conflict') {
        fail('session-ownership-unknown', 'Bootstrap requestId exists with a different envelope hash')
      }
      if (roleStage === 'bootstrap-accepted' && reconciled.state !== 'accepted') {
        fail('session-ownership-unknown', 'Bootstrap-accepted role lacks matching requestId+envelope evidence')
      }
    }
    role.presetEvidence = header.agentPreset
  }

  async #ensureInitialModel(run, roleName) {
    const role = run.roles[roleName]
    if (role.modelAppliedAt !== null) return
    const history = await this.history.readBounded(role.sessionId)
    const analysis = analyzeInitialModelHistory(history, run.modelSnapshot)
    if (analysis.kind === 'unknown' || analysis.kind === 'conflict') {
      fail('model-history-conflict', analysis.reason)
    }
    if (analysis.kind === 'applied') {
      await this.store.update(run.runId, current => {
        const target = current.roles[roleName]
        target.modelAppliedAt = this.now()
        target.modelEvidenceSeq = analysis.evidenceSeq
        target.presetEvidence = run.agentPreset
        current.updatedAt = this.now()
        return current
      })
      return
    }
    const resolved = await this.sessionController.resolveAgent(role.sessionId)
    if (resolved === null || typeof resolved !== 'object' || 'error' in resolved
      || resolved.agent?.id !== role.sessionId || resolved.agent?.session?.id !== role.sessionId) {
      fail('agent-resolution-failed', 'resolveAgent did not return the exact planned live Agent')
    }
    let fence
    try {
      fence = selectInitialModelWithLiveFence(
        resolved.agent,
        run.modelSnapshot,
        this.modelSelectionHandle,
        this.agents,
      )
    } catch (error) {
      fail('model-select-failed', `Initial model select failed: ${errorMessage(error)}`)
    }
    if (!fence.selected) {
      fail('model-live-fence', 'Live modelSelection or turn/step boundary is non-empty; refusing to overwrite an independent selection')
    }
    const evidenceSeq = Number(resolved.agent.session.seq) - 1
    await this.store.update(run.runId, current => {
      const target = current.roles[roleName]
      target.modelAppliedAt = this.now()
      target.modelEvidenceSeq = Number.isSafeInteger(evidenceSeq) && evidenceSeq >= 0 ? evidenceSeq : null
      target.presetEvidence = run.agentPreset
      current.updatedAt = this.now()
      return current
    })
  }

  #assertSendAdmission(run, fromRole, kind, inReplyTo) {
    if (run.status === 'active') return
    if (run.status === 'starting' && kind === 'ack' && ['reviewer', 'gpu'].includes(fromRole)
      && inReplyTo === run.roles[fromRole].bootstrapMessageId) return
    fail('run-not-active', `New ${kind} requires active run, except a role's own bootstrap ack while starting`)
  }

  #assertAckTarget(run, fromRole, inReplyTo) {
    if (!['reviewer', 'gpu'].includes(fromRole)) fail('invalid-route', 'Only reviewer/gpu can send ack')
    if (inReplyTo === run.roles[fromRole].bootstrapMessageId) {
      const existing = run.roles[fromRole].ackMessageId
      if (existing !== null) fail('ack-already-allocated', `Bootstrap ack already exists as ${existing}; retry that messageId`)
      return
    }
    const replied = run.deliveries.find(delivery => delivery.messageId === inReplyTo)
    if (replied === undefined || replied.toRole !== fromRole) {
      fail('invalid-reply', 'inReplyTo must name a delivery addressed to this role')
    }
  }

  async #deliverExistingWithinRunLock(runId, messageId, { reconcileFirst, signal }) {
    let run = await this.#requireRun(runId)
    let delivery = this.#delivery(run, messageId)
    if (delivery.deliveryState === 'accepted') return deliverySummary(delivery)

    if (delivery.authorizationState === 'superseded') {
      if (delivery.deliveryState === 'pending') {
        return deliverySummary(await this.#markSuperseded(runId, messageId))
      }
      if (delivery.deliveryState === 'unknown' || reconcileFirst) {
        const scanned = await scanRequest(this.history, delivery.toSessionId, delivery, signal)
        if (scanned.state === 'accepted') return deliverySummary(await this.#acceptDelivery(runId, messageId, scanned.evidenceSeq))
        if (scanned.state === 'conflict') await this.#degrade(runId, 'Superseded delivery requestId has a different envelope hash')
      }
      return deliverySummary(this.#delivery(await this.#requireRun(runId), messageId))
    }

    if (reconcileFirst || delivery.deliveryState === 'unknown' || run.status !== 'active') {
      const scanned = await scanRequest(this.history, delivery.toSessionId, delivery, signal)
      if (scanned.state === 'accepted') return deliverySummary(await this.#acceptDelivery(runId, messageId, scanned.evidenceSeq))
      if (scanned.state === 'conflict') {
        await this.#degrade(runId, `requestId ${delivery.requestId} exists with a different envelope hash`)
        return deliverySummary(this.#delivery(await this.#requireRun(runId), messageId))
      }
      if (scanned.state === 'unknown') {
        return deliverySummary(await this.#markUnknown(runId, messageId, 'Bounded history is incomplete; admission remains unknown'))
      }
    }

    // Final durable re-read immediately before every first/retry/recover prompt.
    run = await this.#requireRun(runId)
    delivery = this.#delivery(run, messageId)
    try {
      this.#assertDeliveryPromptAuthorized(run, delivery)
    } catch (error) {
      if (delivery.kind === 'gate_forward') {
        await this.#supersedeDelivery(runId, messageId)
        return deliverySummary(this.#delivery(await this.#requireRun(runId), messageId))
      }
      return {
        ...deliverySummary(delivery),
        result: 'blocked',
        reason: errorMessage(error),
      }
    }

    try {
      const admission = await this.sessionController.prompt({
        requestId: delivery.requestId,
        sessionId: delivery.toSessionId,
        mode: delivery.mode,
        content: [{ type: 'text', text: delivery.envelope }],
      }, signal ?? new AbortController().signal)
      if (admission?.accepted !== true) throw new Error('Prompt admission returned no accepted acknowledgement')
      const accepted = await this.#acceptDelivery(runId, messageId, null)
      return deliverySummary(accepted)
    } catch (error) {
      if (errorCode(error) === 'unknown-state'
        || (error instanceof OrchestrationError && ['storage-unavailable', 'storage-quarantine', 'storage-reopened'].includes(error.code))) throw error
      const unknown = await this.#markUnknown(runId, messageId, errorMessage(error))
      return deliverySummary(unknown)
    }
  }

  #assertDeliveryPromptAuthorized(run, delivery) {
    if (delivery.authorizationState === 'superseded' || delivery.deliveryState === 'superseded') {
      fail('superseded', 'This delivery is terminal superseded and will not be prompted')
    }
    if (delivery.kind === 'gate_forward') {
      const gate = assertForwardable(run, delivery.gateId)
      if (gate.revision !== delivery.revision || delivery.gateId !== gate.gateId) {
        fail('gate-not-current', 'Forward revision no longer matches the durable gate')
      }
      return
    }
    if (run.status === 'active') return
    if (run.status === 'starting' || run.status === 'degraded') {
      const bootstrap = run.roles[delivery.toRole]?.bootstrapMessageId === delivery.messageId
        && delivery.fromRole === 'lead' && delivery.kind === 'handoff'
      const bootstrapAck = delivery.kind === 'ack' && ['reviewer', 'gpu'].includes(delivery.fromRole)
        && delivery.inReplyTo === run.roles[delivery.fromRole].bootstrapMessageId
      if (bootstrap || bootstrapAck) return
    }
    if (run.status === 'closed' && ['gate_decision', 'revocation'].includes(delivery.kind)) return
    fail('run-not-active', `Delivery ${delivery.kind} cannot be prompted while run is ${run.status}`)
  }

  async #acceptDelivery(runId, messageId, evidenceSeq) {
    const timestamp = this.now()
    let accepted
    await this.store.update(runId, run => {
      const delivery = this.#delivery(run, messageId)
      if (delivery.deliveryState !== 'accepted') {
        delivery.deliveryState = 'accepted'
        delivery.acceptedAt = timestamp
      }
      delivery.lastError = null
      for (const roleName of ['reviewer', 'gpu']) {
        const role = run.roles[roleName]
        if (role.bootstrapMessageId === messageId) {
          role.bootstrapAcceptedAt = delivery.acceptedAt
          role.stage = 'bootstrap-accepted'
        }
        if (role.ackMessageId === messageId) role.ackAcceptedAt = delivery.acceptedAt
      }
      if (evidenceSeq !== null && evidenceSeq !== undefined) delivery.evidenceSeq = evidenceSeq
      run.updatedAt = timestamp
      accepted = clone(delivery)
      return run
    })
    return accepted
  }

  async #markUnknown(runId, messageId, message) {
    let unknown
    await this.store.update(runId, run => {
      const delivery = this.#delivery(run, messageId)
      if (delivery.deliveryState !== 'accepted') delivery.deliveryState = 'unknown'
      delivery.lastAttemptAt = this.now()
      delivery.lastError = truncateCodePoints(message || 'unknown', 2_000)
      run.updatedAt = this.now()
      unknown = clone(delivery)
      return run
    })
    return unknown
  }

  async #markSuperseded(runId, messageId) {
    let superseded
    await this.store.update(runId, run => {
      const delivery = this.#delivery(run, messageId)
      delivery.authorizationState = 'superseded'
      delivery.supersededAt ??= this.now()
      if (delivery.deliveryState === 'pending') delivery.deliveryState = 'superseded'
      run.updatedAt = this.now()
      superseded = clone(delivery)
      return run
    })
    return superseded
  }

  async #supersedeDelivery(runId, messageId) {
    return this.#markSuperseded(runId, messageId)
  }

  #verifyDurable(run, caller, args) {
    const placeholder = { messageId: args.messageId, gateId: args.gateId, revision: run.revision }
    const gate = gateById(run, args.gateId)
    if (run.status !== 'active') {
      return { ...placeholder, result: 'invalid', valid: false, reason: `Run is ${run.status}` }
    }
    if (!isCurrentExecutableGate(run, gate)) {
      return { ...placeholder, result: 'invalid', valid: false, reason: 'Gate is absent, superseded, or non-executable' }
    }
    if (gate.commitSha !== args.commitSha || gate.scope !== args.scope) {
      return { ...placeholder, result: 'invalid', valid: false, reason: 'commitSha/scope does not exactly match the gate' }
    }
    const delivery = run.deliveries.find(item => item.messageId === args.messageId)
    if (delivery === undefined || delivery.kind !== 'gate_forward'
      || delivery.fromRole !== 'lead' || delivery.toRole !== caller.role
      || delivery.toSessionId !== caller.run.roles.gpu.sessionId
      || delivery.gateId !== args.gateId || delivery.deliveryState !== 'accepted'
      || delivery.authorizationState !== 'current') {
      return { ...placeholder, result: 'invalid', valid: false, reason: 'messageId is not a current accepted lead→gpu gate_forward for this gate' }
    }
    return { ...placeholder, result: 'valid', valid: true, reason: 'Durable gate and accepted forward are current', requestId: delivery.requestId }
  }

  async #reconcileReady(runId, roleName, signal) {
    const run = await this.#requireRun(runId)
    const role = run.roles[roleName]
    if (role.readyAt !== null) return { role: roleName, ready: true, readyAt: role.readyAt }
    if (role.ackAcceptedAt === null || role.ackMessageId === null) {
      return { role: roleName, ready: false, reason: 'No accepted bootstrap ack' }
    }
    const ack = this.#delivery(run, role.ackMessageId)
    const roleHistory = await this.history.readBounded(role.sessionId, { signal })
    if (!hasAckSendToolResult(roleHistory, ack)) {
      return { role: roleName, ready: false, reason: 'Role history has no correlated research_orchestration_send ack tool result' }
    }
    const leadHistory = await this.history.readBounded(run.leadSessionId, { signal })
    const leadMatch = reconcileRequestHistory(leadHistory, ack)
    if (leadMatch.state !== 'accepted') {
      if (leadMatch.state === 'conflict') await this.#degrade(runId, 'Lead ack requestId has a different envelope hash')
      return { role: roleName, ready: false, reason: `Lead requestId+envelope reconciliation is ${leadMatch.state}` }
    }
    const readyAt = this.now()
    await this.store.update(runId, current => {
      current.roles[roleName].readyAt ??= readyAt
      current.updatedAt = readyAt
      return current
    })
    return { role: roleName, ready: true, readyAt }
  }

  async #degrade(runId, reason, roleName) {
    const run = await this.store.update(runId, run => {
      if (run.status !== 'closed') run.status = 'degraded'
      run.degradedReason = truncateCodePoints(reason, 2_000)
      if (roleName !== undefined) run.roles[roleName].lastError = run.degradedReason
      run.updatedAt = this.now()
      return run
    })
    this.#publishRoleCacheRun(run)
  }

  async #requireRun(runId) {
    const run = await this.store.get(runId)
    if (run === null) fail('run-not-found', `Run ${runId} does not exist`)
    return run
  }

  #delivery(run, messageId) {
    const delivery = run.deliveries.find(item => item.messageId === messageId)
    if (delivery === undefined) fail('message-not-found', `Delivery ${messageId} does not exist in run ${run.runId}`)
    return delivery
  }

  #statusView(run, { offset = 0, limit = 50 } = {}) {
    const currentGate = latestGate(run)
    const deliveries = takeBounded([...run.deliveries].reverse(), offset, limit)
    return {
      runId: run.runId,
      version: run.version,
      status: run.status,
      leadSessionId: run.leadSessionId,
      workspaceId: run.workspaceId,
      cwd: run.cwd,
      agentPreset: run.agentPreset,
      modelSnapshot: clone(run.modelSnapshot),
      revision: run.revision,
      currentAuthorization: run.status === 'active' && currentGate !== null && isCurrentExecutableGate(run, currentGate)
        ? { gateId: currentGate.gateId, revision: currentGate.revision, decision: currentGate.decision }
        : null,
      degradedReason: run.degradedReason,
      roles: Object.fromEntries(['lead', 'reviewer', 'gpu'].map(role => [role, role === 'lead'
        ? { sessionId: run.leadSessionId, role: 'coordinator' }
        : { ...clone(run.roles[role]), role }])),
      recentGates: takeBounded([...run.gates].reverse(), 0, Math.min(limit, 20)).items.map(gate => ({
        gateId: gate.gateId,
        revision: gate.revision,
        decision: gate.decision,
        commitSha: gate.commitSha,
        scope: gate.scope,
        summary: gate.summary,
        evidenceCount: gate.evidence.length,
        reviewPresent: gate.review !== undefined,
        review: gate.review === undefined ? null : {
          stage: gate.review.stage,
          lane: gate.review.lane,
          findingsCount: gate.review.findings.length,
        },
        createdAt: gate.createdAt,
      })),
      deliveries: {
        ...deliveries,
        items: deliveries.items.map(deliverySummary),
      },
      acceptedIsNotCompleted: true,
      remoteStopIsNotProven: true,
    }
  }
}

function deliverySummary(delivery) {
  return {
    messageId: delivery.messageId,
    requestId: delivery.requestId,
    runId: delivery.runId,
    fromRole: delivery.fromRole,
    toRole: delivery.toRole,
    kind: delivery.kind,
    gateId: delivery.gateId,
    revision: delivery.revision,
    inReplyTo: delivery.inReplyTo,
    mode: delivery.mode,
    deliveryState: delivery.deliveryState,
    authorizationState: delivery.authorizationState,
    supersededAt: delivery.supersededAt,
    acceptedAt: delivery.acceptedAt,
    lastError: delivery.lastError,
  }
}

function verifyResult(result, reason, run, delivery) {
  return {
    result,
    valid: result === 'valid',
    reason,
    runId: run.runId,
    revision: run.revision,
    gateId: delivery.gateId,
    messageId: delivery.messageId,
    requestId: delivery.requestId,
  }
}
