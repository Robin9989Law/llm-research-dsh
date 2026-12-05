import { canonicalJson, codePointLength, isPlainObject } from './util.js'
import { fail } from './errors.js'

export const REVIEW_STAGES = Object.freeze(['0_PLAN', '1_CODE', '3_SMOKE', '4_CLOSEOUT'])
export const REVIEW_LANES = Object.freeze(['FAST_LOCAL', 'EXPLORE_SMALL_N', 'LIGHT_POST_CHECK', 'FULL_BLIND_GATE'])
export const REVIEW_MAX_BYTES = 64 * 1024
const SEVERITIES = Object.freeze(['P0', 'P1', 'P2'])
const ORIGINS = Object.freeze(['prior_open', 'regression', 'missed_p0', 'non_blocking'])
const RESOLUTION_PATHS = Object.freeze(['0-compute', 'conditional-narrower', 'user-ruling'])

const STAGES_BY_DECISION = Object.freeze({
  GO_PLAN: ['0_PLAN'],
  GO_SMOKE: ['1_CODE', '3_SMOKE'],
  GO_FULL: ['3_SMOKE'],
  GO_CLOSEOUT: ['4_CLOSEOUT'],
  CONDITIONAL: REVIEW_STAGES,
  'STOP & FIX': REVIEW_STAGES,
  HOLD: REVIEW_STAGES,
})
const LANES_BY_DECISION = Object.freeze({
  GO_PLAN: ['FULL_BLIND_GATE'],
  GO_SMOKE: ['FULL_BLIND_GATE', 'EXPLORE_SMALL_N'],
  GO_FULL: ['FULL_BLIND_GATE'],
  GO_CLOSEOUT: REVIEW_LANES,
  CONDITIONAL: REVIEW_LANES,
  'STOP & FIX': REVIEW_LANES,
  HOLD: REVIEW_LANES,
})

function exactObject(value, keys, name) {
  if (!isPlainObject(value)) fail('invalid-review', `${name} must be a strict object`)
  for (const key of Object.keys(value)) {
    if (!keys.includes(key)) fail('invalid-review', `${name} has unknown field ${key}`)
  }
  return value
}

function requiredString(value, maximum, name) {
  if (typeof value !== 'string' || value.trim().length === 0 || codePointLength(value) > maximum) {
    fail('invalid-review', `${name} must contain 1–${maximum} Unicode code points`)
  }
  return value
}

function requiredEnum(value, values, name) {
  if (!values.includes(value)) fail('invalid-review', `${name} must be one of ${values.join(', ')}`)
  return value
}

function normalizeFinding(value, index) {
  const prefix = `review.findings[${index}]`
  exactObject(value, ['id', 'severity', 'origin', 'fileLine', 'counterexample'], prefix)
  return {
    id: requiredString(value.id, 128, `${prefix}.id`),
    severity: requiredEnum(value.severity, SEVERITIES, `${prefix}.severity`),
    origin: requiredEnum(value.origin, ORIGINS, `${prefix}.origin`),
    fileLine: requiredString(value.fileLine, 512, `${prefix}.fileLine`),
    counterexample: requiredString(value.counterexample, 2_000, `${prefix}.counterexample`),
  }
}

function normalizeUserRuling(value) {
  exactObject(value, ['userQuote', 'scopeLocked', 'requiredClaimDisclosure'], 'review.userRuling')
  return {
    userQuote: requiredString(value.userQuote, 2_000, 'review.userRuling.userQuote'),
    scopeLocked: requiredString(value.scopeLocked, 2_000, 'review.userRuling.scopeLocked'),
    requiredClaimDisclosure: requiredString(value.requiredClaimDisclosure, 2_000, 'review.userRuling.requiredClaimDisclosure'),
  }
}

function normalizeDeadlock(value) {
  exactObject(value, ['findingId', 'consecutiveStopFixRounds', 'frozen', 'gpuHold', 'coreDisagreement', 'evidence', 'impactBoundary', 'resolutionPath'], 'review.deadlock')
  if (value.consecutiveStopFixRounds !== 2) fail('invalid-review', 'review.deadlock.consecutiveStopFixRounds must be 2')
  if (value.frozen !== true) fail('invalid-review', 'review.deadlock.frozen must be true')
  if (value.gpuHold !== true) fail('invalid-review', 'review.deadlock.gpuHold must be true')
  return {
    findingId: requiredString(value.findingId, 128, 'review.deadlock.findingId'),
    consecutiveStopFixRounds: 2,
    frozen: true,
    gpuHold: true,
    coreDisagreement: requiredString(value.coreDisagreement, 2_000, 'review.deadlock.coreDisagreement'),
    evidence: requiredString(value.evidence, 4_000, 'review.deadlock.evidence'),
    impactBoundary: requiredString(value.impactBoundary, 2_000, 'review.deadlock.impactBoundary'),
    resolutionPath: requiredEnum(value.resolutionPath, RESOLUTION_PATHS, 'review.deadlock.resolutionPath'),
  }
}

export function assertReviewCombination(decision, review) {
  const stages = STAGES_BY_DECISION[decision]
  const lanes = LANES_BY_DECISION[decision]
  if (stages === undefined || lanes === undefined) fail('invalid-review', `Unknown decision for review: ${decision}`)
  if (!stages.includes(review.stage)) {
    fail('invalid-review', `review.stage ${review.stage} is not allowed for ${decision}; allowed: ${stages.join(', ')}`)
  }
  if (!lanes.includes(review.lane)) {
    fail('invalid-review', `review.lane ${review.lane} is not allowed for ${decision}; allowed: ${lanes.join(', ')}`)
  }
}

/** Convert a provided review into its strict canonical form; undefined means the legacy gate shape. */
export function normalizeReview(value, decision) {
  if (value === undefined) return undefined
  exactObject(value, ['stage', 'lane', 'findings', 'userRuling', 'deadlock'], 'review')
  if (!Array.isArray(value.findings) || value.findings.length > 20) {
    fail('invalid-review', 'review.findings must be an ordered array of at most 20 items')
  }
  const review = {
    stage: requiredEnum(value.stage, REVIEW_STAGES, 'review.stage'),
    lane: requiredEnum(value.lane, REVIEW_LANES, 'review.lane'),
    findings: value.findings.map(normalizeFinding),
  }
  if (Object.hasOwn(value, 'userRuling')) review.userRuling = normalizeUserRuling(value.userRuling)
  if (Object.hasOwn(value, 'deadlock')) review.deadlock = normalizeDeadlock(value.deadlock)
  if (review.deadlock !== undefined && !review.findings.some(finding => finding.id === review.deadlock.findingId)) {
    fail('invalid-review', 'review.deadlock.findingId must reference an item in review.findings')
  }
  assertReviewCombination(decision, review)
  const bytes = Buffer.byteLength(canonicalJson(review), 'utf8')
  if (bytes > REVIEW_MAX_BYTES) {
    fail('review-too-large', `review canonical JSON exceeds ${REVIEW_MAX_BYTES} UTF-8 bytes`)
  }
  return review
}
