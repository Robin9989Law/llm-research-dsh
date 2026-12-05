import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, lstatSync, readFileSync, statSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const read = path => readFileSync(resolve(root, path), 'utf8')
const manifest = JSON.parse(read('package.json'))
assert.equal(manifest.name, '@local/llm-research-orchestration')
assert.equal(manifest.type, 'module')
assert.equal(manifest.private, true)
assert.equal(manifest.dsh.bundle.patch, './cordis.patch.yml')
assert.equal(manifest.engines.dsh, '0.2.2-rc.5')
assert.equal(manifest.version, '1.2.2')
const dshPackages = {
  '@deepseek-ai/dsh-agent': '0.2.2-rc.5',
  '@deepseek-ai/dsh-storage-domain': '0.2.2-rc.5',
  '@deepseek-ai/dsh-tools': '0.2.2-rc.5',
}
assert.deepEqual(manifest.dependencies, { zod: '4.6.6' })
assert.deepEqual(manifest.peerDependencies, dshPackages)
assert.deepEqual(manifest.devDependencies, dshPackages)
assert.equal(manifest.exports['.'], './index.js')
assert.equal(manifest.exports['./icon'], './icon.svg')
assert.equal(manifest.exports['./locale/*.json'], './locale/*.json')
for (const path of ['index.js', 'cordis.patch.yml', 'icon.svg', 'README.md', 'locale/en.json', 'locale/zh.json']) {
  assert.equal(existsSync(resolve(root, path)), true, `missing ${path}`)
}
for (const path of ['index.js', 'lib', 'cordis.patch.yml', 'locale/*.json', 'README.md', 'docs/antigravity', 'vendor', 'client', 'icon.svg']) {
  assert.equal(manifest.files.includes(path), true, `files omits ${path}`)
}
const antigravityResources = [
  'multi-session-research-ops.md',
  'handoff-templates.md',
  'gpu-experiment-ops.md',
  'epistemic-discipline.md',
  'research-redlines.md',
  'workspace-layout.md',
  'licenses/nature-skills-MIT-notices.txt',
]
for (const file of antigravityResources) {
  assert.equal(existsSync(resolve(root, 'docs/antigravity', file)), true, `missing antigravity resource ${file}`)
}
const mitNotice = read('docs/antigravity/licenses/nature-skills-MIT-notices.txt')
assert.equal(createHash('sha256').update(mitNotice).digest('hex'), '53353dbaf718970fc50d0f37422997463b89175ce69e9d61cb8fc84bcd66fa66')
assert.match(mitNotice, /MIT License/)
assert.match(mitNotice, /colab-gpu-experiment-ops/)
assert.equal(manifest.files.includes('docs/DETAIL.md'), false)
assert.equal(existsSync(resolve(root, 'docs/DETAIL.md')), false, 'unused prose DETAIL should be removed in favor of README fallback')
const patch = read('cordis.patch.yml')
assert.match(patch, /id: llm-research-orchestration/)
assert.match(patch, /name: '@local\/llm-research-orchestration'/)

for (const localeName of ['en', 'zh']) {
  const locale = JSON.parse(read(`locale/${localeName}.json`))
  assert.equal(typeof locale.meta.title, 'string')
  assert.ok(locale.meta.title.length > 0)
  assert.equal(typeof locale.meta.description, 'string')
  assert.ok(locale.meta.description.length > 40)
  assert.equal(Object.hasOwn(locale.meta, 'detail'), false, 'README is the intentional detail fallback')
  assert.match(locale.meta.description, /research_orchestration_start/)
  assert.match(locale.meta.description, /not hard isolation|不是全工具硬隔离/)
}
assert.ok(statSync(resolve(root, 'icon.svg')).size <= 256 * 1024)
assert.equal(lstatSync(resolve(root, 'icon.svg')).isSymbolicLink(), false)
const icon = read('icon.svg')
assert.match(icon, /<svg[^>]+width="36"[^>]+height="36"[^>]+viewBox="0 0 36 36"/)
for (const forbidden of ['<script', '<style', '<image', '<foreignObject', 'onload=']) {
  assert.equal(icon.includes(forbidden), false, `icon contains ${forbidden}`)
}

