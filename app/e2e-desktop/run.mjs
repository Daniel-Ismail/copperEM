// Real-window acceptance of the CopperEM desktop app on Linux (Task 19, R62).
//
//   tauri-driver  ->  WebKitWebDriver  ->  the debug app (em-solver-app) with the REAL frozen sidecar, under a private Xvfb.
//
// Driven with selenium-webdriver. A spy wrapper (EMSOLVER_DEV_CMD, honoured by debug builds only) sits between the app
// and the frozen `emsolver` binary and logs every request line, so "board.open before dc.run" can be read from the wire.
// The native GTK file dialog cannot be driven by WebDriver: xdotool types the path into it on the private display.
//
// Prerequisites: `cargo install tauri-driver --locked`, apt `webkit2gtk-driver xvfb xdotool`, a debug app built with
// `npx tauri build --debug --no-bundle` (src-tauri/binaries/ holds the frozen sidecar from engine/packaging/build_sidecar.py).
// Only processes started here are stopped, by pid; the display number is a free one, never an existing display.
import { spawn, spawnSync, execFileSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync, chmodSync, cpSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Builder, By } from 'selenium-webdriver'

const here = dirname(fileURLToPath(import.meta.url))
const app = resolve(here, '..')
const repo = resolve(app, '..')
const APP_BIN = process.env.COPPEREM_APP || join(app, 'src-tauri', 'target', 'debug', 'em-solver-app')
const SIDECAR = process.env.COPPEREM_SIDECAR || join(app, 'src-tauri', 'target', 'debug', 'emsolver')
const SHOTS = join(app, 'test-results', 'desktop')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const results = []
const started = [] // [name, child] of every process this script started
let display, work, driver

function log(...a) { console.log('[desktop]', ...a) }
function check(cond, msg) { if (!cond) throw new Error(msg) }

function freeDisplay() {
  for (let n = 140; n < 200; n++) if (!existsSync(`/tmp/.X11-unix/X${n}`) && !existsSync(`/tmp/.X${n}-lock`)) return n
  throw new Error('no free X display number')
}
const pgrepEmsolver = () => {
  const r = spawnSync('pgrep', ['-f', 'emsolver'], { encoding: 'utf8' })
  return r.stdout.split('\n').filter(Boolean).map(Number).filter((p) => p !== process.pid)
}
const procInfo = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, 'latin1').replaceAll('\0', ' ').trim() } catch { return '(gone)' } }

function start(name, cmd, args, env) {
  const child = spawn(cmd, args, { env: { ...process.env, ...env }, stdio: ['ignore', 'pipe', 'pipe'] })
  child.stdout.on('data', (d) => process.env.DESKTOP_VERBOSE && process.stdout.write(`[${name}] ${d}`))
  child.stderr.on('data', (d) => process.env.DESKTOP_VERBOSE && process.stderr.write(`[${name}] ${d}`))
  started.push([name, child])
  return child
}

