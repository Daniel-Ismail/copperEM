// The engine Tauri bundles is the folder `src-tauri/binaries/engine/`: `emsolver[.exe]` and its libraries (the resource
// `engine/` of the installed app). Two ways to get one:
//
//   real (installers, CI):  python engine/packaging/build_sidecar.py        freezes the engine with PyInstaller
//   dev  (fast loops):      npm run sidecar:dev                             writes a tiny launcher for the repo's .venv (R44)
//
// Tauri requires the folder to exist even for `tauri build --debug --no-bundle` and `cargo test`. The dev shim carries a
// marker so `--check-release` (the tauri `beforeBundleCommand`) refuses to bundle it: it can never ship.
// The check uses TAURI_ENV_TARGET_TRIPLE (set by the Tauri CLI for the target being built, also when cross-building) and
// falls back to the host triple from `rustc -vV`; the engine's manifest must name the same triple.
//
//   node scripts/dev-sidecar.mjs                 write the shim (unix; skipped when a real binary is already there)
//   node scripts/dev-sidecar.mjs --check-release fail when the engine or openEMS is missing or stale, or the engine the shim
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ENGINE_LINE } from './notices.mjs'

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
  return join(dir, 'engine', triple.includes('windows') ? 'emsolver.exe' : 'emsolver')
}

const isShim = (p) => { try { return readFileSync(p, 'latin1').slice(0, 4096).includes(MARKER) } catch { return false } }

export function manifestPath(dir) {
  return join(dir, 'engine.manifest.json')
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

/** sha256 of the frozen folder, the same digest as build_sidecar.py's tree_hash: every file in sorted POSIX path order, each
 *  fed as `<relative path>\0<sha256 hex>\0`. */
export function treeHash(folder) {
  const files = []
  const walk = (dir, rel) => {
    for (const name of readdirSync(dir)) {
      const p = join(dir, name), r = rel ? `${rel}/${name}` : name
      if (statSync(p).isDirectory()) walk(p, r)
      else files.push(r)
    }
  }
  walk(folder, '')
  files.sort((a, b) => Buffer.from(a).compare(Buffer.from(b)))
  const h = createHash('sha256')
  for (const r of files) h.update(`${r}\0${sha256(readFileSync(join(folder, r)))}\0`)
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

/** What the openEMS in the installers is built from: sha256 over the pins and the build scripts, the same digest as
 *  tools/openems/bundle/build.sh writes into BUILD.txt beside the program. */
export function openemsBuildId(root = repoRoot) {
  const files = ['sources.sh', 'build.sh', 'static.patch', 'utf8.manifest'].map((f) => readFileSync(join(root, 'tools', 'openems', 'bundle', f)))
  return sha256(Buffer.concat(files))
}

/** A refusal message, or null when `<dir>/openems` holds the openEMS for `triple` that this tree's scripts build, with its
 *  licences (GPL-3.0 asks for them beside the program). */
export function openemsCheck(dir, triple, root = repoRoot) {
  const windows = triple.includes('windows')
  const p = join(dir, 'openems', windows ? 'openEMS.exe' : 'openEMS')
  const build = `build it with tools/openems/bundle/build.sh ${windows ? 'windows' : 'linux'}`
  if (!existsSync(p)) return `release bundle refused: ${p} is missing (${build})`
  if (readFileSync(p).subarray(0, 4).toString('latin1').startsWith('MZ') !== windows) return `release bundle refused: ${p} is not a program for ${triple} (${build})`
  for (const f of ['COPYING.txt', 'COPYING.LESSER.txt', 'LICENSES.txt', 'README.txt', 'BUILD.txt']) {
    if (!existsSync(join(dir, 'openems', f))) return `release bundle refused: openEMS comes without its ${f} (${build})`
  }
  if (readFileSync(join(dir, 'openems', 'BUILD.txt'), 'utf8').trim() !== openemsBuildId(root)) return `release bundle refused: ${p} was built by other scripts than tools/openems/bundle has now (${build})`
  return null
}

/** A refusal message, or null when the sidecar for `triple` is a real binary built from this tree (R57). */
export function releaseCheck(dir, triple, root = repoRoot) {
  const p = sidecarPath(dir, triple)
  if (!existsSync(p)) return `release bundle refused: ${p} is missing (build it with engine/packaging/build_sidecar.py)`
  if (isShim(p)) return `release bundle refused: ${p} is the dev shim; build the real sidecar with engine/packaging/build_sidecar.py`
  const mp = manifestPath(dir)
  const rebuild = 'rebuild with engine/packaging/build_sidecar.py'
  if (!existsSync(mp)) return `release bundle refused: the manifest ${mp} is missing (${rebuild})`
  let m
  try { m = JSON.parse(readFileSync(mp, 'utf8')) } catch { return `release bundle refused: the manifest ${mp} is unreadable (${rebuild})` }
  if (m.source_sha256 !== sourceHash(root)) return `release bundle refused: the engine source changed since ${p} was built (${rebuild})`
  if (m.constraints_sha256 !== constraintsHash(root)) return `release bundle refused: the sidecar constraints (engine/packaging/sidecar-constraints.txt) changed since ${p} was built (${rebuild})`
  if (m.triple !== triple) return `release bundle refused: the engine was built for ${m.triple}, not ${triple} (${rebuild})`
  if (typeof m.tree_sha256 !== 'string' || !m.tree_sha256) return `release bundle refused: the manifest ${mp} has no tree_sha256 (${rebuild})`
  if (m.tree_sha256 !== treeHash(dirname(p))) return `release bundle refused: the engine folder does not match its manifest ${mp} (${rebuild})`
  const notices = join(dirname(dir), 'resources', 'THIRD_PARTY_NOTICES.txt')
  if (!existsSync(notices) || !readFileSync(notices, 'utf8').includes(`\n${ENGINE_LINE}${m.tree_sha256}\n`)) return `release bundle refused: ${notices} was not written for this engine (run npm run notices after build_sidecar.py)`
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
    const refusal = releaseCheck(bin, targetTriple()) ?? openemsCheck(bin, targetTriple())
    if (refusal) { console.error(refusal); process.exit(1) }
  } else {
    if (process.platform === 'win32') { console.error('the dev shim is unix-only; build the real sidecar with engine/packaging/build_sidecar.py'); process.exit(1) }
    const p = sidecarPath(bin, hostTriple())
    if (existsSync(p) && !isShim(p)) console.log(`${p} is a real frozen engine; left alone`)
    else {
      rmSync(dirname(p), { recursive: true, force: true }) // the shim's folder holds nothing but the shim
      mkdirSync(dirname(p), { recursive: true })
      const python = resolve(here, '..', '..', '.venv', 'bin', 'python')
      writeFileSync(p, `#!/bin/sh\n# ${MARKER}: generated by app/scripts/dev-sidecar.mjs, never bundled\nexec "${python}" -m emsolver "$@"\n`)
      chmodSync(p, 0o755)
      console.log(`wrote dev shim ${p}`)
    }
  }
}
