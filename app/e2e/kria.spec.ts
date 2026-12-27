import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { copyFileSync, mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDemo, openTab, runAll, noPageScroll, settle } from './helpers'

// The real app on a real board: Antmicro's Kria K26 devboard (examples/kria-k26), 8 layers, 804 nets, 20 000 tracks,
// ~56 MB of board geometry. The same numbers as the engine's reference (engine/tests/data/kria_k26_reference.json).
const KRIA_DIR = fileURLToPath(new URL('../../examples/kria-k26/', import.meta.url))
const KRIA = path.join(KRIA_DIR, 'kria-k26.project.toml')
const REFERENCE = JSON.parse(readFileSync(fileURLToPath(new URL('../../engine/tests/data/kria_k26_reference.json',
  import.meta.url)), 'utf8'))

const appDir = fileURLToPath(new URL('..', import.meta.url))
const py = process.env.EMSOLVER_PY || (process.platform === 'win32'
  ? path.join(appDir, '..', '.venv', 'Scripts', 'python.exe')
  : path.join(appDir, '..', '.venv', 'bin', 'python'))

test.describe('Kria K26 devboard', () => {
  test.describe.configure({ timeout: 300_000 })

  test.beforeAll(() => {
    // the board is stored compressed; unpack.py writes (or checks) the plain .kicad_pcb the project names
    execFileSync(py, ['-I', path.join(KRIA_DIR, 'unpack.py')], { stdio: 'pipe' })
  })

  test('opens, draws all 8 layers and solves the SOM 5 V rail like the engine reference', async ({ page }) => {
    const errors: string[] = []
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    page.on('pageerror', (e) => errors.push(String(e)))
    await page.setViewportSize({ width: 1600, height: 900 })
    await openDemo(page, KRIA)
    const opened = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState()
      return { layers: s.project.board.layers, geometry: Object.keys(s.geometry), rails: s.project.rails.map((r: any) => r.net),
               live: s.project.board.live }
    })
    expect(opened.layers).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu', 'In3.Cu', 'In4.Cu', 'In5.Cu', 'In6.Cu', 'B.Cu'])
    expect(opened.geometry.sort()).toEqual([...opened.layers].sort())  // every layer's copper reached the board view
    expect(opened.rails).toEqual(['SOM_5V0', 'PS_3V3', 'PS_1V2'])
    expect(opened.live).toBeFalsy()  // a saved board, not a KiCad snapshot: results can be signed off
    await noPageScroll(page)
    await page.screenshot({ path: 'test-results/kria/board-open.png' })

    await runAll(page)
    const got = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState()
      return { drop: s.dc.result.max_drop_v, converged: s.dc.result.converged, decaps: s.pdn.result.decaps.map((d: any) => [d.name, d.n]) }
    })
    const ref = REFERENCE.rails[0]
    expect(got.converged).toBe(true)
    expect(got.drop).toBeCloseTo(ref.dc.max_drop_v, 6)
    expect(got.decaps).toEqual(ref.pdn.decaps.map((d: any) => [d[0], d[1]]))
    await settle(page)
    await page.screenshot({ path: 'test-results/kria/board-ir-drop.png' })
    await openTab(page, /PDN/)
    await page.screenshot({ path: 'test-results/kria/pdn.png' })
    expect(errors).toEqual([])  // e.g. duplicate React keys: one via listed once per barrel segment
  })

  test('a buck rail on the Kria board: its regulator is suggested as return source, and the ground drop is solved', async ({ page }) => {
    await page.setViewportSize({ width: 1600, height: 900 })
    const board = path.join(mkdtempSync(path.join(tmpdir(), 'kria-')), 'kria.kicad_pcb')
    copyFileSync(path.join(KRIA_DIR, 'kria-k26-devboard.kicad_pcb'), board)
    await openDemo(page) // brings the app and the engine up
    await page.evaluate((p) => (window as any).__emsolver.store.getState().openBoard(p), board)
    await page.waitForFunction(() => (window as any).__emsolver.store.getState().project?.rails[0].net === '')
    await settle(page)
    await page.getByRole('button', { name: 'Set up rails for me…' }).click()
    const dialog = page.getByRole('dialog', { name: 'Set up rails for me' })
    await dialog.getByRole('option', { name: 'PS_1V2', exact: true }).click()
    await expect(dialog.getByLabel('Power source')).toHaveValue('R156')
    await expect(dialog.getByLabel('Return source', { exact: true })).toHaveValue('U52')
    await dialog.getByLabel('U17 current A').fill('0.5')
    const rest = dialog.getByRole('button', { name: /^Leave out the/ })
    if (await rest.count()) await rest.click()
    await page.screenshot({ path: 'test-results/kria/return-source.png' })
    await noPageScroll(page)
    await dialog.getByRole('button', { name: 'Add PS_1V2' }).click()
    await page.getByRole('region', { name: 'Analysis setup' }).getByRole('button', { name: 'Run DC' }).click()
    await page.waitForFunction(() => {
      const s = (window as any).__emsolver.store.getState()
      return s.running === null && (!!s.dc.result || !!s.dc.error)
    }, null, { timeout: 240_000 })
    const got = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState(), r = s.dc.result
      return { error: s.dc.error ?? null, returnError: r.return_error, to: r.return?.source_ref, drop: r.load_drops.U17, total: r.load_total_v?.U17, passed: r.passed }
    })
    expect(got).toMatchObject({ error: null, returnError: null, to: 'U52', passed: true })
    expect(got.total).toBeGreaterThan(got.drop)
    await page.screenshot({ path: 'test-results/kria/return-solved.png' })
  })
})
