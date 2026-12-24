// Real-window acceptance of the CopperEM desktop app on Linux (Task 19, R62).
//
//   tauri-driver  ->  WebKitWebDriver  ->  the debug app (em-solver-app) with the REAL frozen sidecar, under a private Xvfb.
//
// Driven with selenium-webdriver. A spy wrapper (EMSOLVER_DEV_CMD, honoured by debug builds only) sits between the app
// and the frozen `emsolver` binary and logs every request line, so "board.open before dc.run" can be read from the wire.
// The native GTK file dialog cannot be driven by WebDriver: xdotool types the path into it on the private display.
//
// Prerequisites: `cargo install tauri-driver --locked`, apt `webkit2gtk-driver xvfb xdotool`, a debug app built with
// `npx tauri build --debug --no-bundle` (src-tauri/binaries/engine/ is the frozen sidecar from engine/packaging/build_sidecar.py).
// Only processes started here are stopped, by pid; the display number is a free one, never an existing display.
// Process hygiene: the app (and through it the engine) and WebKitWebDriver are grandchildren of the processes spawned
// here, so the descendants of tauri-driver are recorded as they appear (/proc ppid links, pid + start time) and, with
// anything else that runs on this run's private display, are stopped by pid at the end: SIGTERM, SIGKILL after 3 s.
// SIGINT, SIGTERM and uncaught exceptions run the same cleanup once.
// Test hooks: DESKTOP_STOP_AFTER=<n> fails the run after step n; DESKTOP_FAIL_QUIT=1 makes driver.quit() throw.
import { spawn, spawnSync, execFileSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync, chmodSync, cpSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Builder, By } from 'selenium-webdriver'
import { orbit3d, timings3d } from './perf3d.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const app = resolve(here, '..')
const repo = resolve(app, '..')
const APP_BIN = process.env.COPPEREM_APP || join(app, 'src-tauri', 'target', 'debug', 'em-solver-app')
const SIDECAR = process.env.COPPEREM_SIDECAR || join(app, 'src-tauri', 'target', 'debug', 'engine', 'emsolver')
const SHOTS = join(app, 'test-results', 'desktop')
const PERF = join(SHOTS, 'perf-view3d-desktop.json')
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
const procInfo = (pid) => { try { return readFileSync(`/proc/${pid}/cmdline`, 'latin1').replaceAll('\0', ' ').trim() } catch { return '(gone)' } }

// ---- process tree bookkeeping (Linux /proc) -------------------------------------------------------------------------
/** pid -> { ppid, state, start } for every process, from /proc/<pid>/stat (comm may hold spaces and parens: parse after the last ')'). */
function procTable() {
  const t = new Map()
  for (const d of readdirSync('/proc')) {
    if (!/^\d+$/.test(d)) continue
    try {
      const st = readFileSync(`/proc/${d}/stat`, 'latin1')
      const f = st.slice(st.lastIndexOf(')') + 2).split(' ')
      t.set(Number(d), { ppid: Number(f[1]), state: f[0], start: f[19] })
    } catch { /* gone */ }
  }
  return t
}
/** Every descendant (any depth) of the given root pids, roots excluded. */
function descendants(roots, table = procTable()) {
  const kids = new Map()
  for (const [pid, p] of table) { if (!kids.has(p.ppid)) kids.set(p.ppid, []); kids.get(p.ppid).push(pid) }
  const out = [], todo = [...roots]
  while (todo.length) for (const k of kids.get(todo.pop()) ?? []) { out.push(k); todo.push(k) }
  return out
}
/** pids whose environment says they run on this run's private display (catches orphans that left the tree). */
function onMyDisplay(table) {
  const out = []
  for (const pid of table.keys()) {
    if (pid === process.pid) continue
    try { if (readFileSync(`/proc/${pid}/environ`, 'latin1').split('\0').includes(`DISPLAY=${display}`)) out.push(pid) } catch { /* not ours to read */ }
  }
  return out
}
/** Everything this run owns, remembered by pid and start time so a reused pid is never mistaken for ours. */
const tracked = new Map()
function track(pids, table = procTable()) {
  for (const pid of pids) { const p = table.get(pid); if (p && pid !== process.pid) tracked.set(pid, p.start) }
}
function snapshot() {
  const table = procTable()
  track(descendants(started.map(([, c]) => c.pid), table), table)
  if (display) track(onMyDisplay(table), table)
  track(started.map(([, c]) => c.pid), table)
}
const alive = (pid, table = procTable()) => { const p = table.get(pid); return !!p && p.state !== 'Z' && p.start === tracked.get(pid) }
const sleepSync = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms)
const pidsMatching = (pids, re) => pids.filter((p) => re.test(procInfo(p)))
/** The app: a tracked descendant that runs APP_BIN. The engine processes: its descendants that run the spy wrapper or the frozen sidecar. */
const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const appPids = () => pidsMatching([...tracked.keys()].filter((p) => alive(p)), new RegExp(esc(APP_BIN)))
const engineRe = () => new RegExp(`${esc(work)}|${esc(SIDECAR)}`)
const enginePids = () => {
  snapshot()
  const apps = appPids()
  return pidsMatching(descendants(apps).filter((p) => alive(p)), engineRe())
}

