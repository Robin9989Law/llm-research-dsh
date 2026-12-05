import { z } from 'zod'
import { defineDomain, domainTable } from '@deepseek-ai/dsh-storage-domain'
import { normalizeReview } from './review.js'

const id = z.string().min(1).max(256)
const isoTime = z.string().datetime({ offset: true })
const role = z.enum(['lead', 'reviewer', 'gpu'])
const runState = z.enum(['starting', 'active', 'degraded', 'closed'])
const roleStage = z.enum([
  'planned',
  'created',
  'attached',
  'model-applied',
  'renamed',
  'bootstrap-pending',
  'bootstrap-accepted',
])

const modelSnapshotSchema = z.object({
  provider: z.string().min(1).max(256),
  model: z.string().min(1).max(256),
  reasoningEffort: z.string().min(1).max(128).optional(),
}).strict()

const reviewText = (maximum, name) => z.string().refine(
  value => value.trim().length > 0 && [...value].length <= maximum,
  `${name} must contain 1–${maximum} Unicode code points`,
)

const reviewSchema = z.object({
  stage: z.enum(['0_PLAN', '1_CODE', '3_SMOKE', '4_CLOSEOUT']),
  lane: z.enum(['FAST_LOCAL', 'EXPLORE_SMALL_N', 'LIGHT_POST_CHECK', 'FULL_BLIND_GATE']),
  findings: z.array(z.object({
    id: reviewText(128, 'findings[].id'),
    severity: z.enum(['P0', 'P1', 'P2']),
    origin: z.enum(['prior_open', 'regression', 'missed_p0', 'non_blocking']),
    fileLine: reviewText(512, 'findings[].fileLine'),
    counterexample: reviewText(2_000, 'findings[].counterexample'),
  }).strict()).max(20),
  userRuling: z.object({
    userQuote: reviewText(2_000, 'userRuling.userQuote'),
    scopeLocked: reviewText(2_000, 'userRuling.scopeLocked'),
    requiredClaimDisclosure: reviewText(2_000, 'userRuling.requiredClaimDisclosure'),
  }).strict().optional(),
  deadlock: z.object({
    findingId: reviewText(128, 'deadlock.findingId'),
    consecutiveStopFixRounds: z.literal(2),
    frozen: z.literal(true),
    gpuHold: z.literal(true),
    coreDisagreement: reviewText(2_000, 'deadlock.coreDisagreement'),
    evidence: reviewText(4_000, 'deadlock.evidence'),
    impactBoundary: reviewText(2_000, 'deadlock.impactBoundary'),
    resolutionPath: z.enum(['0-compute', 'conditional-narrower', 'user-ruling']),
  }).strict().optional(),
}).strict()


export const gateInputSchema = z.object({
  decision: z.enum(['GO_SMOKE', 'GO_FULL', 'GO_PLAN', 'CONDITIONAL', 'GO_CLOSEOUT', 'STOP & FIX', 'HOLD']),
  commitSha: z.string().max(64).nullable().optional(),
  scope: z.string().min(1).max(12_000),
  summary: z.string().min(1).max(12_000),
  evidence: z.array(z.string().min(1).max(2_000)).min(1).max(20),
  q1: z.string().min(1).max(2_000).optional(),
  q2: z.string().min(1).max(2_000).optional(),
  q3: z.string().min(1).max(2_000).optional(),
  q4: z.string().min(1).max(2_000).optional(),
  review: reviewSchema.optional(),
}).strict()

const gateSchema = gateInputSchema.extend({
  gateId: id,
  revision: z.number().int().positive(),
  payloadHash: z.string().regex(/^[a-f0-9]{64}$/),
  createdAt: isoTime,
}).strict().superRefine((gate, ctx) => {
  if (gate.review === undefined) return
  try {
    normalizeReview(gate.review, gate.decision)
  } catch (error) {
    ctx.addIssue({
      code: 'custom',
      path: ['review'],
      message: error instanceof Error ? error.message : String(error),
    })
  }
})

const deliverySchema = z.object({
  messageId: id,
  requestId: id,
  runId: id,
  fromSessionId: id,
  fromRole: role,
  toSessionId: id,
  toRole: role,
  kind: z.enum(['message', 'review_request', 'handoff', 'ack', 'gate_forward', 'gate_decision', 'revocation']),
  text: z.string().max(24_000),
  envelope: z.string().max(1_000_000),
  envelopeHash: z.string().regex(/^[a-f0-9]{64}$/),
  gateId: id.nullable(),
  revision: z.number().int().positive().nullable(),
  inReplyTo: id.nullable(),
  mode: z.enum(['queue', 'steer']),
  deliveryState: z.enum(['pending', 'accepted', 'unknown', 'superseded']),
  authorizationState: z.enum(['current', 'superseded']),
  supersededAt: isoTime.nullable(),
  createdAt: isoTime,
  acceptedAt: isoTime.nullable(),
  evidenceSeq: z.number().int().nonnegative().nullable(),
  lastAttemptAt: isoTime.nullable(),
  lastError: z.string().max(2_000).nullable(),
}).strict()

const roleRecordSchema = z.object({
  sessionId: id,
  actualSessionId: id.nullable(),
  stage: roleStage,
  bootstrapMessageId: id.nullable(),
  bootstrapAcceptedAt: isoTime.nullable(),
  ackMessageId: id.nullable(),
  ackAcceptedAt: isoTime.nullable(),
  readyAt: isoTime.nullable(),
  modelAppliedAt: isoTime.nullable(),
  modelEvidenceSeq: z.number().int().nonnegative().nullable(),
  presetEvidence: z.string().min(1).nullable(),
  lastError: z.string().max(2_000).nullable(),
}).strict()

export const runRecordSchema = z.object({
  version: z.literal(1),
  runId: id,
  status: runState,
  leadSessionId: id,
  cwd: z.string().min(1).max(4096),
  workspaceId: id.nullable(),
  agentPreset: z.string().min(1).max(512),
  modelSnapshot: modelSnapshotSchema,
  roles: z.object({
    reviewer: roleRecordSchema,
    gpu: roleRecordSchema,
  }).strict(),
  revision: z.number().int().nonnegative(),
  gates: z.array(gateSchema).max(200),
  deliveries: z.array(deliverySchema).max(500),
  createdAt: isoTime,
  updatedAt: isoTime,
  closedAt: isoTime.nullable(),
  degradedReason: z.string().max(2_000).nullable(),
}).strict()

export const researchDomain = defineDomain({
  name: 'llm_research_orchestration',
  version: 1,
  compatibleVersions: [],
  tables: {
    runs: domainTable(runRecordSchema),
  },
})

export function parseRunRecord(value) {
  return runRecordSchema.parse(value)
}
