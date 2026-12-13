// `npm run build:sidecar`: freezes the engine with the repo's venv python (the one that has the constraints installed).
// Override with EMSOLVER_PY=<python> (CI sets it to `python`, the setup-python interpreter).
import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..', '..')
const venvPy = process.platform === 'win32' ? join(root, '.venv', 'Scripts', 'python.exe') : join(root, '.venv', 'bin', 'python')
const py = process.env.EMSOLVER_PY || (existsSync(venvPy) ? venvPy : 'python')
const r = spawnSync(py, [join(root, 'engine', 'packaging', 'build_sidecar.py'), ...process.argv.slice(2)], { stdio: 'inherit' })
if (r.error) { console.error(`cannot run ${py}: ${r.error.message} (set EMSOLVER_PY)`); process.exit(1) }
process.exit(r.status ?? 1)
