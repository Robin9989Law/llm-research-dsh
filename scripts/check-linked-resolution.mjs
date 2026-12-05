import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import {
  cpSync, copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, symlinkSync,
} from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join, resolve, sep } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

// Electron's cpSync cannot recursively copy an ASAR virtual directory. Use
// ordinary file reads (which Electron extracts transparently) for staging.
function copyTree(source, destination) {
  if (statSync(source).isDirectory()) {
    mkdirSync(destination, { recursive: true })
    for (const entry of readdirSync(source)) copyTree(join(source, entry), join(destination, entry))
  } else {
    mkdirSync(dirname(destination), { recursive: true })
    copyFileSync(source, destination)
  }
}

// Deliberately no loader: this checks the bundle's own node_modules topology,
// not a test-only resolver that could mask incorrect dependency declarations.
if (!process.versions.electron) {
  const executable = process.env.DSH_NODE_EXECUTABLE
  if (!executable) throw new Error('DSH_NODE_EXECUTABLE is required for the linked-resolution check')
  const result = spawnSync(executable, [fileURLToPath(import.meta.url)], {
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
    stdio: 'inherit',
    timeout: 120_000,
  })
  if (result.error) throw result.error
  process.exit(result.status ?? 1)
}

const installDir = process.env.DSH_INSTALL_DIR
if (!installDir) throw new Error('DSH_INSTALL_DIR is required for the linked-resolution check')

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const hostRequire = createRequire(join(installDir, 'package.json'))
function packageManifestPath(name, resolver = hostRequire) {
  try {
    return resolver.resolve(`${name}/package.json`)
  } catch (error) {
    if (error.code !== 'ERR_PACKAGE_PATH_NOT_EXPORTED') throw error
    let directory = dirname(resolver.resolve(name))
    while (!existsSync(join(directory, 'package.json'))) {
      const parent = dirname(directory)
      if (parent === directory) throw error
      directory = parent
    }
    const manifestPath = join(directory, 'package.json')
    assert.equal(JSON.parse(readFileSync(manifestPath, 'utf8')).name, name)
    return manifestPath
  }
}
const directPackages = [
  '@deepseek-ai/dsh-agent',
  '@deepseek-ai/dsh-storage-domain',
  '@deepseek-ai/dsh-tools',
  'zod',
]
const hostTargets = new Map(directPackages.map(name => [
  name,
  dirname(packageManifestPath(name)),
]))
const asarInstall = /\.asar(?:[\\/]|$)/.test(installDir)
const temporaryRoot = mkdtempSync(join(tmpdir(), 'llm-research-linked-'))
const bundleDir = join(temporaryRoot, 'bundle')
const stagedHostRoot = join(temporaryRoot, 'host', 'node_modules')
assert.equal(temporaryRoot.startsWith(resolve(tmpdir()) + sep), true)
try {
  cpSync(root, bundleDir, {
    recursive: true,
    filter: source => !['node_modules', '.git', 'tests', 'reviews'].includes(source.slice(root.length + 1)),
  })

  // A filesystem symlink cannot point into an ASAR virtual directory on this
  // Electron runtime (stat/ENOTDIR). Materialize the installed dependency
  // closure to a real staged Host root instead; never modify the ASAR/profile.
  const linkTargets = new Map()
  if (asarInstall) {
    const queue = [...hostTargets.keys()]
    const copied = new Set()
    while (queue.length > 0) {
      const name = queue.shift()
      if (copied.has(name)) continue
      let manifestPath
      try {
        manifestPath = packageManifestPath(name)
      } catch (error) {
        // Optional or peer dependencies may legitimately be absent from Host.
        if (error.code !== 'MODULE_NOT_FOUND') throw error
        continue
      }
      const target = dirname(manifestPath)
      const destination = join(stagedHostRoot, name)
      mkdirSync(dirname(destination), { recursive: true })
      copyTree(target, destination)
      copied.add(name)
      linkTargets.set(name, destination)
      const packageManifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
      for (const dependency of Object.keys({
        ...packageManifest.dependencies,
        ...packageManifest.optionalDependencies,
        ...packageManifest.peerDependencies,
      })) queue.push(dependency)
    }
  } else {
    for (const [name, target] of hostTargets) linkTargets.set(name, realpathSync(target))
  }

  mkdirSync(join(bundleDir, 'node_modules', '@deepseek-ai'), { recursive: true })
  for (const [name, target] of linkTargets) {
    const link = join(bundleDir, 'node_modules', name)
    mkdirSync(dirname(link), { recursive: true })
    symlinkSync(target, link, 'dir')
    assert.equal(lstatSync(link).isSymbolicLink(), true)
  }

  const manifest = JSON.parse(readFileSync(join(bundleDir, 'package.json'), 'utf8'))
  assert.deepEqual(manifest.dependencies, { zod: '4.6.6' })
  for (const name of directPackages.slice(0, 3)) {
    assert.equal(manifest.peerDependencies[name], '0.2.2-rc.5')
    assert.equal(manifest.devDependencies[name], '0.2.2-rc.5')
  }

  const bundleRequire = createRequire(join(bundleDir, 'package.json'))
  const stagedRequire = asarInstall ? createRequire(join(temporaryRoot, 'host', 'anchor.cjs')) : hostRequire
  const resolutions = []
  for (const name of directPackages) {
    const bundleManifest = packageManifestPath(name, bundleRequire)
    const bundlePackageRoot = realpathSync(dirname(bundleManifest))
    if (asarInstall) {
      const stagedManifest = packageManifestPath(name, stagedRequire)
      assert.equal(bundlePackageRoot, realpathSync(dirname(stagedManifest)))
      assert.equal(bundlePackageRoot.startsWith(realpathSync(stagedHostRoot) + sep), true)
    } else {
      assert.equal(bundlePackageRoot, realpathSync(hostTargets.get(name)))
    }
    const hostModule = await import(pathToFileURL(stagedRequire.resolve(name)).href)
    const bundleModule = await import(pathToFileURL(bundleRequire.resolve(name)).href)
    assert.equal(bundleModule, hostModule, `${name} did not share the staged Host module instance`)
    resolutions.push({
      name,
      bundleEntry: bundleRequire.resolve(name),
      bundlePackageRoot,
      sourceHostPackageRoot: hostTargets.get(name),
    })
  }

  const tools = new Map()
  const sections = []
  const disposers = []
  const projectionRegistrations = []
  const ctx = {
    storageDomain: {
      get: () => undefined,
      async open() {
        return {
          table(name) {
            assert.equal(name, 'runs')
            const records = new Map()
            return {
              get: key => records.get(key),
              entries: () => records.entries(),
              async put(key, value) { records.set(key, structuredClone(value)) },
              async update(key, transform) {
                const next = transform(structuredClone(records.get(key)))
                records.set(key, structuredClone(next))
                return next
              },
            }
          },
          async close() {},
        }
      },
    },
    sessionProjections: {
      async register(definition) {
        projectionRegistrations.push(definition.key)
        return { stateOf: () => ({ pending: null, lastUsed: null }), async dispose() {} }
      },
    },
    tools: {
      register(definition) {
        assert.equal(tools.has(definition.name), false)
        tools.set(definition.name, definition)
        return () => tools.delete(definition.name)
      },
      guard() {
        return () => {}
      },
    },
    systemPrompt: {
      section(section) { sections.push(section); return () => {} },
    },
    sessionController: {},
    workspaceRegistry: { list: () => [], get: () => undefined },
    agentPresets: { presetForSession: () => 'preset-test' },
    agents: {
      turnBoundaryOf: () => ({
        lastTurn: 0,
        openTurnStartSeq: null,
        lastStepStartSeq: null,
        lastStepBoundary: null,
      }),
    },
    effect(callback) {
      const dispose = callback()
      disposers.push(dispose)
      return dispose
    },
  }

  const plugin = await import(pathToFileURL(join(bundleDir, 'index.js')).href)
  assert.equal(typeof plugin.apply, 'function')
  await plugin.apply(ctx)
  assert.equal(tools.size, 9)
  assert.equal(sections.length, 1)
  assert.deepEqual(projectionRegistrations, ['modelSelection'])
  for (const dispose of disposers.reverse()) await dispose()
  assert.equal(tools.size, 0)

  console.log(JSON.stringify({
    ok: true,
    customLoader: false,
    sourceHostInstallDir: installDir,
    asarInstall,
    materialized: asarInstall,
    stagedHostRoot: asarInstall ? stagedHostRoot : null,
    samePhysicalRunningHostInstances: !asarInstall,
    resolutions,
    sameStagedHostInstances: true,
    applyActivated: true,
    toolsRegistered: 9,
    evidenceBoundary: asarInstall
      ? 'No-loader linked resolution topology and manifest peer/dev layout verified against materialized Host packages; live physical instance identity remains for plugin_manager installation acceptance.'
      : 'Bundle packages resolve to the same physical Host installation directories and module instances.',
  }, null, 2))
} finally {
  assert.equal(temporaryRoot.startsWith(resolve(tmpdir()) + sep), true)
  rmSync(temporaryRoot, { recursive: true, force: true })
  assert.equal(existsSync(temporaryRoot), false)
}
