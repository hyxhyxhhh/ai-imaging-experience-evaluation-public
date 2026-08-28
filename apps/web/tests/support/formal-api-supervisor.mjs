import { spawn, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, rmSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '../../../..')
const python = path.join(root, '.venv', 'Scripts', 'python.exe')
const bootstrap = path.join(root, 'scripts', 'bootstrap_local_mvp.py')
const launcher = path.join(root, 'scripts', 'run_local_mvp.py')
const artifactDirectory = path.join(root, 'tests', 'artifacts', 'web-mvp')
const restartFlag = path.join(artifactDirectory, 'restart-api.flag')
const childEnvironment = { ...process.env, LOCAL_MVP_PORT: process.env.LOCAL_MVP_PORT ?? '8035' }

mkdirSync(artifactDirectory, { recursive: true })
rmSync(restartFlag, { force: true })

const bootstrapResult = spawnSync(python, [bootstrap], {
  cwd: root,
  env: childEnvironment,
  stdio: 'inherit',
})
if (bootstrapResult.status !== 0) process.exit(bootstrapResult.status ?? 2)

let apiProcess = null
let restarting = false
let stopping = false

function startApi() {
  apiProcess = spawn(python, [launcher], {
    cwd: root,
    env: childEnvironment,
    stdio: 'inherit',
  })
  apiProcess.once('exit', (code) => {
    apiProcess = null
    if (!stopping && !restarting) process.exit(code ?? 1)
  })
}

function stopApi() {
  return new Promise((resolve) => {
    if (apiProcess === null) {
      resolve()
      return
    }
    const target = apiProcess
    const forceTimer = setTimeout(() => target.kill('SIGKILL'), 5_000)
    target.once('exit', () => {
      clearTimeout(forceTimer)
      resolve()
    })
    target.kill('SIGTERM')
  })
}

startApi()

const monitor = setInterval(async () => {
  if (!existsSync(restartFlag) || restarting || stopping) return
  rmSync(restartFlag, { force: true })
  restarting = true
  await stopApi()
  await new Promise((resolve) => setTimeout(resolve, 1_500))
  startApi()
  restarting = false
}, 200)

async function shutdown() {
  if (stopping) return
  stopping = true
  clearInterval(monitor)
  await stopApi()
  process.exit(0)
}

process.on('SIGINT', () => { void shutdown() })
process.on('SIGTERM', () => { void shutdown() })
process.on('exit', () => apiProcess?.kill('SIGKILL'))