let cleaned = false
/** Stop everything this run started, by pid: SIGTERM, then SIGKILL after 3 s. Runs once; synchronous so signal handlers can use it. */
function cleanup() {
  if (cleaned) return
  cleaned = true
  try { snapshot() } catch { /* best effort */ }
  const live = () => { const t = procTable(); return [...tracked.keys()].filter((p) => alive(p, t)) }
  let pids = live()
  const order = (a) => a.sort((x, y) => y - x) // newest first: children before parents
  for (const p of order(pids)) { try { process.kill(p, 'SIGTERM') } catch { /* gone */ } }
  for (let i = 0; i < 30 && (pids = live()).length; i++) sleepSync(100)
  for (const p of order(pids)) { log(`SIGKILL pid ${p}: ${procInfo(p).slice(0, 80)}`); try { process.kill(p, 'SIGKILL') } catch { /* gone */ } }
  for (let i = 0; i < 20 && live().length; i++) sleepSync(100)
  const left = live()
  log(left.length ? `STILL ALIVE: ${left.join(' ')}` : `stopped ${tracked.size} process(es) started by this run`)
  if (work && !process.env.DESKTOP_KEEP) rmSync(work, { recursive: true, force: true })
  else if (work) log(`kept ${work}`)
}
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { log(`${sig}: cleaning up`); cleanup(); process.exit(130) })
process.on('uncaughtException', (e) => { log(`uncaught: ${e?.stack ?? e}`); cleanup(); process.exit(1) })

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

/** ids of the visible windows on the private display whose title matches `re`. */
function windowsNamed(re) {
  const env = { ...process.env, DISPLAY: display }
  const r = spawnSync('xdotool', ['search', '--onlyvisible', '--class', '.'], { env, encoding: 'utf8' })
  return r.stdout.split('\n').filter(Boolean).filter((id) => re.test(spawnSync('xdotool', ['getwindowname', id], { env, encoding: 'utf8' }).stdout.trim()))
}
const DIALOG = /^(Open|Save|Select)/i

/** Type `path` into the native GTK file chooser that is open on the private display, then confirm and wait until it is gone. */
async function gtkDialog(path) {
  const win = await waitFor('the GTK file dialog to appear (a visible window titled Open/Save/Select on the private display)', () => windowsNamed(DIALOG)[0])
  xdo('windowfocus', '--sync', win)
  await sleep(200)
  xdo('key', '--clearmodifiers', 'ctrl+l')
  // the location entry has the focus once the typed text shows up in the dialog; give GTK a beat to build it, then type
  await sleep(300)
  xdo('type', '--clearmodifiers', '--delay', '15', path)
  await sleep(200)
  xdo('key', '--clearmodifiers', 'Return')
  await waitFor(`the GTK file dialog (window ${win}) to close after typing ${path}`, () => !windowsNamed(DIALOG).includes(win), 15_000)
}

