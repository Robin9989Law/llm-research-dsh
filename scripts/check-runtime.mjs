import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const executable = process.env.DSH_NODE_EXECUTABLE
const installDir = process.env.DSH_INSTALL_DIR
if (!executable || !installDir) {
  console.error('check:runtime requires DSH_NODE_EXECUTABLE and DSH_INSTALL_DIR from the running DSH installation')
  process.exit(2)
}
const here = dirname(fileURLToPath(import.meta.url))
const checks = [
  { name: 'runtime-fixture.mjs', loader: true },
  // This check must exercise the copied bundle's own node_modules, with no
  // test-only resolver masking the production peer-dependency layout.
  { name: 'check-linked-resolution.mjs', loader: false },
  { name: 'runtime-storage-fixture.mjs', loader: true },
]
for (const check of checks) {
  console.log(`[check:runtime] ${check.name}${check.loader ? ' (Host loader)' : ' (no custom loader)'}`)
  const args = check.loader ? ['--experimental-loader', resolve(here, 'dsh-loader.mjs')] : []
  args.push(resolve(here, check.name))
  const result = spawnSync(executable, args, {
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
    stdio: 'inherit',
    timeout: 120_000,
  })
  if (result.error) throw result.error
  if (result.status !== 0) process.exit(result.status ?? 1)
}
