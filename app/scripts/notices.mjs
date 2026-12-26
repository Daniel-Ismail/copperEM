// THIRD_PARTY_NOTICES and the npm licence gate (R53a).
//
//   node scripts/notices.mjs            write src-tauri/resources/THIRD_PARTY_NOTICES.txt (Rust crates, npm production
//                                       dependencies, Python packages frozen into the engine); fails on a licence outside
//                                       the allow-list, or a component without a licence text
//   node scripts/notices.mjs --check    only the licence gate for the npm production dependencies
//
// The Rust gate is `cargo deny check licenses` (src-tauri/deny.toml, same allow-list); this script lists the crates for the
// notices. The Python part comes from ../engine/packaging/py_notices.py (set EMSOLVER_PY to pick the interpreter).
//
// The file describes one build: the crates of the target platform and the native libraries found in the frozen engine
// (src-tauri/binaries/engine), whose hash it carries, so the release check can refuse notices written for another engine.
// So freeze the engine first. Crates that ship no licence file get the upstream text from licences/ (UPSTREAM_TEXT).
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// The allow-list lives in licence-allow.json, shared with engine/packaging/py_notices.py --check.
/** The line of the notices that ties them to one frozen engine; dev-sidecar.mjs looks for it. */
export const ENGINE_LINE = 'Engine build: '

export const ALLOWED = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'licence-allow.json'), 'utf8')).allowed

