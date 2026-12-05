import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import test from 'node:test'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..')
const executable = process.env.DSH_NODE_EXECUTABLE

test('1.1.0 review record fails closed when parsed by the 1.0.0-shaped schema', {
  skip: executable === undefined ? 'requires the running DSH Node executable' : false,
}, () => {
  const result = spawnSync(executable, [
    '--experimental-loader',
    resolve(root, 'scripts/dsh-loader.mjs'),
    resolve(root, 'scripts/runtime-storage-fixture.mjs'),
  ], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
    timeout: 120_000,
  })
  assert.equal(result.error, undefined)
  assert.equal(result.status, 0, result.stderr)
  const line = result.stdout.trim().split('\n').at(-1)
  const report = JSON.parse(line)
  assert.equal(report.validRoundTrip.legacyGateUpgrade, true)
  assert.equal(report.validRoundTrip.reviewGateRoundTrip, true)
  assert.equal(report.validRoundTrip.reviewDowngradeFailClosed, true)
})