async function waitFor(what, fn, ms = 30_000) {
  const t0 = Date.now()
  let last
  for (;;) {
    try { const v = await fn(); if (v) return v } catch (e) { last = e }
    if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}${last ? `: ${last.message}` : ''}`)
    await sleep(150)
  }
}

const xdo = (...a) => execFileSync('xdotool', a, { env: { ...process.env, DISPLAY: display }, encoding: 'utf8' })

async function shot(name) {
  mkdirSync(SHOTS, { recursive: true })
  writeFileSync(join(SHOTS, `${name}.png`), Buffer.from(await driver.takeScreenshot(), 'base64'))
}

const text = (css) => driver.executeScript((c) => document.querySelector(c)?.textContent ?? '', css)
const exists = (css) => driver.executeScript((c) => !!document.querySelector(c), css)

/** Click the first element matching `css` whose text matches `re`. */
async function clickText(css, re) {
  const els = await driver.findElements(By.css(css))
  for (const el of els) if (re.test(await el.getText())) { await el.click(); return }
  throw new Error(`no ${css} with text ${re}`)
}
async function menu(top, item) {
  await clickText('[role=menubar] [role=menuitem]', new RegExp(`^${top}$`))
  await waitFor(`menu ${top}`, () => exists(`[role=menu][aria-label="${top}"]`))
  const items = await driver.findElements(By.css(`[role=menu][aria-label="${top}"] [role=menuitem], [role=menu][aria-label="${top}"] [role=menuitemcheckbox], [role=menu][aria-label="${top}"] [role=menuitemradio]`))
  for (const el of items) if (item.test((await el.getText()).replace(/\s+/g, ' '))) { await el.click(); return }
  throw new Error(`menu ${top} has no item ${item}`)
}
const statusText = () => text('[role=status][aria-label="Status bar"]')

/** Type `path` into the native GTK file chooser that is open on the private display, then confirm. */
async function gtkDialog(path) {
  const win = await waitFor('the GTK file dialog', () => {
    const r = spawnSync('xdotool', ['search', '--onlyvisible', '--class', '.'], { env: { ...process.env, DISPLAY: display }, encoding: 'utf8' })
    for (const id of r.stdout.split('\n').filter(Boolean)) {
      const name = spawnSync('xdotool', ['getwindowname', id], { env: { ...process.env, DISPLAY: display }, encoding: 'utf8' }).stdout.trim()
      if (/^(Open|Save|Select)/i.test(name)) return id
    }
    return null
  })
  xdo('windowfocus', '--sync', win)
  await sleep(400)
  xdo('key', '--clearmodifiers', 'ctrl+l')
  await sleep(200)
  xdo('type', '--clearmodifiers', '--delay', '15', path)
  await sleep(300)
  xdo('key', '--clearmodifiers', 'Return')
}

const spyLines = () => (existsSync(join(work, 'rpc.log')) ? readFileSync(join(work, 'rpc.log'), 'utf8').split('\n').filter(Boolean) : [])
const methods = () => spyLines().map((l) => { try { return JSON.parse(l).method } catch { return null } }).filter(Boolean)

async function step(name, fn) {
  const t0 = Date.now()
  try {
    await fn()
    results.push([name, 'ok', Date.now() - t0])
    log(`ok   ${name} (${Date.now() - t0} ms)`)
  } catch (e) {
    results.push([name, 'FAIL', Date.now() - t0, e.message])
    log(`FAIL ${name}: ${e.message}`)
    try { await shot(`fail-${results.length}`) } catch { /* no window to shoot */ }
    throw e
  }
}

async function main() {
  for (const p of [APP_BIN, SIDECAR]) check(existsSync(p), `${p} is missing: build it first (see the header of this file)`)
  const baseline = pgrepEmsolver()
  work = mkdtempSync(join(tmpdir(), 'copperem-desktop-'))
  // the demo project on a copy: the repo's demo files stay byte-identical
  const demo = join(work, 'demo')
  mkdirSync(demo)
  for (const f of ['demo.kicad_pcb', 'demo.project.toml']) copyFileSync(join(repo, 'examples', 'demo', f), join(demo, f))
  const board = join(demo, 'demo.kicad_pcb'), proj = join(demo, 'demo.project.toml')
  // spy: logs the requests the app sends, then runs the frozen sidecar (exec, so signals reach it directly)
  const spy = join(work, 'emsolver-spy.sh')
  writeFileSync(spy, `#!/bin/sh\ntee -a "${join(work, 'rpc.log')}" | "${SIDECAR}" serve\n`)
  chmodSync(spy, 0o755)

  const dn = freeDisplay()
  display = `:${dn}`
  start('xvfb', 'Xvfb', [display, '-screen', '0', '1600x960x24', '-nolisten', 'tcp'])
  await waitFor('Xvfb', () => existsSync(`/tmp/.X11-unix/X${dn}`))
  log(`display ${display}, work dir ${work}`)

  const port = 4444 + (dn % 100)
  const env = {
    DISPLAY: display, EMSOLVER_DEV_CMD: spy, WEBKIT_DISABLE_COMPOSITING_MODE: '1', LIBGL_ALWAYS_SOFTWARE: '1',
    GTK_A11Y: 'none', NO_AT_BRIDGE: '1',
  }
  start('tauri-driver', process.env.TAURI_DRIVER || 'tauri-driver', ['--port', String(port), '--native-port', String(port + 1000), '--native-driver', process.env.WEBKIT_DRIVER || '/usr/bin/WebKitWebDriver'], env)
  await waitFor('tauri-driver', async () => (await fetch(`http://127.0.0.1:${port}/status`)).ok)

  driver = await new Builder().usingServer(`http://127.0.0.1:${port}/`).withCapabilities({
    browserName: 'wry', 'tauri:options': { application: APP_BIN },
  }).build()
  await driver.manage().setTimeouts({ implicit: 0, pageLoad: 60_000, script: 30_000 })

  try {
    await step('1. launch: status bar Ready with engine 0.1.0', async () => {
      await waitFor('Ready · engine 0.1.0', async () => /Ready · engine 0\.1\.0/.test(await statusText()), 60_000)
      await shot('1-ready')
    })

    await step('2. open the demo project (temp copy), Run DC converges', async () => {
      await menu('File', /^Open project/)
      await gtkDialog(proj)
      await waitFor('the project to open', () => exists('[role=tablist][aria-label="Views"]') && exists('[aria-label="Board view"]') && driver.executeScript(() => !!document.querySelector('[data-layer-row]')), 60_000)
      await menu('Analysis', /^Run DC/)
      await waitFor('DC converged', async () => /DC solve converged in \d+ ms/.test(await text('[data-field="run"]')), 120_000)
      check(methods().includes('dc.run'), 'the spy saw no dc.run')
      await shot('2-dc')
    })

    await step('3. board rewritten by write-temp-then-rename: stale banner once, Re-solve re-opens the board first', async () => {
      check(!(await exists('[role=alert][aria-label="Stale results"]')), 'the banner was already up')
      const before = methods()
      const tmp = `${board}.tmp`
      writeFileSync(tmp, readFileSync(board, 'utf8') + '\n')
      renameSync(tmp, board)
      await waitFor('the stale banner', () => exists('[role=alert][aria-label="Stale results"]'), 15_000)
      await sleep(2500)
      check((await driver.findElements(By.css('[role=alert][aria-label="Stale results"]'))).length === 1, 'not exactly one stale banner')
      check(/Board file changed on disk/.test(await text('[role=alert][aria-label="Stale results"]')), 'the banner does not name the disk change')
      await shot('3-stale')
      const mark = methods().length
      await clickText('[role=alert][aria-label="Stale results"] button', /^Re-solve$/)
      await waitFor('the re-solve to finish', async () => !(await exists('[role=alert][aria-label="Stale results"]')) && /converged/.test(await text('[data-field="run"]')), 120_000)
      const after = methods().slice(mark)
      const bo = after.indexOf('board.open'), dr = after.indexOf('dc.run')
      check(bo >= 0, `Re-solve did not re-open the board: ${after.join(' ')}`)
      check(dr > bo, `dc.run did not follow board.open: ${after.join(' ')}`)
      check(before.includes('project.open'), `the first open sent no project.open: ${before.join(' ')}`)
      // the app's own open must not raise the banner again
      await sleep(3000)
      check(!(await exists('[role=alert][aria-label="Stale results"]')), 'the banner came back after the app\'s own board.open')
      await shot('3-resolved')
    })

    await step('4. Window > Restart engine re-opens the project, the solver log has no error line', async () => {
      const pidsBefore = pgrepEmsolver()
      const mark = methods().length
      await menu('Window', /^Restart engine/)
      await waitFor('the restart to re-open the board', () => methods().slice(mark).includes('board.open'), 60_000)
      await waitFor('Ready after the restart', async () => /Ready · engine 0\.1\.0/.test(await statusText()), 60_000)
      const pidsAfter = pgrepEmsolver()
      check(pidsAfter.some((p) => !pidsBefore.includes(p)), 'no new engine process after the restart')
      await clickText('[role=tablist][aria-label="Dock"] [role=tab]', /^Solver log/)
      await sleep(400)
      const logText = await driver.executeScript(() => [...document.querySelectorAll('[data-dock-body] *')].map((e) => e.children.length ? '' : e.textContent).join('\n'))
      check(!/\berror\b/i.test(logText), `the solver log has an error line:\n${logText}`)
      await shot('4-restarted')
    })

    await step('5. Export report: the print/report window opens (second window handle)', async () => {
      const main = await driver.getWindowHandle()
      const before = (await driver.getAllWindowHandles()).length
      await menu('File', /^Export report \(PDF\)/)
      await gtkDialog(join(work, 'report.html'))
      await waitFor('a second window handle', async () => (await driver.getAllWindowHandles()).length > before, 120_000)
      const handles = await driver.getAllWindowHandles()
      const other = handles.find((h) => h !== main)
      await driver.switchTo().window(other)
      const html = await driver.executeScript(() => document.documentElement.outerHTML)
      check(/FAIL/.test(html), 'the report window does not show the report')
      await shot('5-report')
      await driver.close() // the report window only
      await driver.switchTo().window(main)
      check(existsSync(join(work, 'report.html')), 'the report file was not written')
    })

    await step('6. close: no app and no emsolver process is left', async () => {
      const mine = pgrepEmsolver().filter((p) => !baseline.includes(p))
      check(mine.length > 0, 'no engine process was running before close')
      await driver.close() // the last window: the app exits
      driver = null
      await waitFor('the engine processes to be gone', () => pgrepEmsolver().filter((p) => !baseline.includes(p)).length === 0, 20_000)
      const app = spawnSync('pgrep', ['-f', APP_BIN], { encoding: 'utf8' }).stdout.split('\n').filter(Boolean)
      check(app.length === 0, `the app is still running: ${app.map((p) => procInfo(p)).join('; ')}`)
    })
  } finally {
    if (driver) { try { await driver.quit() } catch { /* the session is already gone */ } }
  }
  return baseline
}

let failed = false
try { await main() } catch (e) { failed = true; log(`stopped: ${e.message}`) } finally {
  // stop exactly what this script started, by pid; then check nothing of ours is left
  for (const [name, child] of started.reverse()) {
    if (child.exitCode === null && child.signalCode === null) { try { process.kill(child.pid, 'SIGTERM') } catch { /* gone */ } }
    log(`stopped ${name} (pid ${child.pid})`)
  }
  await sleep(500)
  if (work && !process.env.DESKTOP_KEEP) rmSync(work, { recursive: true, force: true })
  else if (work) log(`kept ${work}`)
}
console.log('\n' + results.map(([n, s, ms, e]) => `${s.padEnd(4)} ${n} (${ms} ms)${e ? `\n     ${e}` : ''}`).join('\n'))
console.log(failed || results.some((r) => r[1] !== 'ok') ? '\nDESKTOP E2E: FAILED' : `\nDESKTOP E2E: ${results.length} steps passed`)
process.exit(failed ? 1 : 0)
