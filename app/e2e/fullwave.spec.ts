import { test, expect, type Page } from '@playwright/test'
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { FAKE_FW_FLAG, FakeFullwave } from '../src/engine/fakeTransport'
import { fmtEng } from '../src/plots/axes'
import { DEMO, noPageScroll, openDemo, runAll, wrapped } from './helpers'
import { shot } from './shots'

// The PDN tab's full-wave check (Task 23b) in the real app on the real engine, with the engine's `pdn.fullwave.*` answered
// by the fake (src/engine/fakeTransport.ts FakeFullwave, docs/rpc.md's shapes), and `pdn.result` with a `fw_job_id` as the
// engine answers it: the real engine's result of the PDN job with the fake's check applied (FakeFullwave.apply). Every
// other call reaches the real engine unchanged. A check's result is held until the test releases it, so its progress can
// be read while it runs.

const WS = /:8765/

/** The fake full-wave methods on the app's engine connection; `hold` keeps each check's result until `release()`. */
async function fakeFullwave(page: Page) {
  const sent: { method: string; params: any }[] = []
  let send: (o: unknown) => void = () => {}
  const fake = new FakeFullwave((n) => send({ jsonrpc: '2.0', ...n }))
  const held: (() => void)[] = []
  const ctl = { fake, sent, hold: false, release() { for (const r of held.splice(0)) r() }, notify: (params: unknown) => send({ jsonrpc: '2.0', method: 'pdn.fullwave.progress', params }) }
  await page.routeWebSocket(WS, (ws) => {
    const server = ws.connectToServer()
    send = (o) => ws.send(JSON.stringify(o))
    const answers = fake.answers()
    const applying = new Map<unknown, { job_id: string; fw_job_id: string }>() // pdn.result calls with a fw_job_id, by id
    server.onMessage((m) => {
      const r = JSON.parse(String(m))
      const p = r.id !== undefined && r.id !== null ? applying.get(r.id) : undefined
      if (!p) { ws.send(m); return }
      applying.delete(r.id)
      if (r.error) { ws.send(m); return }
      try { send({ jsonrpc: '2.0', id: r.id, result: fake.apply(r.result, p) }) } catch (e: any) {
        send({ jsonrpc: '2.0', id: r.id, error: { code: e.code ?? -32603, message: String(e.message ?? e) } })
      }
    })
    ws.onMessage((m) => {
      const q = JSON.parse(String(m))
      if (q.method === 'pdn.result' && q.params?.fw_job_id !== undefined) {
        // the engine's result of the PDN job, then the fake's check applied to it as the engine applies one
        sent.push({ method: q.method, params: q.params })
        applying.set(q.id, q.params)
        server.send(JSON.stringify({ ...q, params: { job_id: q.params.job_id } }))
        return
      }
      if (typeof q.method !== 'string' || !q.method.startsWith('pdn.fullwave.')) { server.send(m); return }
      sent.push({ method: q.method, params: q.params })
      const reply = () => {
        try { send({ jsonrpc: '2.0', id: q.id, result: answers[q.method](q.params) }) } catch (e: any) {
          send({ jsonrpc: '2.0', id: q.id, error: { code: e.code ?? -32603, message: String(e.message ?? e) } })
        }
      }
      if (q.method === 'pdn.fullwave.result' && ctl.hold) held.push(reply)
      else reply()
    })
  })
  return ctl
}

/**
 * A full check's result that follows the real 2D curve on screen (the sign-off port's |Z|): the full-wave is the 2D
 * curve 1 % up in frequency and 10 % up in |Z|, from the Standard preset's f_lo; its comparison is worked out from the
 * two curves over §6.6's band [f_lo, 3 f_max] (f_max 100 MHz on the demo), off ±8 % of every 2D peak and dip, so the
 * table, the verdict and the plot agree with each other.
 */
