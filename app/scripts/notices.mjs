// THIRD_PARTY_NOTICES and the npm licence gate (R53a).
//
//   node scripts/notices.mjs            write src-tauri/resources/THIRD_PARTY_NOTICES.txt (Rust crates, npm production
//                                       dependencies, Python packages frozen into the engine); fails on a licence outside
//                                       the allow-list
//   node scripts/notices.mjs --check    only the licence gate for the npm production dependencies
//
// The Rust gate is `cargo deny check licenses` (src-tauri/deny.toml, same allow-list); this script lists the crates for the
// notices. The Python part comes from ../engine/packaging/py_notices.py (set EMSOLVER_PY to pick the interpreter).
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// The allow-list lives in licence-allow.json, shared with engine/packaging/py_notices.py --check.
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

export function renderNotices(entries) {
  const byHash = new Map()
  for (const e of entries) {
    for (const t of e.texts) {
      const text = t.text.trim()
      const h = createHash('sha256').update(text).digest('hex')
      if (!byHash.has(h)) byHash.set(h, { text, who: [] })
      const who = `${e.name} ${e.version}`
      if (!byHash.get(h).who.includes(who)) byHash.get(h).who.push(who)
    }
  }
  const out = ['THIRD-PARTY NOTICES', '', 'CopperEM includes the software below. Each component keeps its own licence.', '',
    'COMPONENTS', '']
  for (const eco of ['crate', 'npm', 'python', 'runtime']) {
    const list = entries.filter((e) => e.eco === eco)
    if (!list.length) continue
    out.push(`${{ crate: 'Rust crates (desktop shell)', npm: 'npm production dependencies (user interface)', python: 'Python packages frozen into the engine', runtime: 'Engine runtime and build tool' }[eco]}`)
    for (const e of list) out.push(`  ${e.name} ${e.version}  ${e.license}${e.note ? `  (${e.note})` : ''}${e.texts.length ? '' : '  [the package ships no licence file; see the SPDX identifier]'}`)
    out.push('')
  }
  out.push('LICENCE TEXTS', '')
  let n = 0
  for (const { text, who } of byHash.values()) {
    out.push('='.repeat(78), `[${++n}] Applies to: ${who.join(', ')}`, '='.repeat(78), text, '')
  }
  return out.join('\n')
}

const here = dirname(fileURLToPath(import.meta.url))
const appDir = resolve(here, '..')
const repo = resolve(appDir, '..')
const LICENSE_NAME = /^(licen[cs]e|copying|notice|unlicense)/i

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

export function rustCrates() {
  const tree = execFileSync('cargo', ['tree', '--manifest-path', join(appDir, 'src-tauri', 'Cargo.toml'), '--edges', 'normal',
    '--target', 'all', '--prefix', 'none', '--format', '{p}|{l}'], { encoding: 'utf8', maxBuffer: 64 << 20 })
  const registry = join(process.env.CARGO_HOME ?? join(homedir(), '.cargo'), 'registry', 'src')
  const roots = existsSync(registry) ? readdirSync(registry).map((d) => join(registry, d)) : []
  const seen = new Map()
  for (const line of tree.split('\n')) {
    const m = /^(\S+) v(\S+)(?: \((.*?)\))?\|(.*?)(?: \(\*\))?$/.exec(line.trim())
    if (!m || m[3]?.startsWith('/') || m[3] === 'proc-macro') continue // the app's own crate (a path)
    const [, name, version, , license] = m
    if (seen.has(`${name}@${version}`)) continue
    const dir = roots.map((r) => join(r, `${name}-${version}`)).find(existsSync)
    seen.set(`${name}@${version}`, { eco: 'crate', name, version, license: license.trim(), texts: dir ? readLicenseFiles(dir) : [] })
  }
  return [...seen.values()].sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version))
}

export function pythonPackages() {
  const python = process.env.EMSOLVER_PY ?? (existsSync(join(repo, '.venv', 'bin', 'python')) ? join(repo, '.venv', 'bin', 'python')
    : existsSync(join(repo, '.venv', 'Scripts', 'python.exe')) ? join(repo, '.venv', 'Scripts', 'python.exe') : 'python')
  const d = JSON.parse(execFileSync(python, [join(repo, 'engine', 'packaging', 'py_notices.py')], { encoding: 'utf8', maxBuffer: 64 << 20 }))
  return [...d.packages.map((p) => ({ eco: 'python', ...p })), ...d.runtime.map((p) => ({ eco: 'runtime', ...p }))]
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
    const text = renderNotices([...rust, ...npm, ...py])
    const target = join(appDir, 'src-tauri', 'resources', 'THIRD_PARTY_NOTICES.txt')
    mkdirSync(dirname(target), { recursive: true })
    writeFileSync(target, text)
    console.log(`wrote ${target}: ${rust.length} crates, ${npm.length} npm packages, ${py.length} python entries, ${text.length} bytes`)
  }
}
