import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
import { join } from 'node:path'

const installDir = process.env.DSH_INSTALL_DIR
if (!installDir) throw new Error('DSH_INSTALL_DIR is required for the runtime check loader')
const require = createRequire(join(installDir, 'package.json'))

/** Test-only resolver for DSH-shipped packages; production loading remains the bundle loader's job. */
export async function resolve(specifier, context, nextResolve) {
  if (specifier === 'zod' || specifier.startsWith('@deepseek-ai/')) {
    const resolved = require.resolve(specifier)
    return { url: pathToFileURL(resolved).href, shortCircuit: true }
  }
  return nextResolve(specifier, context)
}