/** Whether an SPDX expression (OR / AND / WITH / parentheses) is satisfied by the allow-list. */
export function spdxAllowed(expr, allowed = ALLOWED) {
  const tokens = expr.replace(/\//g, ' OR ').replace(/([()])/g, ' $1 ').split(/\s+/).filter(Boolean)
  if (!tokens.length) return false
  let i = 0
  const ok = (id, exception) => allowed.includes(exception ? `${id} WITH ${exception}` : id) || allowed.includes(id)
  function atom() {
    if (tokens[i] === '(') { i++; const v = or(); if (tokens[i] !== ')') throw new Error(`bad licence expression: ${expr}`); i++; return v }
    const id = tokens[i++]
    if (tokens[i] === 'WITH') { i++; return ok(id, tokens[i++]) }
    return ok(id)
  }
  function and() { let v = atom(); while (tokens[i] === 'AND') { i++; const r = atom(); v = v && r } return v }
  function or() { let v = and(); while (tokens[i] === 'OR') { i++; const r = and(); v = v || r } return v }
  try { const v = or(); return i === tokens.length && v } catch { return false }
}

export function violations(pkgs, allowed = ALLOWED) {
  return pkgs.filter((p) => !spdxAllowed(p.license ?? '', allowed)).map((p) => `${p.name}@${p.version}: ${p.license || 'no licence declared'}`)
}

/** Components without any licence text. A notice that only names a licence does not meet MIT or BSD, which ask for the
 *  copyright line and the text, so this is an error and not a remark in the file. */
export function missingTexts(entries) {
  return entries.filter((e) => !e.texts.length && !e.in_package).map((e) => `${e.name} ${e.version}`.trim())
}

/** What LGPL-2.1 section 6 asks for: that the library is used, that its licence covers it, how to replace it, and where its
 *  source is. */
function lgplSection(entries) {
  const libs = entries.filter((e) => e.replaceable)
  if (!libs.length) return []
  return ['LGPL LIBRARIES AND HOW TO REPLACE THEM', '',
    'CopperEM uses these libraries under the GNU Lesser General Public License, version 2.1 (text below). They are unmodified,',
    'and each is a separate shared library in the folder "engine" of the installation:', '',
    ...libs.map((e) => `  ${e.name} ${e.version}  engine/${e.replaceable}/`), '',
    'You may replace any of them with your own build of the same or a compatible version: put it in place of the file, under the',
    "same file name, and start CopperEM. (An AppImage is read-only: unpack it first with --appimage-extract.) You may modify",
    'CopperEM for your own use and reverse engineer it to debug such modifications. The complete source code of these libraries',
    'is attached to every CopperEM release as CopperEM_<version>_lgpl-sources.tar.gz:',
    'https://github.com/Daniel-Ismail/copperEM/releases', '',
    'The AppImage also contains unmodified libraries of Ubuntu 22.04 (GTK, WebKitGTK, GLib and others; the .deb and the Windows',
    'installers do not), and it starts with the AppImage runtime, which has libfuse (LGPL-2.1) linked in. The licences of the',
    'Ubuntu libraries are inside it in usr/share/doc/<package>/copyright. The source code of all of them is attached to the',
    'release as CopperEM_<version>_appimage-sources.tar.', '']
}

/** openEMS is not part of CopperEM's program: it is started as one of its own, under its own licence (GPL-3.0), and its folder
 *  carries the texts and says where the source is (tools/openems/bundle). */
const OPENEMS = ['OPENEMS, A SEPARATE PROGRAM', '',
  'The folder "openems" of the installation holds openEMS 0.37.0 (https://www.openems.de), a program of its own by Thorsten Liebig',
  'and contributors. CopperEM starts it for the full-wave check and reads the files it writes; no part of it is linked into',
  'CopperEM. It is free software under the GNU General Public License, version 3 or later, and you may use, copy, change and pass it',
  "on under that licence, whatever CopperEM's own licence says. The licence, those of the libraries linked into it, and how to get",
  'and build the source are in that folder (README.txt, COPYING.txt, COPYING.LESSER.txt, LICENSES.txt). The complete source code is',
  'attached to every CopperEM release as CopperEM_<version>_openems-sources.tar:',
  'https://github.com/Daniel-Ismail/copperEM/releases', '']

/** `engineHash`: the frozen engine's tree_sha256 (engine.manifest.json), when there is one. */
export function renderNotices(entries, engineHash) {
  const byHash = new Map()
  for (const e of entries) {
    for (const t of e.texts) {
      const text = t.text.trim()
      const h = createHash('sha256').update(text).digest('hex')
      if (!byHash.has(h)) byHash.set(h, { text, who: [] })
      const who = `${e.name} ${e.version}`.trim()
      if (!byHash.get(h).who.includes(who)) byHash.get(h).who.push(who)
    }
  }
  const out = ['THIRD-PARTY NOTICES', '', 'CopperEM includes the software below. Each component keeps its own licence.', '',
    ...(engineHash ? [`${ENGINE_LINE}${engineHash}`, ''] : []), ...OPENEMS, ...lgplSection(entries),
    'COMPONENTS', '',
    'The source code of every Rust crate, the MPL-2.0 ones included, is at https://crates.io/crates/<name>/<version>; all are unmodified.', '']
  for (const eco of ['crate', 'npm', 'python', 'native', 'runtime']) {
    const list = entries.filter((e) => e.eco === eco)
    if (!list.length) continue
    out.push(`${{ crate: 'Rust crates (desktop shell)', npm: 'npm production dependencies (user interface)', python: 'Python packages frozen into the engine', native: 'Native libraries in the engine', runtime: 'Engine runtime and build tool' }[eco]}`)
    for (const e of list) out.push(`  ${[e.name, e.version].filter(Boolean).join(' ')}  ${e.license}${e.url ? `  ${e.url}` : ''}${e.note ? `  (${e.note})` : ''}`)
    out.push('')
  }
  out.push('LICENCE TEXTS', '')
  let n = 0
  for (const { text, who } of byHash.values()) {
    out.push('='.repeat(78), `[${++n}] Applies to: ${who.join(', ')}`, '='.repeat(78), text, '')
  }
  return out.join('\n')
}

/** The program an AppImage starts with (tools/release/appimage_sources.sh adds its source to the release). */
function appImageRuntime() {
  return { eco: 'runtime', name: 'AppImage runtime', version: '', license: 'MIT, with libfuse (LGPL-2.1), squashfuse (BSD-2-Clause), musl (MIT), zstd (BSD-3-Clause) and zlib (Zlib)',
    url: 'https://github.com/AppImage/type2-runtime', note: 'in the AppImage only',
    texts: [{ file: 'appimage-runtime.txt', text: readFileSync(join(here, 'licences', 'appimage-runtime.txt'), 'utf8') }] }
}

const here = dirname(fileURLToPath(import.meta.url))
const appDir = resolve(here, '..')
const repo = resolve(appDir, '..')
const binaries = join(appDir, 'src-tauri', 'binaries')
const LICENSE_NAME = /^(licen[cs]e|copying|notice|unlicense)/i

/** Crates published without a licence file: the text of their upstream repository, kept in licences/. */
const UPSTREAM_TEXT = {
  'alloc-stdlib': 'alloc-stdlib.txt', dlopen2: 'dlopen2.txt', dlopen2_derive: 'dlopen2.txt', selectors: 'MPL-2.0.txt',
  'webview2-com': 'webview2-rs.txt', 'webview2-com-macros': 'webview2-rs.txt', 'webview2-com-sys': 'webview2-rs.txt',
}

function readLicenseFiles(dir) {
  if (!existsSync(dir)) return []
  return readdirSync(dir).filter((f) => LICENSE_NAME.test(f) && statSync(join(dir, f)).isFile())
    .map((f) => ({ file: f, text: readFileSync(join(dir, f), 'utf8') }))
}

export function npmProduction() {
  const lock = JSON.parse(readFileSync(join(appDir, 'package-lock.json'), 'utf8'))
  const out = []
  for (const [key, meta] of Object.entries(lock.packages)) {
    if (!key.startsWith('node_modules/') || meta.dev) continue
    const dir = join(appDir, key)
    const pkgJson = existsSync(join(dir, 'package.json')) ? JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8')) : {}
    const license = meta.license ?? (typeof pkgJson.license === 'string' ? pkgJson.license : pkgJson.license?.type) ?? ''
    out.push({ eco: 'npm', name: key.split('node_modules/').pop(), version: meta.version, license, texts: readLicenseFiles(dir) })
  }
  return out.sort((a, b) => a.name.localeCompare(b.name))
}

/** One line of `cargo tree --prefix none --format '{p}|{l}'` as { name, version, license }; null for the app's own crate
 *  (`own`, a path in the parentheses, `/...` or `C:\\...`), repeats aside. */
export function parseCrate(line, own) {
  const m = /^(\S+) v(\S+)(?: \((.*?)\))*\|(.*?)(?: \(\*\))?$/.exec(line.trim())
  if (!m || m[1] === own) return null
  return { name: m[1], version: m[2], license: m[4].trim() }
}

export function targetTriple() {
  if (process.env.TAURI_ENV_TARGET_TRIPLE) return process.env.TAURI_ENV_TARGET_TRIPLE
  return /^host: (.+)$/m.exec(execFileSync('rustc', ['-vV'], { encoding: 'utf8' }))[1]
}

export function rustCrates(triple = targetTriple()) {
  // Only the target's crates: the notices list what this installer contains.
  const tree = execFileSync('cargo', ['tree', '--manifest-path', join(appDir, 'src-tauri', 'Cargo.toml'), '--edges', 'normal',
    '--target', triple, '--prefix', 'none', '--format', '{p}|{l}'], { encoding: 'utf8', maxBuffer: 64 << 20 })
  const registry = join(process.env.CARGO_HOME ?? join(homedir(), '.cargo'), 'registry', 'src')
  const roots = existsSync(registry) ? readdirSync(registry).map((d) => join(registry, d)) : []
  const seen = new Map()
  for (const line of tree.split('\n')) {
    const c = parseCrate(line, 'em-solver-app')
    if (!c || seen.has(`${c.name}@${c.version}`)) continue
    const dir = roots.map((r) => join(r, `${c.name}-${c.version}`)).find(existsSync)
    let texts = dir ? readLicenseFiles(dir) : []
    const upstream = UPSTREAM_TEXT[c.name]
    if (!texts.length && upstream) texts = [{ file: `${upstream} (upstream copy)`, text: readFileSync(join(here, 'licences', upstream), 'utf8') }]
    seen.set(`${c.name}@${c.version}`, { eco: 'crate', ...c, texts })
  }
  return [...seen.values()].sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version))
}