const index = read('index.js')
assert.match(index, /import \{ modelSelectionProjectionDefinition \} from '@deepseek-ai\/dsh-agent'/)
assert.doesNotMatch(index, /turnBoundaryProjectionDefinition/)
assert.doesNotMatch(index, /@deepseek-ai\/dsh-agent\/src/)
for (const file of ['lib/orchestrator.js', 'lib/history.js', 'lib/schema.js']) {
  const source = read(file)
  assert.doesNotMatch(source, /turnBoundaryProjectionDefinition/)
  assert.doesNotMatch(source, /@deepseek-ai\/dsh-agent\/src/)
}
assert.match(read('lib/orchestrator.js'), /agents\.turnBoundaryOf|selectInitialModelWithLiveFence/)
assert.match(read('lib/history.js'), /agents\.turnBoundaryOf\(agent\.session\)/)
const fence = read('lib/history.js').match(/export function selectInitialModelWithLiveFence\([^)]*\) \{([\s\S]*?)\n\}/)
assert.ok(fence, 'final model fence exists')
assert.doesNotMatch(fence[1], /\bawait\b/)

const packed = spawnSync('npm', ['pack', '--dry-run', '--json', '--ignore-scripts'], {
  cwd: root,
  encoding: 'utf8',
  timeout: 120_000,
})
if (packed.status !== 0) {
  process.stderr.write(packed.stderr)
  process.exit(packed.status ?? 1)
}
const packReport = JSON.parse(packed.stdout)
const packedFiles = packReport[0].files.map(file => file.path)
for (const required of [
  'index.js', 'cordis.patch.yml', 'icon.svg', 'README.md', 'locale/en.json', 'locale/zh.json',
  'lib/orchestrator.js', 'lib/schema.js', 'lib/review.js',
  'docs/antigravity/multi-session-research-ops.md',
  'docs/antigravity/handoff-templates.md',
  'docs/antigravity/gpu-experiment-ops.md',
  'docs/antigravity/epistemic-discipline.md',
  'docs/antigravity/research-redlines.md',
  'docs/antigravity/workspace-layout.md',
  'docs/antigravity/licenses/nature-skills-MIT-notices.txt',
  'vendor/llm-research/skills/research-novelty-and-framing-audit/SKILL.md',
  'vendor/llm-research/skills/experiment-redline-audit/scripts/audit_dataset.py',
  'vendor/llm-research/dashboard/bridge.py',
  'vendor/llm-research/dashboard/assets/dashboard.html',
  'vendor/llm-research/THIRD_PARTY_LICENSES/nature-skills-Apache-2.0.txt',
  'client/index.js',
  'client/dashboard.html',
  'vendor/llm-research/assets/logo.png',
  'vendor/llm-research/scripts/ensure_global_rules.py',
]) {
  assert.equal(packedFiles.includes(required), true, `packed bundle omits ${required}`)
}
for (const excluded of ['docs/PLAN.md', 'docs/PLAN_ANTIGRAVITY_PORT.md', 'docs/DETAIL.md', 'tests/delivery.test.js', 'scripts/check-runtime.mjs', 'scripts/check-linked-resolution.mjs']) {
  assert.equal(packedFiles.includes(excluded), false, `packed bundle unexpectedly contains ${excluded}`)
}
assert.equal(packedFiles.some(path => path.startsWith('reviews/')), false)
assert.equal(packedFiles.some(path => path.includes('__pycache__') || path.endsWith('.pyc')), false)
console.log(`Manifest, locale, icon, exports OK; npm pack dry-run contains ${packedFiles.length} intended files`)