async function followsTheModel(page: Page, fLo: number) {
  const { f, z } = await page.evaluate(() => {
    const r = (window as any).__emsolver.store.getState().pdn.result
    return { f: r.f as number[], z: r.z as number[] }
  })
  const at = (x: number) => { // |Z| of the 2D curve at x, log-log between its samples
    const i = Math.max(1, Math.min(f.length - 1, f.findIndex((v) => v >= x)))
    const t = Math.log(x / f[i - 1]) / Math.log(f[i] / f[i - 1])
    return Math.exp(Math.log(z[i - 1]) + t * (Math.log(z[i]) - Math.log(z[i - 1])))
  }
  const shift = 1.01, gain = 1.1, top = 3e8
  const fw = f.filter((x) => x >= fLo && x <= 1e9)
  const zfw = fw.map((x) => at(x / shift) * gain)
  const turns = f.map((x, i) => (i > 0 && i < f.length - 1 && (z[i] - z[i - 1]) * (z[i + 1] - z[i]) < 0 ? x : 0)).filter((x) => x > 0)
  const peaks = f.map((x, i) => (i > 0 && i < f.length - 1 && z[i] > z[i - 1] && z[i] > z[i + 1] && x >= fLo && x <= top ? x : 0)).filter((x) => x > 0)
  let max_db = 0, at_hz = fLo
  fw.forEach((x, i) => {
    if (x > top || turns.some((t) => Math.abs(x / t - 1) < 0.08)) return
    const d = Math.abs(20 * Math.log10(zfw[i] / at(x)))
    if (d > max_db) { max_db = d; at_hz = x }
  })
  const pairs = peaks.map((p) => [p, p * shift, shift - 1] as [number, number, number])
  return {
    f: fw, z_fw: zfw, f_lo_hz: fLo,
    comparison: {
      peaks: pairs, max_db, at_hz, passed: max_db <= 2 && pairs.every((q) => Math.abs(q[2]) <= 0.03), causes: [], band: [fLo, top] as [number, number],
      judged: [fLo, top] as [number, number], worst: 'Z_in at U1', peak_tol: 0.03, db_tol: 2, compared: true, reason: '',
    },
  }
}

/** A button of the check's control bar (the main toolbar has a Run all of its own). */
const fwButton = (page: Page, name: string) => page.getByRole('toolbar', { name: 'Full-wave controls' }).getByRole('button', { name, exact: true })

async function openCheck(page: Page, query = '') {
  await openDemo(page, DEMO, query)
  await runAll(page)
  await page.getByRole('tab', { name: /PDN impedance/ }).click()
  await page.getByRole('tab', { name: 'Full-wave check' }).click()
  await expect(page.getByRole('region', { name: 'Full-wave setup' })).toBeVisible()
}

/** Cells and lines of the panel that are cut by their box without an ellipsis, or stand outside their pane. */
async function cut(page: Page) {
  const { checked, out } = await page.evaluate(() => {
    const out: string[] = []
    let checked = 0
    for (const pane of document.querySelectorAll('[data-fullwave-panel] section')) {
      const p = pane.getBoundingClientRect()
      for (const el of pane.querySelectorAll('td, th, [data-nowrap], li')) {
        const cs = getComputedStyle(el), b = el.getBoundingClientRect()
        if (b.width === 0) continue
        checked++
        const clipped = el.scrollWidth > el.clientWidth + 1 && (el.tagName === 'TH' || (cs.textOverflow !== 'ellipsis' && cs.overflow !== 'visible'))
        const outside = b.right > p.left + (pane as HTMLElement).clientWidth + 1 || b.left < p.left - 1
        const tall = (el.tagName === 'TD' || el.tagName === 'TH') && b.height > 23
        if (clipped || outside || tall) out.push(`${el.tagName} ${(el.textContent ?? '').slice(0, 40)}${clipped ? ' clipped' : ''}${outside ? ' outside' : ''}${tall ? ' tall' : ''}`)
      }
    }
    return { checked, out }
  })
  expect(checked).toBeGreaterThan(10) // the check saw the panel's cells and lines
  return out
}

