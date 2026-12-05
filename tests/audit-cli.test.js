import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import test from 'node:test'
import { PLUGIN_ROOT, runAudit, runDashboard } from '../lib/audit.js'

test('vendored audit CLIs execute with the packaged Python sources', async () => {
  const result = await runAudit({
    script: 'audit_paper_card',
    args: ['--help'],
    cwd: PLUGIN_ROOT,
    timeoutMs: 20_000,
  })
  assert.equal(result.exitCode, 0, result.stderr)
  assert.match(result.stdout, /audit_paper_card\.py/)
  assert.match(result.stdout, /--note/)
})

test('audit wrapper rejects abbreviated write flag before spawn', async () => {
  await assert.rejects(
    runAudit({ script: 'audit_paper', args: ['tex-sync', '--write-macr', '/tmp/x'], cwd: PLUGIN_ROOT, timeoutMs: 20_000 }),
    /blocked/,
  )
})

test('vendored dashboard bridge returns a bound snapshot and Chinese summary', async () => {
  const result = await runDashboard({ projectRoot: PLUGIN_ROOT, tab: 'overview', cwd: PLUGIN_ROOT })
  assert.equal(result.snapshot.bound, true)
  assert.equal(typeof result.snapshot.project_root, 'string')
  assert.match(result.summary, /工作区/)
  assert.equal(typeof result.details, 'object')
})


test('audit_paper CLI itself rejects abbreviated write flag', () => {
  const script = `${PLUGIN_ROOT}/vendor/llm-research/skills/experiment-redline-audit/scripts/audit_paper.py`
  const result = spawnSync('python3', [script, 'tex-sync', '--write-macr', '/tmp/x'], { encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } })
  assert.equal(result.status, 2)
  assert.match(result.stderr, /unrecognized arguments|invalid choice/)
})


test('every audit subparser disables argparse abbreviations', () => {
  const files = [
    'vendor/llm-research/skills/experiment-redline-audit/scripts/audit_paper.py',
    'vendor/llm-research/skills/experiment-redline-audit/scripts/audit_stats.py',
  ]
  let subparsers = 0
  for (const file of files) {
    const text = readFileSync(join(PLUGIN_ROOT, file), 'utf8')
    const parsers = text.match(/add_parser\(/g) ?? []
    const guarded = text.match(/add_parser\([^\n]*allow_abbrev=False/g) ?? []
    subparsers += parsers.length
    assert.equal(guarded.length, parsers.length, file)
  }
  assert.equal(subparsers, 12)
})
