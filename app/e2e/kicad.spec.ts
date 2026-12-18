import { test, expect, type Page } from '@playwright/test'
import { execFile, spawn, type ChildProcess } from 'node:child_process'
import { copyFile, mkdtemp, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { settle } from './helpers'
import { shot } from './shots'

// The app in Chrome, the dev bridge (`/link` runs `emsolver link`) and real KiCad 10.0.9 in the rig (tools/kicad-rig), driven
// on KiCad's side by kicadHelper.py (kipy: read and set KiCad's selection, move a track; rig only, never product code).
// Runs only with EMSOLVER_KICAD_RIG=1 (playwright.config.ts leaves this file out otherwise): it needs Docker, Xvfb and the
// pinned KiCad image. The link connects with no token (the rig's KiCad accepts a client that sends none), so no token
// exists anywhere in this test. Screenshots: test-results/shots/kicad-*.png.

const RIG = process.env.EMSOLVER_KICAD_RIG === '1'
test.skip(!RIG, 'needs the real KiCad rig (set EMSOLVER_KICAD_RIG=1)')

const APP = fileURLToPath(new URL('..', import.meta.url))
const PY = process.env.EMSOLVER_PY
  || path.join(APP, '..', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const HELPER = fileURLToPath(new URL('./kicadHelper.py', import.meta.url))
const DEMO10 = fileURLToPath(new URL('../../examples/demo-kicad10/', import.meta.url))
const SHOTS = fileURLToPath(new URL('../test-results/shots/', import.meta.url))
const VERSION = '10.0.9'

interface Rig { socket: string; display: string; board: string }
interface KicadItem { uuid: string; kind: string; ref?: string }

/** One kicadHelper.py subcommand; its JSON answer. */
async function helper<T>(...args: string[]): Promise<T> {
  const { stdout } = await promisify(execFile)(PY, [HELPER, ...args], { timeout: 60_000 })
  return JSON.parse(stdout) as T
}

/** Starts the rig on `board` (its folder mounted at its own path, so KiCad's board path is the app's) and waits for its API. */
function startRig(board: string): Promise<{ proc: ChildProcess; rig: Rig }> {
  return new Promise((resolve, reject) => {
    const proc = spawn(PY, [HELPER, 'rig', board], { stdio: ['pipe', 'pipe', 'inherit'] })
    let buf = ''
    const fail = (why: string) => { proc.kill(); reject(new Error(why)) }
    const timer = setTimeout(() => fail('the KiCad rig was not ready within 300 s'), 300_000)
    proc.on('exit', (code) => { clearTimeout(timer); reject(new Error(`the KiCad rig exited (${code}) before it was ready`)) })
    proc.stdout!.setEncoding('utf8')
    proc.stdout!.on('data', (chunk: string) => {
      buf += chunk
      const nl = buf.indexOf('\n')
      if (nl < 0) return
      clearTimeout(timer)
      try { resolve({ proc, rig: JSON.parse(buf.slice(0, nl)) as Rig }) } catch (e) { fail(`the KiCad rig said ${buf.slice(0, nl)}`) }
    })
  })
}

/** Closes the rig's stdin (it stops KiCad and exits), or kills it after 90 s. */
function stopRig(proc: ChildProcess): Promise<void> {
  return new Promise((resolve) => {
    if (proc.exitCode !== null) return resolve()
    const t = setTimeout(() => { proc.kill('SIGTERM'); resolve() }, 90_000)
    proc.on('exit', () => { clearTimeout(t); resolve() })
    proc.stdin!.end()
  })
}

/** The app's store state, read in the page (DEV builds expose it as `window.__emsolver`). */
function state<T>(page: Page, read: (s: any) => T): Promise<T> {
  return page.evaluate(`(${read.toString()})(window.__emsolver.store.getState())`) as Promise<T>
}

let dir = ''
let rigProc: ChildProcess | undefined
let rig: Rig

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({}, info) => {
  info.setTimeout(330_000)
  dir = await realpath(await mkdtemp(path.join(tmpdir(), 'copperem-kicad-e2e-')))
  await copyFile(path.join(DEMO10, 'demo.kicad_pcb'), path.join(dir, 'demo.kicad_pcb'))
  await copyFile(path.join(DEMO10, 'demo.project.toml'), path.join(dir, 'demo.project.toml'))
  const started = await startRig(path.join(dir, 'demo.kicad_pcb'))
  rigProc = started.proc
  rig = started.rig
})

test.afterAll(async ({}, info) => {
  info.setTimeout(120_000)
  if (rigProc) await stopRig(rigProc)
  // KiCad (the container's user) may have left files here; whatever cannot be removed stays in the temp folder
  if (dir) await rm(dir, { recursive: true, force: true }).catch(() => {})
})

test('linked to real KiCad: status, Select in KiCad, KiCad selection, Solve live board, STALE, Refill', async ({ page }) => {
  test.setTimeout(600_000)
  const board = path.join(dir, 'demo.kicad_pcb')
  const project = path.join(dir, 'demo.project.toml')
  expect(rig.board).toBe(board) // KiCad sees the board at the path the app opens

  // 1. The link: `?kicad=<socket>` is the browser's hand-off. With no project open the hand-off opens KiCad's board.
  await page.goto(`/?kicad=${encodeURIComponent(rig.socket)}`)
  const status = page.locator('[data-field="kicad"]')
  await expect(status).toHaveText(`KiCad link: KiCad ${VERSION} · demo.kicad_pcb`, { timeout: 90_000 })
  await page.waitForFunction((b) => {
    const s = (window as any).__emsolver.store.getState()
    return s.engine.status === 'ready' && s.project?.boardPath === b && Object.keys(s.geometry).length > 0 && !!s.camera
  }, board, { timeout: 60_000 })

  // 2. Open the demo project (same board) and run DC: still linked
  await page.getByRole('menubar').getByRole('menuitem', { name: 'File' }).click()
  await page.getByRole('menuitem', { name: 'Open project…' }).click()
  await page.getByRole('dialog').getByLabel('Path').fill(project)
  await page.getByRole('dialog').getByLabel('Path').press('Enter')
  await page.waitForFunction((p) => {
    const s = (window as any).__emsolver.store.getState()
    return s.project?.path === p && s.project.rails[0]?.net === '+0V85_CORE' && Object.keys(s.geometry).length > 0 && !!s.camera
  }, project, { timeout: 60_000 })
  await settle(page)
  await expect(status).toHaveText(`KiCad link: KiCad ${VERSION} · demo.kicad_pcb`)
  await page.getByRole('button', { name: 'Run DC' }).first().click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!s.dc.result && !s.dc.stale
  }, null, { timeout: 180_000 })

  // 3. App -> KiCad: a finding's `Select in KiCad` selects exactly its items in KiCad
  const finding = await state(page, (s) => {
    const fs = s.dc.result.findings.filter((f: any) => f.items.length > 0).sort((a: any, b: any) => b.items.length - a.items.length)
    return { id: fs[0].id as string, items: fs[0].items as string[] }
  })
  expect(finding.items.length).toBeGreaterThan(1) // IR-001: U1 and the vias of the worst path
  await page.getByRole('tablist', { name: 'Dock' }).getByRole('tab', { name: /^Findings/ }).click()
  await page.getByRole('button', { name: `Select ${finding.id} in KiCad` }).click()
  await expect.poll(async () => (await helper<{ items: KicadItem[] }>('selection', rig.socket)).items.map((i) => i.uuid).sort(),
    { timeout: 10_000 }).toEqual([...finding.items].sort())
  await shot(page, 'kicad-app-linked')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-selection.png'))

  // 4. KiCad -> app: selecting C10 in KiCad shows C10 in the app's Selection panel within 1 s
  const selection = page.locator('section[aria-label="Selection"]')
  await expect(selection).not.toContainText('C10')
  const c10 = await helper<{ uuid: string }>('select-footprint', rig.socket, 'C10')
  await expect(selection).toContainText('C10', { timeout: 1_000 })
  expect(await state(page, (s) => s.selection.parts as string[])).toEqual(['C10'])
  await page.waitForTimeout(500) // past the cross-probe debounce: the app does not send KiCad's own selection back
  expect((await helper<{ items: KicadItem[] }>('selection', rig.socket)).items.map((i) => i.uuid)).toEqual([c10.uuid])
  await shot(page, 'kicad-app-crossprobe')

  // 5. Solve live board: KiCad's board as it is now, solved and tagged LIVE
  await page.getByRole('toolbar', { name: 'Main toolbar' }).getByRole('button', { name: 'Solve live board' }).click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!s.dc.result && !!s.dc.live && !s.dc.live.stale && s.project.board.live === true
  }, null, { timeout: 180_000 })
  await expect(page.getByText('LIVE', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('STALE', { exact: true })).toHaveCount(0)
  await shot(page, 'kicad-app-live')

  // 6. A change in KiCad (a track moved: an edit only the rig makes) turns the live result STALE within 15 s
  await helper('move-track', rig.socket)
  await expect(page.getByText('STALE', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
  expect(await state(page, (s) => s.dc.live.stale as boolean)).toBe(true)
  await shot(page, 'kicad-app-stale')

  // 7. Refill zones in KiCad: KiCad refills, and the live board is solved again (LIVE, not STALE)
  let refill = page.getByRole('button', { name: 'Refill zones in KiCad' })
  if (await refill.count() === 0) { // no ZONE-FILL finding: the Refill next to a ZONE-* line of the Solver log
    await page.getByRole('tablist', { name: 'Dock' }).getByRole('tab', { name: 'Solver log' }).click()
    refill = page.getByRole('button', { name: 'Refill zones in KiCad' })
  }
  const logBefore = await state(page, (s) => s.log.length as number)
  await refill.first().click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.log.some((l: any) => l.text === 'Zones refilled in KiCad: solving the live board again')
  }, null, { timeout: 90_000 })
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !s.refilling && !!s.dc.live && !s.dc.live.stale
  }, null, { timeout: 180_000 })
  const errors = await state(page, (s) => s.log.map((l: any) => (l.level === 'error' ? l.text : null)) as (string | null)[])
  expect(errors.slice(logBefore).filter(Boolean)).toEqual([]) // nothing failed in the refill and the re-solve
  await expect(page.getByText('LIVE', { exact: true }).first()).toBeVisible()
  await expect(status).toHaveText(`KiCad link: KiCad ${VERSION} · demo.kicad_pcb`)
  await shot(page, 'kicad-app-refilled')
})
