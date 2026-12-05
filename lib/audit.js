import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

export const PLUGIN_ROOT = fileURLToPath(new URL('../', import.meta.url))
export const VENDOR_ROOT = resolve(PLUGIN_ROOT, 'vendor/llm-research')

export const AUDIT_SCRIPTS = Object.freeze({
  audit_paper_card: 'skills/research-novelty-and-framing-audit/scripts/audit_paper_card.py',
  audit_dataset: 'skills/experiment-redline-audit/scripts/audit_dataset.py',
  audit_stats: 'skills/experiment-redline-audit/scripts/audit_stats.py',
  audit_paper: 'skills/experiment-redline-audit/scripts/audit_paper.py',
  audit_rebuttal: 'skills/mock-review-and-rebuttal/scripts/audit_rebuttal.py',
})

const BLOCKED_FLAGS = Object.freeze(['--record-holdout', '--write-macros'])

function flagMatches(value, flag) {
  return value === flag || (value.startsWith('--') && flag.startsWith(value))
}
const MAX_ARGS = 64
const MAX_ARG_CHARS = 4_096
const MAX_OUTPUT_BYTES = 256 * 1024
const MAX_TIMEOUT_MS = 120_000
const DEFAULT_TIMEOUT_MS = 30_000

export function validateAuditArgs(args) {
  if (!Array.isArray(args)) throw new Error('args must be an array of strings')
  if (args.length > MAX_ARGS) throw new Error(`args may contain at most ${MAX_ARGS} items`)
  const normalized = args.map((value, index) => {
    if (typeof value !== 'string') throw new Error(`args[${index}] must be a string`)
    if (value.includes('\0')) throw new Error(`args[${index}] must not contain NUL`)
    if ([...value].length > MAX_ARG_CHARS) throw new Error(`args[${index}] is too long`)
    const flag = value.split('=', 1)[0]
    for (const blocked of BLOCKED_FLAGS) {
      if (flagMatches(flag, blocked)) throw new Error(`${blocked} is blocked by the DSH read-only wrapper (including argparse abbreviations)`)
    }
    return value
  })
  const hasVerifyDoi = normalized.some(value => flagMatches(value.split('=', 1)[0], '--verify-doi'))
  const hasOfflineFixture = normalized.some(value => flagMatches(value.split('=', 1)[0], '--offline-fixture'))
  if (hasVerifyDoi && !hasOfflineFixture) {
    throw new Error('--verify-doi requires --offline-fixture (network DOI verification is blocked)')
  }
  return normalized
}

function resolveCwd(cwd, fallback) {
  const value = typeof cwd === 'string' && cwd.trim().length > 0 ? cwd : fallback
  const resolved = resolve(value ?? process.cwd())
  if (!existsSync(resolved)) throw new Error(`cwd does not exist: ${resolved}`)
  return resolved
}

function run(command, args, { cwd, timeoutMs }) {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(command, args, {
      cwd,
      shell: false,
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let stdout = ''
    let stderr = ''
    let settled = false
    const timer = setTimeout(() => {
      if (settled) return
      settled = true
      child.kill('SIGKILL')
      reject(new Error(`audit timed out after ${timeoutMs} ms`))
    }, timeoutMs)
    const collect = (target, chunk) => {
      const next = target + chunk.toString('utf8')
      return next.length > MAX_OUTPUT_BYTES ? next.slice(0, MAX_OUTPUT_BYTES) : next
    }
    child.stdout.on('data', chunk => { stdout = collect(stdout, chunk) })
    child.stderr.on('data', chunk => { stderr = collect(stderr, chunk) })
    child.on('error', error => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      reject(new Error(`failed to start python3: ${error.message}`))
    })
    child.on('close', (code, signal) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolvePromise({
        exitCode: code,
        signal: signal ?? null,
        stdout,
        stderr,
        stdoutTruncated: stdout.length >= MAX_OUTPUT_BYTES,
        stderrTruncated: stderr.length >= MAX_OUTPUT_BYTES,
      })
    })
  })
}

export async function runAudit({ script, args = [], cwd, timeoutMs = DEFAULT_TIMEOUT_MS }, fallbackCwd = process.cwd()) {
  const relative = AUDIT_SCRIPTS[script]
  if (relative === undefined) throw new Error(`unknown audit script: ${String(script)}`)
  const scriptPath = resolve(VENDOR_ROOT, relative)
  const normalizedArgs = validateAuditArgs(args)
  const effectiveCwd = resolveCwd(cwd, fallbackCwd)
  const effectiveTimeout = Math.max(1_000, Math.min(MAX_TIMEOUT_MS, Number.isFinite(timeoutMs) ? timeoutMs : DEFAULT_TIMEOUT_MS))
  const result = await run('python3', [scriptPath, ...normalizedArgs], { cwd: effectiveCwd, timeoutMs: effectiveTimeout })
  return { ...result, script, scriptPath, cwd: effectiveCwd, args: normalizedArgs }
}

export async function runDashboard({ projectRoot, tab = 'overview', dataDir, cwd }, fallbackCwd = process.cwd()) {
  const validTabs = ['overview', 'stages', 'precompute', 'audits', 'anomalies']
  if (!validTabs.includes(tab)) throw new Error(`tab must be one of ${validTabs.join(', ')}`)
  const bridge = resolve(VENDOR_ROOT, 'dashboard/bridge.py')
  const args = [bridge, '--tab', tab]
  if (typeof projectRoot === 'string' && projectRoot.trim().length > 0) args.push('--project-root', projectRoot)
  if (typeof dataDir === 'string' && dataDir.trim().length > 0) args.push('--data-dir', dataDir)
  const effectiveCwd = resolveCwd(cwd, fallbackCwd)
  const result = await run('python3', args, { cwd: effectiveCwd, timeoutMs: 120_000 })
  if (result.exitCode !== 0) {
    throw new Error(`dashboard bridge exited ${result.exitCode}: ${result.stderr.trim() || 'unknown error'}`)
  }
  const line = result.stdout.trim().split('\n').at(-1)
  let parsed
  try {
    parsed = JSON.parse(line)
  } catch (error) {
    throw new Error(`dashboard bridge returned invalid JSON: ${error.message}`)
  }
  return parsed
}

export function libraryIndex() {
  return {
    name: 'research_library',
    vendorRoot: VENDOR_ROOT,
    skills: [
      'research-novelty-and-framing-audit',
      'experiment-redline-audit',
      'colab-gpu-experiment-ops',
      'multi-session-research-ops',
      'paper-writing-and-polishing',
      'mock-review-and-rebuttal',
    ],
    auditScripts: Object.entries(AUDIT_SCRIPTS).map(([name, path]) => ({ name, path: resolve(VENDOR_ROOT, path) })),
    dashboardBridge: resolve(VENDOR_ROOT, 'dashboard/bridge.py'),
    dashboardAssets: resolve(VENDOR_ROOT, 'dashboard/assets/dashboard.html'),
    rules: resolve(VENDOR_ROOT, 'rules/AGENTS.md'),
    globalRules: resolve(VENDOR_ROOT, 'global-rules/epistemic-discipline.md'),
  }
}