test.describe('Task 23b: the full-wave check at 1600 x 1000 (device scale 2)', () => {
  test.use({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 })

  test('the built-in openEMS is ready without setup', async ({ page }) => {
    const fw = await fakeFullwave(page)
    fw.fake.openems = { found: true, path: '/usr/lib/CopperEM/openems/openEMS', version: 'v0.37.0', builtin: true, builtin_available: true }
    await openCheck(page)
    await expect(page.getByLabel('openEMS status')).toContainText('built in')
    await expect(fwButton(page, 'Estimate')).toBeEnabled()
    expect(await cut(page)).toEqual([])
    fw.fake.openems = { found: true, path: '/home/someone/a/long/way/down/to/openems/bin/openEMS', version: 'v0.38.0', builtin: false, builtin_available: true }
    await page.getByRole('button', { name: 'Change…' }).click()
    await page.getByRole('dialog').getByLabel('Path').fill('/home/someone/a/long/way/down/to/openems/bin/openEMS')
    await page.getByRole('dialog').getByLabel('Path').press('Enter')
    await expect(page.getByRole('button', { name: 'Use built-in' })).toBeVisible()
    expect(await cut(page)).toEqual([])
  })

  test('locate, estimate, pick a preset, run, progress, result verdict', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    const fw = await fakeFullwave(page)
    fw.fake.openems = { found: false, path: null, version: null }
    await openCheck(page)

    // not found: what to do; Locate… asks for the path and the engine remembers it
    const status = page.getByLabel('openEMS status')
    await expect(status).toContainText('openEMS not found')
    await expect(page.getByLabel('openEMS help')).toContainText('install CopperEM again')
    await expect(fwButton(page, 'Estimate')).toBeDisabled()
    expect(await wrapped(page)).toEqual([])
    fw.fake.openems = { found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' }
    await page.getByRole('button', { name: 'Locate…' }).click()
    await page.getByRole('dialog').getByLabel('Path').fill('/opt/openems/bin/openEMS')
    await page.getByRole('dialog').getByLabel('Path').press('Enter')
    await expect(status).toContainText('v0.37.0')
    await expect(status).toContainText('/opt/openems/bin/openEMS')
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.locate').at(-1)!.params).toEqual({ path: '/opt/openems/bin/openEMS', remember: true })
    await expect(page.getByLabel('openEMS help')).toHaveCount(0)

    // estimate: a row per preset, the default preselected, its labels
    await fwButton(page, 'Estimate').click()
    const presets = page.getByRole('table', { name: 'Mesh presets' })
    await expect(presets.locator('tbody tr')).toHaveCount(3)
    const job = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.jobId)
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.estimate').at(-1)!.params).toEqual({ job_id: job, mode: 'quick' })
    await expect(presets.getByRole('radio', { name: 'Standard' })).toBeChecked()
    await expect(presets.locator('tr[data-preset="fine"]')).toContainText('over limit')
    await expect(presets.locator('tr[data-preset="fast"]')).toContainText('UNVALIDATED')
    await expect(presets.getByRole('columnheader')).toHaveText(['Preset', 'Wall time (min)', 'Cells', 'Runs', 'Cached', 'f_lo (MHz)', 'Status'])
    // pick one over the limit: where it would stop; then back to Standard
    await presets.getByRole('radio', { name: 'Fine' }).check()
    await expect(page.getByTestId('fullwave-message')).toHaveText('Fine does not fit the 45 min limit: the check will stop at the limit and be valid only above 26.1 MHz')
    await presets.getByRole('radio', { name: 'Standard' }).check()

    // run: progress with run i of n, the bar and the ETA; then past the estimate
    fw.hold = true
    await fwButton(page, 'Run').click()
    const progress = page.getByTestId('fullwave-progress')
    await expect(progress).toContainText('Run 1 of 1')
    await expect(progress).toContainText('U1 excited')
    await expect(progress).toContainText('ETA 11 min')
    await expect(progress.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50')
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.run').at(-1)!.params).toEqual({ job_id: job, mode: 'quick', preset: 'standard', time_limit_s: 2700 })
    fw.notify({ fw_job_id: 'fw1', preset: 'standard', phase: 'run', run: 1, runs: 1, excite: 'U1', step: 60_000, steps: 104_000, eta_s: null, cached: false })
    await expect(progress).toContainText('past the estimate')
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    await shot(page, 'task-23-fullwave-progress')

    // the result: PASS, the comparison table, the sign-off note
    fw.hold = false
    fw.release()
    const verdict = page.getByTestId('fullwave-verdict')
    await expect(verdict).toHaveText('PASS')
    await expect(page.getByTestId('fullwave-head')).toContainText('Quick check · Standard mesh')
    const cmp = page.getByRole('table', { name: 'Full-wave comparison' })
    await expect(cmp.locator('tbody tr')).toHaveCount(3)
    await expect(cmp.locator('tbody tr').first()).toHaveText(/31\.2\s*31\.8\s*\+1\.92/)
    await expect(page.getByTestId('fullwave-signoff')).toHaveText('2D signs off; a disagreement is a warning')
    await expect(progress).toHaveCount(0)
    // applied to the sign-off as the engine does (pdn.result with its fw_job_id): a quick check keeps the 2D curve
    expect(fw.sent.filter((s) => s.method === 'pdn.result').at(-1)!.params).toEqual({ job_id: job, fw_job_id: 'fw1' })
    await page.waitForFunction(() => !!(window as any).__emsolver.store.getState().fullwave.applied)
    expect(await page.evaluate(() => { const s = (window as any).__emsolver.store.getState(); return s.fullwave.applied.z.every((v: number, i: number) => v === s.pdn.result.z[i]) })).toBe(true)

    // docked layout: no page scroll, nothing wraps or is cut, every cell one line
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    // no empty unpanelled space: the two panes fill the dock strip side by side
    const fill = await page.evaluate(() => {
      const root = document.querySelector('[data-fullwave-panel]')!.getBoundingClientRect()
      const [a, b] = [...document.querySelectorAll('[data-fullwave-panel] > section')].map((e) => e.getBoundingClientRect())
      return { w: Math.abs(a.width + b.width - root.width), h: Math.abs(a.height - root.height) + Math.abs(b.height - root.height) }
    })
    expect(fill.w).toBeLessThan(1); expect(fill.h).toBeLessThan(1)
    await shot(page, 'task-23-fullwave-quick')

    // a full check: Full, then a 5 h limit (re-estimates); its default; its curve joins the plot and the sign-off
    await page.getByRole('radiogroup', { name: 'Check mode' }).getByRole('radio', { name: 'Full' }).click()
    await expect(presets.locator('tr[data-preset="standard"]')).toContainText('over limit')
    await expect(page.getByTestId('fullwave-message')).toContainText('no validated preset fits the time limit')
    await expect(fwButton(page, 'Run')).toBeDisabled()
    const limit = page.getByLabel('Time limit (min)')
    await limit.fill('300')
    await limit.press('Enter')
    await expect(presets.getByRole('radio', { name: 'Standard' })).toBeChecked()
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.estimate').at(-1)!.params).toEqual({ job_id: job, mode: 'full', time_limit_s: 18000 })
    await expect(presets.locator('tr[data-preset="standard"]')).toContainText('default')
    fw.fake.result = await followsTheModel(page, 11.8e6)
    await fwButton(page, 'Run').click()
    await expect(verdict).toHaveText('PASS')
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.run').at(-1)!.params).toEqual({ job_id: job, mode: 'full', preset: 'standard', time_limit_s: 18000 })
    await expect(page.getByTestId('fullwave-head')).toContainText('Full check · Standard mesh')
    await expect(page.getByTestId('fullwave-signoff')).toHaveText('Sign-off uses the worse of 2D and full-wave above 11.8 MHz')
    await expect(page.getByText('Full-wave (openEMS)')).toBeVisible() // the plot's legend: the curve is drawn
    // the full check signs off (spec §7.3): the result of the PDN job with the check applied is the worse of 2D and
    // full-wave from f_lo up; the plot draws it apart from both curves, and its markers and findings are the sign-off's
    expect(fw.sent.filter((s) => s.method === 'pdn.result').at(-1)!.params).toEqual({ job_id: job, fw_job_id: 'fw2' })
    await expect(page.locator('[data-legend]').getByText('Sign-off: worse of 2D and full-wave')).toBeVisible()
    await expect(page.locator('[data-legend]').getByText('U1 · plane model (2D)')).toBeVisible()
    const signoff = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState(), a = s.fullwave.applied, d = s.pdn.result
      const fmax = (r: any) => r.findings.find((x: any) => x.rule === 'PDN-FMAX')
      return { m2: [d.markers.M2, a.markers.M2], fmax: [fmax(d), fmax(a)], used: a.fullwave.used, stale: a.fullwave.stale }
    })
    expect(signoff.used).toBe(true); expect(signoff.stale).toBe(false)
    expect(signoff.m2[1][1]).toBeGreaterThan(signoff.m2[0][1]) // M2 at f_max: the full-wave's, 10 % over the 2D's
    expect(signoff.fmax[1].value).not.toBe(signoff.fmax[0].value)
    const fmaxRow = page.locator(`[data-finding="${signoff.fmax[1].id}"]`)
    await expect(fmaxRow).toContainText(signoff.fmax[1].value)
    await expect(fmaxRow).not.toContainText(signoff.fmax[0].value)
    await page.getByRole('tab', { name: 'Markers', exact: true }).click()
    await expect(page.getByRole('table', { name: 'Markers' }).locator('tr', { hasText: 'M2' })).toContainText(fmtEng(signoff.m2[1][1], 'Ω'))
    await page.getByRole('tab', { name: 'Full-wave check' }).click()
    // the findings list shows the PDN findings the check changed (the list scrolls in its own panel, never the page)
    await fmaxRow.evaluate((e) => {
      const box = e.closest('table')!.parentElement!, head = e.closest('table')!.querySelector('thead')!.getBoundingClientRect().height
      box.scrollTop += e.getBoundingClientRect().top - box.getBoundingClientRect().top - head
    })
    // the head's facts fit at this size (their ellipsis is for smaller windows)
    expect(await page.getByTestId('fullwave-facts').evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    await page.mouse.move(0, 0)
    await page.waitForTimeout(200)
    await shot(page, 'task-23-fullwave-panel')

    // a check that flags: its causes
    fw.fake.result = { comparison: FAKE_FW_FLAG }
    await page.getByRole('radiogroup', { name: 'Check mode' }).getByRole('radio', { name: 'Quick' }).click()
    await expect(presets.getByRole('radio', { name: 'Fine' })).toBeChecked() // quick at 5 h: the finest validated that fits
    await fwButton(page, 'Run').click()
    await expect(verdict).toHaveText('FLAG')
    await expect(page.getByTestId('fullwave-head')).toContainText('Quick check · Fine mesh')
    await expect(page.getByRole('list', { name: 'Likely causes' }).getByRole('listitem')).toHaveCount(2)
    // a quick check does not sign off: the 2D curve does, its disagreement a warning finding; the sign-off curve goes
    await expect(page.getByTestId('fullwave-signoff')).toHaveText('2D signs off; a disagreement is a warning')
    await expect(page.locator('[data-finding]', { hasText: 'Full-wave and 2D disagree: a resonance at 241 MHz only the 2D model has' })).toHaveCount(1)
    await expect(page.locator('[data-legend]').getByText('Sign-off: worse of 2D and full-wave')).toHaveCount(0)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    await shot(page, 'task-23-fullwave-flag')
    expect(errors).toEqual([])
  })

  test('run then cancel: the engine is asked at once and the check says cancelled', async ({ page }) => {
    const fw = await fakeFullwave(page)
    await openCheck(page)
    await fwButton(page, 'Estimate').click()
    await expect(page.getByRole('table', { name: 'Mesh presets' }).getByRole('radio', { name: 'Standard' })).toBeChecked()
    fw.hold = true
    await fwButton(page, 'Run').click()
    await expect(page.getByTestId('fullwave-progress')).toContainText('Run 1 of 1')
    await fwButton(page, 'Cancel').click()
    // the engine answers the cancel at once but holds its one-check slot until the check has ended: Cancelling…, no Run
    await expect(page.getByTestId('fullwave-progress')).toContainText('Cancelling…')
    expect(fw.sent.filter((s) => s.method === 'pdn.fullwave.cancel').map((s) => s.params)).toEqual([{ fw_job_id: 'fw1' }])
    await expect(fwButton(page, 'Run')).toBeDisabled()
    await expect(fwButton(page, 'Run')).toHaveAttribute('title', 'cancelling: the engine is ending the check')
    await expect(fwButton(page, 'Cancel')).toBeDisabled()
    await expect(page.getByTestId('fullwave-verdict')).toHaveCount(0)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    fw.hold = false
    fw.release() // the engine's answer to the waiting result: 1008 cancelled, the check has ended
    await expect(page.getByTestId('fullwave-verdict')).toHaveText('Cancelled')
    await expect(page.getByRole('region', { name: 'Full-wave result' })).toContainText('Runs finished before the cancel stay cached: the next check of the same model runs only the others')
    await expect(page.getByTestId('fullwave-signoff')).toHaveText('2D signs off: a cancelled check is never applied')
    await expect(page.getByTestId('fullwave-progress')).toHaveCount(0)
    await expect(fwButton(page, 'Run')).toBeEnabled()
    // the engine takes the next check: the fake held its slot until the cancelled one ended, as the engine does
    await fwButton(page, 'Run').click()
    await expect(page.getByTestId('fullwave-verdict')).toHaveText('PASS')
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
  })
})