/** The Rust standard library, linked into the app and the KiCad launcher: the toolchain's own notices. */
function rustStd() {
  const doc = join(execFileSync('rustc', ['--print', 'sysroot'], { encoding: 'utf8' }).trim(), 'share', 'doc', 'rust')
  const licences = join(doc, 'licenses')
  const texts = ['MIT.txt', 'Apache-2.0.txt'].filter((f) => existsSync(join(licences, f)))
    .map((f) => ({ file: f, text: readFileSync(join(licences, f), 'utf8') }))
  const version = /^release: (.+)$/m.exec(execFileSync('rustc', ['-vV'], { encoding: 'utf8' }))[1]
  return { eco: 'runtime', name: 'Rust standard library', version, license: 'MIT OR Apache-2.0', url: 'https://github.com/rust-lang/rust', texts }
}

export function pythonPackages() {
  const python = process.env.EMSOLVER_PY ?? (existsSync(join(repo, '.venv', 'bin', 'python')) ? join(repo, '.venv', 'bin', 'python')
    : existsSync(join(repo, '.venv', 'Scripts', 'python.exe')) ? join(repo, '.venv', 'Scripts', 'python.exe') : 'python')
  const engine = join(binaries, 'engine', '_internal')
  const args = existsSync(engine) ? ['--engine', dirname(engine)] : []
  const d = JSON.parse(execFileSync(python, [join(repo, 'engine', 'packaging', 'py_notices.py'), ...args], { encoding: 'utf8', maxBuffer: 64 << 20 }))
  return [...d.packages.map((p) => ({ eco: 'python', ...p })), ...d.native.map((p) => ({ eco: 'native', ...p })),
    ...d.runtime.map((p) => ({ eco: 'runtime', ...p }))]
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const npm = npmProduction()
  const bad = violations(npm)
  console.log(`npm production dependencies: ${npm.length} packages, ${bad.length} outside the allow-list`)
  if (bad.length) { console.error(`licence gate failed:\n  ${bad.join('\n  ')}`); process.exit(1) }
  if (!process.argv.includes('--check')) {
    const rust = rustCrates()
    const py = pythonPackages()
    // Rust crates are gated by cargo-deny (it knows the MPL-2.0 exceptions); only report them here.
    const all = [...rust, ...npm, ...py, rustStd(), ...(targetTriple().includes('linux') ? [appImageRuntime()] : [])]
    const missing = missingTexts(all)
    if (missing.length) { console.error(`no licence text for:\n  ${missing.join('\n  ')}\nadd the upstream text (licences/ or engine/packaging/licenses/)`); process.exit(1) }
    const manifest = join(binaries, 'engine.manifest.json')
    const engineHash = existsSync(manifest) ? JSON.parse(readFileSync(manifest, 'utf8')).tree_sha256 : undefined
    const text = renderNotices(all, engineHash)
    const target = join(appDir, 'src-tauri', 'resources', 'THIRD_PARTY_NOTICES.txt')
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, text)
    console.log(`wrote ${target}: ${rust.length} crates, ${npm.length} npm packages, ${py.length} python entries, ${text.length} bytes`)
  }
}
