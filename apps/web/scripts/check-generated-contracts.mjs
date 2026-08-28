import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const packageRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const generatedPath = join(packageRoot, 'src', 'generated', 'api-schema.ts')
const cliPath = join(packageRoot, 'node_modules', 'openapi-typescript', 'bin', 'cli.js')
const temporaryDirectory = mkdtempSync(join(tmpdir(), 'imaging-openapi-'))
const temporaryOutput = join(temporaryDirectory, 'api-schema.ts')

try {
  const generated = spawnSync(
    process.execPath,
    [cliPath, 'openapi.json', '--output', temporaryOutput],
    { cwd: packageRoot, encoding: 'utf8' },
  )
  if (generated.status !== 0) {
    process.stderr.write(generated.stderr || generated.stdout)
    process.exit(generated.status ?? 1)
  }

  const normalize = (value) => value.replaceAll('\r\n', '\n')
  const expected = normalize(readFileSync(generatedPath, 'utf8'))
  const actual = normalize(readFileSync(temporaryOutput, 'utf8'))
  if (actual !== expected) {
    process.stderr.write(
      'Generated API types are stale. Run: pnpm --dir apps/web contracts:generate\n',
    )
    process.exit(1)
  }
} finally {
  rmSync(temporaryDirectory, { recursive: true, force: true })
}