// The real engine end to end: a second dev bridge (port 8766) whose engine is `emsolver serve` with openEMS being the
// engine tests' fake executable (engine/tests/test_fullwave_runner.py FAKE, every port 1 ohm on its own: "diag:0.999",
// a 10 ps step), with the patches the engine's own RPC tests make (tests/test_rpc_fullwave.py: openEMS timed at 1000
// MC/s, the ring-down polled every 50 ms), and its settings and caches in a temporary folder.
const APP = fileURLToPath(new URL('..', import.meta.url))
const ROOT = path.resolve(APP, '..')
const ENGINE = String.raw`import os, sys
work = os.environ["E2E_FW_WORK"]
sys.path[:0] = [os.path.join(os.environ["E2E_FW_ROOT"], d) for d in ("engine/tests", "validation")]
from pathlib import Path
from fake_exe import make_exe
from test_fullwave_runner import FAKE, probe_at
os.makedirs(os.path.join(work, "bin"), exist_ok=True)
exe = str(make_exe(Path(work, "bin", "openEMS"), FAKE.format()))  # openEMS.exe on Windows
for k in ("starts.log", "setups.log"):
    open(os.path.join(work, k), "w").close()
os.environ.update(FAKE_OEMS_LOG=os.path.join(work, "starts.log"), FAKE_OEMS_SETUP_LOG=os.path.join(work, "setups.log"),
                  FAKE_OEMS_PIDS=os.path.join(work, "pids.txt"), FAKE_OEMS="diag:0.999", FAKE_OEMS_DT="1e-11",
                  XDG_CACHE_HOME=os.path.join(work, "xdg"), XDG_CONFIG_HOME=os.path.join(work, "cfg"), EMSOLVER_OPENEMS=exe)
from emsolver.pdn.fullwave import runner
runner.WATCH_S, runner.ABORT_GRACE_S, runner.SETUP_S_PER_CELL = 0.05, 1.0, 1e-7
runner.probe_run = probe_at(1000.0)
from emsolver.cli import main
sys.exit(main(["serve"]))
`

