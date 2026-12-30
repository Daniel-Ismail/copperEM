import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { noPageScroll, openDemo } from './helpers'

// The power tree of a real board, from what CopperEM reads off the copper to three rails solved on one ground.
const KRIA_DIR = fileURLToPath(new URL('../../examples/kria-k26/', import.meta.url))
const appDir = fileURLToPath(new URL('..', import.meta.url))
const py = process.env.EMSOLVER_PY || (process.platform === 'win32'
  ? path.join(appDir, '..', '.venv', 'Scripts', 'python.exe')
  : path.join(appDir, '..', '.venv', 'bin', 'python'))

test.describe('Power tree', () => {
  test.describe.configure({ timeout: 420_000 })
  test.use({ deviceScaleFactor: 2 })
  test.beforeAll(() => { execFileSync(py, ['-I', path.join(KRIA_DIR, 'unpack.py')], { stdio: 'pipe' }) })

  test('Kria K26: read from the board, the missing values entered, three rails solved on one ground', async ({ page }) => {
    const errors: string[] = []
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    page.on('pageerror', (e) => errors.push(String(e)))
    await page.setViewportSize({ width: 1600, height: 900 })
    await openDemo(page, path.join(KRIA_DIR, 'kria-k26.project.toml'))
    // the button sits under "Set up rails for me…", inside the panel (not beside it, past the panel's edge)
    const setUp = (await page.getByRole('button', { name: 'Set up rails for me…' }).boundingBox())!
    const tree = (await page.getByRole('button', { name: 'Power tree…' }).boundingBox())!
    expect(Math.abs(tree.x - setUp.x)).toBeLessThan(2)
    expect(tree.y).toBeGreaterThan(setUp.y + 10)
    await page.getByRole('button', { name: 'Power tree…' }).click()
    const dialog = page.getByRole('dialog', { name: 'Power tree' })
    const progress = dialog.getByRole('status', { name: 'Power tree progress' })
    await expect(dialog.getByLabel('Supply', { exact: true })).toHaveValue('J11', { timeout: 60_000 })
    for (const ref of ['U47', 'U48', 'U49', 'U50', 'U51', 'U52', 'U53', 'U54', 'U55']) await expect(dialog.getByLabel(`${ref} type`)).toHaveValue('buck')
    // nothing the board does not hold is filled in
    await expect(dialog.getByLabel('U48 lowest efficiency %')).toHaveValue('')
    await expect(progress).toContainText('Still to be entered')
    await page.screenshot({ path: 'test-results/power-tree/read.png' })

    await dialog.getByLabel('Supply voltage').fill('12')
    await dialog.getByLabel('U48 lowest efficiency %').fill('85')
    await dialog.getByLabel('U48 highest efficiency %').fill('95')
    await dialog.getByRole('button', { name: 'U48', exact: true }).click()
    await dialog.getByRole('button', { name: 'Copy efficiency to the empty ones' }).click()
    await expect(dialog.getByLabel('U52 lowest efficiency %')).toHaveValue('85')
    await dialog.getByLabel('U58 resistance mΩ').fill('40')
    await dialog.getByLabel('R161 resistance mΩ').fill('0.5')
    await dialog.getByRole('button', { name: 'R161', exact: true }).click()
    await dialog.getByRole('button', { name: 'Copy resistance to the empty ones' }).click()
    await dialog.getByRole('button', { name: /^Ignore all/ }).click()
    await dialog.getByRole('button', { name: /^I checked them/ }).click()
    await expect(progress).toContainText('Complete', { timeout: 30_000 })
    await dialog.getByRole('button', { name: 'Save and solve' }).click()
    await page.waitForFunction(() => {
      const s = (window as any).__emsolver.store.getState()
      return s.running === null && !!(s.treeRun.result || s.treeRun.error)
    }, null, { timeout: 300_000 })
    const got = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState(), r = s.treeRun.result
      const load = (net: string, ref: string) => r.rails[net].loads.find((l: any) => l.ref === ref)
      return { error: s.treeRun.error, rails: Object.keys(r?.rails ?? {}).sort(), passed: Object.values(r?.rails ?? {}).map((x: any) => x.passed),
        converged: s.dc.result?.converged, rise: load('PS_1V2', 'U17').ground_v, supply: r.supply_a }
    })
    expect(got).toMatchObject({ error: undefined, rails: ['PS_1V2', 'PS_3V3', 'SOM_5V0'], passed: [true, true, true], converged: true })
    // the shared ground: PS_1V2 alone has 1.11 mV of rise at U17, with the other two rails' return currents about 1.7 mV
    expect(got.rise).toBeGreaterThan(1.5e-3)
    expect(got.rise).toBeLessThan(1.9e-3)
    await expect(dialog.getByRole('table', { name: 'Rail results' })).toContainText('within budget')
    await page.screenshot({ path: 'test-results/power-tree/solved.png' })
    await noPageScroll(page)
    await dialog.getByRole('button', { name: 'Close' }).click()
    await expect(page.getByRole('table', { name: 'Loads' })).toContainText('J_SOM240_1')
    await page.screenshot({ path: 'test-results/power-tree/loads.png' })
    expect(errors).toEqual([])
  })
})
