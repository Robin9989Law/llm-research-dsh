import { spawnSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { dirname, extname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const files = []
function visit(directory) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === '.git' || entry.name === 'reviews') continue
    const path = join(directory, entry.name)
    if (entry.isDirectory()) visit(path)
    else if (['.js', '.mjs'].includes(extname(entry.name))) files.push(path)
  }
}
visit(root)
for (const file of files) {
  const result = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' })
  if (result.status !== 0) {
    process.stderr.write(result.stderr)
    process.exit(result.status ?? 1)
  }
}
console.log(`Syntax OK: ${files.length} JavaScript modules`)