test.describe('Task 23b: the full-wave check on the real engine (a fake openEMS)', () => {
  test.use({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 })
  let bridge: ChildProcess | undefined
  let work = ''

  test.beforeAll(async () => {
    work = mkdtempSync(path.join(tmpdir(), 'copperem-fw-e2e-'))
    const engine = path.join(work, 'engine.py')
    writeFileSync(engine, ENGINE)
    bridge = spawn(process.execPath, [path.join(APP, 'dev', 'bridge.mjs'), '--port', '8766'], {
      cwd: APP, stdio: ['ignore', 'pipe', 'inherit'],
      env: { ...process.env, EMSOLVER_ARGS: JSON.stringify(['-I', engine]), E2E_FW_WORK: work, E2E_FW_ROOT: ROOT },
    })
    await new Promise<void>((resolve, reject) => {
      let out = ''
      bridge!.stdout!.on('data', (d) => { out += d; if (out.includes('bridge listening')) resolve() })
      bridge!.on('exit', (code) => reject(new Error(`the full-wave e2e bridge exited: ${code}`)))
    })
  })
  test.afterAll(() => {
    bridge?.kill()
    if (work) rmSync(work, { recursive: true, force: true })
  })

  test('locate, estimate, run and result from the engine', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    await openCheck(page, '&bridge=8766')
    const status = page.getByLabel('openEMS status')
    await expect(status).toContainText('v0.37.0')
    await expect(status).toContainText(path.join(work, 'bin', 'openEMS'))

    await fwButton(page, 'Estimate').click()
    const presets = page.getByRole('table', { name: 'Mesh presets' })
    await page.waitForFunction(() => { const f = (window as any).__emsolver.store.getState().fullwave; return !!f.estimate || !!f.estimateError }, null, { timeout: 60_000 })
    const e = await page.evaluate(() => (window as any).__emsolver.store.getState().fullwave.estimate)
    expect(e).toBeTruthy()
    expect(e.presets.map((r: any) => r.preset)).toEqual(['fast', 'standard', 'fine'])
    expect(e.time_limit_s).toBe(2700)
    await expect(page.getByLabel('Time limit (min)')).toHaveValue('45')
    // the engine's numbers, as the table shows them
    const fine = e.presets.find((r: any) => r.preset === 'fine')
    await expect(presets.locator('tr[data-preset="fine"] td').nth(2)).toHaveText(fine.cells >= 1e6 ? `${(fine.cells / 1e6).toPrecision(3)} M` : /k$/)
    const NAMES: Record<string, string> = { fast: 'Fast', standard: 'Standard', fine: 'Fine' }
    expect(e.default).not.toBeNull() // every preset fits 45 min at the fake's pace: the finest validated one is preselected
    await expect(presets.getByRole('radio', { name: NAMES[e.default] })).toBeChecked()
    await expect(page.getByTestId('fullwave-message')).toHaveText(e.why)

    await fwButton(page, 'Run').click()
    const verdict = page.getByTestId('fullwave-verdict')
    await expect(verdict).toHaveText(/^(PASS|FLAG|NOT COMPARED)$/, { timeout: 120_000 })
    const r = await page.evaluate(() => (window as any).__emsolver.store.getState().fullwave.result)
    expect(r.mode).toBe('quick')
    expect(r.preset).toBe(e.default)
    await expect(verdict).toHaveText(!r.comparison?.compared ? 'NOT COMPARED' : r.comparison.passed ? 'PASS' : 'FLAG')
    await expect(page.getByTestId('fullwave-signoff')).toHaveText('2D signs off; a disagreement is a warning')
    if (r.comparison?.compared && !r.comparison.passed && r.comparison.causes.length)
      await expect(page.getByRole('list', { name: 'Likely causes' }).getByRole('listitem')).toHaveCount(r.comparison.causes.length)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    await shot(page, 'task-23-fullwave-real-engine')

    // a full check on the engine: every port excited, the full-wave Z_in; the engine applies it to the PDN job's result
    // (pdn.result with its fw_job_id) and the findings, markers and verdict are the sign-off curve's
    const before = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result.findings.map((f: any) => `${f.id} ${f.rule} ${f.value}`))
    await page.getByRole('radiogroup', { name: 'Check mode' }).getByRole('radio', { name: 'Full' }).click()
    await page.waitForFunction(() => (window as any).__emsolver.store.getState().fullwave.estimate?.mode === 'full', null, { timeout: 60_000 })
    const ef = await page.evaluate(() => (window as any).__emsolver.store.getState().fullwave.estimate)
    expect(ef.default).not.toBeNull()
    await expect(presets.getByRole('radio', { name: NAMES[ef.default] })).toBeChecked()
    await fwButton(page, 'Run').click()
    await expect(page.getByTestId('fullwave-head')).toContainText('Full check', { timeout: 120_000 })
    await page.waitForFunction(() => { const f = (window as any).__emsolver.store.getState().fullwave; return !!f.applied || !!f.notApplied }, null, { timeout: 60_000 })
    const full = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState()
      return { r: s.fullwave.result, a: s.fullwave.applied, notApplied: s.fullwave.notApplied, m2: s.pdn.result.markers.M2 }
    })
    expect(full.notApplied).toBeUndefined()
    expect(full.a.fullwave).toMatchObject({ fw_job_id: full.r.fw_job_id, mode: 'full', stale: false, used: full.r.used })
    const after = full.a.findings.map((f: any) => `${f.id} ${f.rule} ${f.value}`)
    expect(after).not.toEqual(before) // the findings change with the check
    if (full.r.used) {
      await expect(page.getByTestId('fullwave-signoff')).toHaveText(`Sign-off uses the worse of 2D and full-wave above ${fmtEng(full.r.f_lo_hz, 'Hz')}`)
      await expect(page.locator('[data-legend]').getByText('Sign-off: worse of 2D and full-wave')).toBeVisible()
      expect(full.a.markers.M2[1]).toBeGreaterThanOrEqual(full.m2[1])
    }
    for (const f of full.a.findings) await expect(page.locator(`[data-finding="${f.id}"]`)).toContainText(f.title)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cut(page)).toEqual([])
    expect(errors).toEqual([])
  })
})
