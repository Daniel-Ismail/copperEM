// The sidecar binary Tauri bundles is `src-tauri/binaries/emsolver-<target-triple>[.exe]`. Two ways to get one:
//
//   real (installers, CI):  python engine/packaging/build_sidecar.py        freezes the engine with PyInstaller
//   dev  (fast loops):      npm run sidecar:dev                             writes a tiny launcher for the repo's .venv (R44)
//
// The Tauri bundler requires the file to exist even for `tauri build --debug --no-bundle` and `cargo test`. The dev shim
// carries a marker so `--check-release` (the tauri `beforeBundleCommand`) refuses to bundle it: it can never ship.
// The check uses TAURI_ENV_TARGET_TRIPLE (set by the Tauri CLI for the target being built, also when cross-building) and
// falls back to the host triple from `rustc -vV`.
//
//   node scripts/dev-sidecar.mjs                 write the shim (unix; skipped when a real binary is already there)
//   node scripts/dev-sidecar.mjs --check-release fail when the sidecar is missing or is the shim
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const MARKER = 'COPPEREM-DEV-SHIM'
const here = dirname(fileURLToPath(import.meta.url))
const bin = resolve(here, '..', 'src-tauri', 'binaries')
const repoRoot = resolve(here, '..', '..')

function hostTriple() {
  const m = /^host: (.+)$/m.exec(execFileSync('rustc', ['-vV'], { encoding: 'utf8' }))
  if (!m) throw new Error('cannot read the host target triple from `rustc -vV`')
  return m[1]
}

/** The triple being built: TAURI_ENV_TARGET_TRIPLE when set and non-empty, else the host's. */
export function targetTriple(env = process.env, host = hostTriple) {
  return env.TAURI_ENV_TARGET_TRIPLE || host()
}

export function sidecarPath(dir, triple) {
  return join(dir, `emsolver-${triple}${triple.includes('windows') ? '.exe' : ''}`)
}

const isShim = (p) => { try { return readFileSync(p, 'latin1').slice(0, 4096).includes(MARKER) } catch { return false } }

export function manifestPath(dir, triple) {
  return join(dir, `emsolver-${triple}.manifest.json`)
}

const sha256 = (data) => createHash('sha256').update(data).digest('hex')

/** sha256 of engine/src, the same digest as build_sidecar.py's source_hash: files in sorted POSIX path order (no
 *  __pycache__, .pyc or *.egg-info), each fed as `<path relative to engine/src>\0<bytes>\0`. */
export function sourceHash(root = repoRoot) {
  const src = join(root, 'engine', 'src')
  const files = []
  const walk = (dir, rel) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const r = rel ? `${rel}/${e.name}` : e.name
      if (e.isDirectory()) {
        if (e.name !== '__pycache__' && !e.name.endsWith('.egg-info')) walk(join(dir, e.name), r)
      } else if (e.isFile() && !e.name.endsWith('.pyc')) files.push(r)
    }
  }
  walk(src, '')
  files.sort((a, b) => (Buffer.from(a).compare(Buffer.from(b))))
  const h = createHash('sha256')
  for (const r of files) { h.update(Buffer.from(r)); h.update(Buffer.from([0])); h.update(readFileSync(join(src, r))); h.update(Buffer.from([0])) }
  return h.digest('hex')
}

export function constraintsHash(root = repoRoot) {
  return sha256(readFileSync(join(root, 'engine', 'packaging', 'sidecar-constraints.txt')))
}

const normName = (n) => n.toLowerCase().replace(/[-_.]+/g, '-')

/** The exact pins of sidecar-constraints.txt as { normalised name: version }. A `; sys_platform == "win32"` marker
 *  keeps a pin for Windows targets only. */
export function constraintPins(text, windows) {
  const pins = {}
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/#.*/, '').trim()
    if (!line) continue
    const [req, marker] = line.split(';').map((x) => x.trim())
    const m = /^([A-Za-z0-9._-]+)==(\S+)$/.exec(req)
    if (!m) throw new Error(`unreadable line in sidecar-constraints.txt: ${raw}`)
    if (marker !== undefined && !(windows && /^sys_platform\s*==\s*["']win32["']$/.test(marker))) continue
    pins[normName(m[1])] = m[2]
  }
  return pins
}

/** A refusal message, or null when the sidecar for `triple` is a real binary built from this tree (R57). */
export function releaseCheck(dir, triple, root = repoRoot) {
  const p = sidecarPath(dir, triple)
  if (!existsSync(p)) return `release bundle refused: ${p} is missing (build it with engine/packaging/build_sidecar.py)`
  if (isShim(p)) return `release bundle refused: ${p} is the dev shim; build the real sidecar with engine/packaging/build_sidecar.py`
  const mp = manifestPath(dir, triple)
  const rebuild = 'rebuild with engine/packaging/build_sidecar.py'
  if (!existsSync(mp)) return `release bundle refused: the manifest ${mp} is missing (${rebuild})`
  let m
  try { m = JSON.parse(readFileSync(mp, 'utf8')) } catch { return `release bundle refused: the manifest ${mp} is unreadable (${rebuild})` }
  if (m.source_sha256 !== sourceHash(root)) return `release bundle refused: the engine source changed since ${p} was built (${rebuild})`
  if (m.constraints_sha256 !== constraintsHash(root)) return `release bundle refused: the sidecar constraints (engine/packaging/sidecar-constraints.txt) changed since ${p} was built (${rebuild})`
  if (typeof m.binary_sha256 !== 'string' || !m.binary_sha256) return `release bundle refused: the manifest ${mp} has no binary_sha256 (${rebuild})`
  if (m.binary_sha256 !== sha256(readFileSync(p))) return `release bundle refused: the binary does not match its manifest ${mp} (${rebuild})`
  if (!m.dependencies || typeof m.dependencies !== 'object') return `release bundle refused: the manifest ${mp} lists no dependencies (${rebuild})`
  const installed = {}
  for (const [name, version] of Object.entries(m.dependencies)) installed[normName(name)] = version
  const pins = constraintPins(readFileSync(join(root, 'engine', 'packaging', 'sidecar-constraints.txt'), 'utf8'), triple.includes('windows'))
  for (const [name, pin] of Object.entries(pins)) {
    if (!(name in installed)) return `release bundle refused: ${name}==${pin} is pinned but not installed in the build (${rebuild})`
    if (installed[name] !== pin) return `release bundle refused: ${name} ${installed[name]} was frozen but sidecar-constraints.txt pins ${pin} (${rebuild})`
  }
  return null
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  if (process.argv.includes('--check-release')) {
    const refusal = releaseCheck(bin, targetTriple())
    if (refusal) { console.error(refusal); process.exit(1) }
  } else {
    if (process.platform === 'win32') { console.error('the dev shim is unix-only; build the real sidecar with engine/packaging/build_sidecar.py'); process.exit(1) }
    const p = sidecarPath(bin, hostTriple())
    if (existsSync(p) && !isShim(p)) console.log(`${p} is a real sidecar binary; left alone`)
    else {
      mkdirSync(bin, { recursive: true })
      const python = resolve(here, '..', '..', '.venv', 'bin', 'python')
      writeFileSync(p, `#!/bin/sh\n# ${MARKER}: generated by app/scripts/dev-sidecar.mjs, never bundled\nexec "${python}" -m emsolver "$@"\n`)
      chmodSync(p, 0o755)
      console.log(`wrote dev shim ${p}`)
    }
  }
}