/**
 * Ask window `win` to close as a window manager's close button does: a WM_PROTOCOLS / WM_DELETE_WINDOW client message
 * (xdotool's windowclose destroys the window instead, and Xvfb runs no window manager). libX11 through python ctypes.
 */
function wmClose(win) {
  const py = [
    'import ctypes, sys',
    'x = ctypes.CDLL("libX11.so.6")',
    'x.XOpenDisplay.restype = ctypes.c_void_p; x.XInternAtom.restype = ctypes.c_ulong',
    'x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]',
    'x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]',
    'x.XFlush.argtypes = [ctypes.c_void_p]; x.XCloseDisplay.argtypes = [ctypes.c_void_p]',
    'class CM(ctypes.Structure):',
    '    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),',
    '                ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong), ("format", ctypes.c_int), ("l", ctypes.c_long * 5)]',
    'class EV(ctypes.Union):',
    '    _fields_ = [("xclient", CM), ("pad", ctypes.c_long * 24)]',
    'd = x.XOpenDisplay(None)',
    'assert d, "no display"',
    'w = int(sys.argv[1]); e = EV()',
    'e.xclient.type = 33; e.xclient.display = d; e.xclient.window = w; e.xclient.format = 32',
    'e.xclient.message_type = x.XInternAtom(d, b"WM_PROTOCOLS", 0)',
    'e.xclient.l[0] = x.XInternAtom(d, b"WM_DELETE_WINDOW", 0)',
    'assert x.XSendEvent(d, w, 0, 0, ctypes.byref(e)), "XSendEvent failed"',
    'x.XFlush(d); x.XCloseDisplay(d)',
  ].join('\n')
  execFileSync('python3', ['-c', py, String(win)], { env: { ...process.env, DISPLAY: display }, encoding: 'utf8' })
}

const spyLines = () => (existsSync(join(work, 'rpc.log')) ? readFileSync(join(work, 'rpc.log'), 'utf8').split('\n').filter(Boolean) : [])
const methods = () => spyLines().map((l) => { try { return JSON.parse(l).method } catch { return null } }).filter(Boolean)

async function step(name, fn) {
  const t0 = Date.now()
  try {
    await fn()
    results.push([name, 'ok', Date.now() - t0])
    log(`ok   ${name} (${Date.now() - t0} ms)`)
    snapshot()
    if (process.env.DESKTOP_STOP_AFTER && name.startsWith(`${process.env.DESKTOP_STOP_AFTER}.`)) throw new Error(`stopped after step ${process.env.DESKTOP_STOP_AFTER} (DESKTOP_STOP_AFTER test hook)`)
  } catch (e) {
    results.push([name, 'FAIL', Date.now() - t0, e.message])
    log(`FAIL ${name}: ${e.message}`)
    try { await shot(`fail-${results.length}`) } catch { /* no window to shoot */ }
    throw e
  }
}

async function main() {
  for (const p of [APP_BIN, SIDECAR]) check(existsSync(p), `${p} is missing: build it first (see the header of this file)`)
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
  start('xvfb', 'Xvfb', [display, '-screen', '0', '1920x1080x24', '-nolisten', 'tcp'])
  await waitFor('Xvfb', () => existsSync(`/tmp/.X11-unix/X${dn}`))
  log(`display ${display}, work dir ${work}`)

  const port = 4444 + (dn % 100)
  const env = {
    DISPLAY: display, EMSOLVER_DEV_CMD: spy, WEBKIT_DISABLE_COMPOSITING_MODE: '1', LIBGL_ALWAYS_SOFTWARE: '1',
    GTK_A11Y: 'none', NO_AT_BRIDGE: '1',
  }
  start('tauri-driver', process.env.TAURI_DRIVER || 'tauri-driver', ['--port', String(port), '--native-port', String(port + 1000), '--native-driver', process.env.WEBKIT_DRIVER || '/usr/bin/WebKitWebDriver'], env)
  await waitFor('tauri-driver', async () => (await fetch(`http://127.0.0.1:${port}/status`)).ok)
  snapshot()

  driver = await new Builder().usingServer(`http://127.0.0.1:${port}/`).withCapabilities({
    browserName: 'wry', 'tauri:options': { application: APP_BIN },
  }).build()
  await driver.manage().setTimeouts({ implicit: 0, pageLoad: 60_000, script: 30_000 })
  snapshot()

  try {
    await step('1. launch: status bar Ready with the engine version', async () => {
      const ready = `Ready · engine ${JSON.parse(readFileSync(join(app, 'package.json'), 'utf8')).version}`
      await waitFor(ready, async () => (await statusText()).includes(ready), 60_000)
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

    await step('2b. 3D view of the DC rail: non-blank canvas, no console errors, performance recorded', async () => {
      // console errors and uncaught errors from here on (the step's own record; WebKitWebDriver has no log API)
      await driver.executeScript(() => {
        const w = window
        w.__errs3d = []
        const orig = console.error.bind(console)
        console.error = (...a) => { w.__errs3d.push(a.map(String).join(' ')); orig(...a) }
        w.addEventListener('error', (e) => w.__errs3d.push(`uncaught: ${e.message}`))
        w.addEventListener('unhandledrejection', (e) => w.__errs3d.push(`unhandled rejection: ${e.reason}`))
        performance.clearMarks()
      })
      // the window at 1920x1080 (the performance target of spec §5.2)
      await driver.manage().window().setRect({ x: 0, y: 0, width: 1920, height: 1080 })
      await sleep(500)
      const dcRail = await text('[role=tab][aria-selected=true]') // the Board tab names the active rail
      await clickText('[role=tablist][aria-label="Views"] [role=tab]', /3D view/)
      await waitFor('the 3D view tab', () => exists('[aria-label="3D view"][role="application"] canvas[data-layer="view3d"]'), 30_000)
      const glNote = await text('[role=status][aria-label="3D view status"]')
      check(!/needs WebGL/.test(glNote), `no WebGL in the desktop webview: ${glNote}`)
      await waitFor('the first frame of the 3D scene', () => driver.executeScript(() => performance.getEntriesByName('view3d:first-frame').length > 0), 60_000)
      const rail = await text('[role=toolbar][aria-label="3D view"] select[aria-label="Rail"] option:checked')
      check(rail === '+0V85_CORE', `the 3D view shows ${JSON.stringify(rail)}, not the demo's DC rail +0V85_CORE (tab: ${dcRail})`)
      const note = await text('[role=status][aria-label="3D view status"]')
      check(!/could not be loaded|No rail|Run DC to see current/.test(note), `the 3D view says: ${note}`)
      await sleep(500)
      // non-blank: the canvas as the window shows it (an element screenshot), its luminance variance read in the page
      const png = await (await driver.findElement(By.css('canvas[data-layer="view3d"]'))).takeScreenshot()
      const px = await driver.executeScript(async (b64) => {
        const img = new Image()
        await new Promise((res, rej) => { img.onload = res; img.onerror = rej; img.src = `data:image/png;base64,${b64}` })
        const c = document.createElement('canvas'); c.width = img.width; c.height = img.height
        const g = c.getContext('2d'); g.drawImage(img, 0, 0)
        const d = g.getImageData(0, 0, c.width, c.height).data
        let n = 0, s = 0, s2 = 0, lit = 0
        for (let i = 0; i < d.length; i += 4 * 13) {
          const y = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2]
          n++; s += y; s2 += y * y
          if (Math.abs(d[i] - 0x00) + Math.abs(d[i + 1] - 0x10) + Math.abs(d[i + 2] - 0x23) > 30) lit++
        }
        return { w: c.width, h: c.height, variance: s2 / n - (s / n) ** 2, litShare: lit / n }
      }, png)
      log(`3D canvas ${px.w}x${px.h}: luminance variance ${px.variance.toFixed(1)}, ${(px.litShare * 100).toFixed(1)} % of pixels off the background`)
      check(px.variance > 50 && px.litShare > 0.02, `the 3D canvas looks blank: variance ${px.variance}, lit ${px.litShare}`)
      await shot('2b-view3d')
      // performance: payload, first frame, then a scripted 360° orbit of 60 frames (e2e-desktop/perf3d.mjs)
      const t = await driver.executeScript(timings3d)
      const o = await driver.executeScript(orbit3d, 60)
      const rec = { build: 'desktop (tauri debug build, WebKitGTK on Xvfb)', window: '1920x1080', ...t, orbit: o }
      mkdirSync(SHOTS, { recursive: true })
      writeFileSync(PERF, JSON.stringify(rec, null, 2))
      log(`perf ${JSON.stringify(rec)}`)
      check(t.bytes !== null && t.bytes < 25_000_000, `scene payload ${t.bytes} bytes (cap 25 MB)`)
      check(t.triangles !== null && t.triangles < 300_000, `scene of ${t.triangles} triangles (budget 300 k)`)
      check(t.payloadToFirstFrameMs !== null && t.payloadToFirstFrameMs < 1500, `first frame ${t.payloadToFirstFrameMs} ms after the payload (limit 1.5 s)`)
      const errs = await driver.executeScript(() => window.__errs3d)
      check(errs.length === 0, `console errors on the 3D view:\n${errs.join('\n')}`)
      // back to the Board tab for the steps that follow
      await clickText('[role=tablist][aria-label="Views"] [role=tab]', /^Board/)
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
      const pidsBefore = enginePids()
      check(pidsBefore.length > 0, 'no engine process descends from the app before the restart')
      const mark = methods().length
      await menu('Window', /^Restart engine/)
      await waitFor('the restart to re-open the board', () => methods().slice(mark).includes('board.open'), 60_000)
      await waitFor('Ready after the restart', async () => /Ready · engine 0\.1\.0/.test(await statusText()), 60_000)
      const pidsAfter = enginePids()
      check(pidsAfter.some((p) => !pidsBefore.includes(p)), `no new engine process after the restart (before ${pidsBefore}, after ${pidsAfter})`)
      check(pidsBefore.every((p) => !alive(p)), `the old engine is still running: ${pidsBefore.filter((p) => alive(p))}`)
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
      // The stylesheet of every report names `.verdict.FAIL`, so the page source proves nothing: read the verdict word and
      // the finding ids from the rendered elements of the report window.
      const dom = await waitFor('the report to render in its window', () => driver.executeScript(() => {
        const w = document.querySelector('.verdict .word')
        return w ? { verdict: w.textContent, findings: [...document.querySelectorAll('.finding .n')].map((e) => e.textContent) } : null
      }), 30_000)
      check(dom.verdict === 'FAIL', `the report window's verdict word is ${JSON.stringify(dom.verdict)}, not FAIL`)
      check(dom.findings.includes('IR-001'), `the report window lists no finding IR-001: ${JSON.stringify(dom.findings)}`)
      await shot('5-report')
      await driver.close() // the report window only
      await driver.switchTo().window(main)
      check(existsSync(join(work, 'report.html')), 'the report file was not written')
      // and the file itself: verdict word element, and IR-001 inside the Findings section (not the stylesheet)
      const html = readFileSync(join(work, 'report.html'), 'utf8')
      check(/<div class="word">FAIL<\/div>/.test(html), 'report.html: the verdict word is not FAIL')
      const findings = html.slice(html.indexOf('<h2>Findings</h2>'), html.indexOf('<h2>Warnings</h2>'))
      check(/<span class="n">IR-001<\/span>/.test(findings), 'report.html: no finding IR-001 in the Findings section')
      check(methods().includes('report.export'), 'the spy saw no report.export')
    })

    await step('6. unsaved changes: the window close asks first, and Cancel keeps the window and the edit (I7)', async () => {
      const sinks = () => driver.executeScript(() => document.querySelectorAll('section[aria-label="Analysis setup"] input[aria-label$=" ref"][aria-label^="Sink"]').length)
      const n = await sinks()
      await clickText('section[aria-label="Analysis setup"] button', /Add sink/)
      await waitFor('a new sink row', async () => (await sinks()) === n + 1, 10_000)
      await waitFor('the toolbar to say the project has unsaved changes', async () => /· unsaved changes/.test(await driver.executeScript(() => document.body.textContent ?? '')), 10_000)
      const win = await waitFor('the main window on the private display', () => windowsNamed(/CopperEM/)[0])
      wmClose(win)
      await waitFor('the Unsaved changes dialog', async () => /Unsaved changes/.test(await text('[role=dialog][aria-modal=true]')), 15_000)
      await shot('6-unsaved')
      await clickText('[role=dialog][aria-modal=true] button', /^Cancel$/)
      await sleep(1000)
      check(windowsNamed(/CopperEM/).includes(win), 'the window closed after Cancel')
      check(!(await exists('[role=dialog][aria-modal=true]')), 'the dialog is still up after Cancel')
      check((await sinks()) === n + 1, 'the edit (the added sink) was lost after Cancel')
      check(appPids().length > 0, 'the app exited after Cancel')
    })

    await step('7. close: Discard closes the window; no app and no engine process of this run is left', async () => {
      const apps = appPids(), engines = enginePids()
      check(apps.length > 0, 'no app process of this run was found before close')
      check(engines.length > 0, 'no engine process descends from the app before close')
      wmClose(windowsNamed(/CopperEM/)[0])
      await waitFor('the Unsaved changes dialog', async () => /Unsaved changes/.test(await text('[role=dialog][aria-modal=true]')), 15_000)
      // clicked a beat after the script returns: the window closes and the app exits under the click, which would leave a
      // WebDriver click command without a reply
      const found = await driver.executeScript(() => {
        const b = [...document.querySelectorAll('[role=dialog][aria-modal=true] button')].find((e) => e.textContent === 'Discard')
        if (b) setTimeout(() => b.click(), 200)
        return !!b
      })
      check(found, 'the Unsaved changes dialog has no Discard button')
      driver = null // the last window closes and the app exits: the session goes with it
      // only this run's own processes count: the app pids and the engine pids recorded above, not any emsolver on the host
      await waitFor('the app and its engine processes to be gone', () => [...apps, ...engines].every((p) => !alive(p)), 20_000)
    })
  } finally {
    if (driver) {
      try {
        if (process.env.DESKTOP_FAIL_QUIT) throw new Error('driver.quit() failed (DESKTOP_FAIL_QUIT test hook)')
        await driver.quit()
      } catch (e) { log(`driver.quit(): ${e.message}`) }
    }
  }
}

let failed = false
try { await main() } catch (e) { failed = true; log(`stopped: ${e.message}`) } finally { cleanup() }
console.log('\n' + results.map(([n, s, ms, e]) => `${s.padEnd(4)} ${n} (${ms} ms)${e ? `\n     ${e}` : ''}`).join('\n'))
console.log(failed || results.some((r) => r[1] !== 'ok') ? '\nDESKTOP E2E: FAILED' : `\nDESKTOP E2E: ${results.length} steps passed`)
process.exit(failed ? 1 : 0)
