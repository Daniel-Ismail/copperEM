import { test, expect } from '@playwright/test'
import type { ChildProcess } from 'node:child_process'
import { copyFile, mkdtemp, readFile, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { helper, startRig, state, stopRig, type KicadItem, type Rig } from './kicadRig'
import { shot } from './shots'

// The small window beside KiCad's layout against real KiCad 10.0.9: a board with no CopperEM file, its rail set up from the
// suggestions, Run, the map on the layout, an edit in KiCad, Run again, Clear. Runs only with EMSOLVER_KICAD_RIG=1.
test.skip(process.env.EMSOLVER_KICAD_RIG !== '1', 'needs the real KiCad rig (set EMSOLVER_KICAD_RIG=1)')
test.use({ viewport: { width: 420, height: 720 }, deviceScaleFactor: 2 })

const BOARD = fileURLToPath(new URL('../../engine/tests/data/kicad10_cmts.kicad_pcb', import.meta.url))
const SHOTS = fileURLToPath(new URL('../test-results/shots/', import.meta.url))
interface Maps { images: number; visible: number; layers: number }

let dir = '', rigProc: ChildProcess | undefined, rig: Rig
test.beforeAll(async ({}, info) => {
  info.setTimeout(330_000)
  dir = await realpath(await mkdtemp(path.join(tmpdir(), 'copperem-panel-e2e-')))
  await copyFile(BOARD, path.join(dir, 'demo.kicad_pcb'))
  const started = await startRig(path.join(dir, 'demo.kicad_pcb'))
  rigProc = started.proc
  rig = started.rig
})
test.afterAll(async ({}, info) => {
  info.setTimeout(120_000)
  if (rigProc) await stopRig(rigProc)
  if (dir) await rm(dir, { recursive: true, force: true }).catch(() => {})
})

test('the power check runs on the layout open in KiCad', async ({ page }) => {
  test.setTimeout(300_000)
  const maps = () => helper<Maps>('maps', rig.socket)
  const before = await maps()
  expect(before).toMatchObject({ images: 0, visible: before.layers })

  // 1. KiCad's button: the small window, with KiCad's board and no rails yet
  await page.goto(`/?kicad=${encodeURIComponent(rig.socket)}`)
  await expect(page.getByRole('status', { name: 'KiCad link' })).toHaveText('KiCad: demo.kicad_pcb', { timeout: 60_000 })
  await page.getByRole('button', { name: 'Set up rails' }).click({ timeout: 60_000 })
  await page.setViewportSize({ width: 960, height: 720 }) // the desktop app sizes the window (window_mode)
  const dialog = page.getByRole('dialog', { name: 'Set up rails for me' })
  await dialog.getByLabel('U1 current A').fill('9')
  await dialog.getByLabel('U5 current A').fill('2500m')
  await dialog.getByRole('button', { name: 'Add +0V85_CORE' }).click()
  await page.setViewportSize({ width: 420, height: 720 })
  // the rest of the setup, in the small window: parts to pick, and the advanced values
  await expect(page.getByRole('combobox', { name: 'Source' })).toHaveValue('U3')
  await page.getByRole('textbox', { name: 'Copper temperature' }).fill('60')
  await page.getByRole('button', { name: 'Advanced' }).click()
  await page.getByRole('textbox', { name: 'Regulator output resistance' }).fill('1.5')
  await page.getByRole('textbox', { name: 'Regulator output inductance' }).fill('4.8')
  await page.getByRole('textbox', { name: 'Regulator output inductance' }).press('Enter')
  await shot(page, 'kicad-panel-advanced')
  await page.getByRole('button', { name: 'Advanced' }).click()
  await shot(page, 'kicad-panel-ready')

  // 2. Run: solved, and the map is on the layout with the copper layers hidden
  const run = page.getByRole('button', { name: 'Run on this layout' })
  await run.click()
  await expect(page.getByLabel('Layer of the map')).toHaveValue('In2.Cu', { timeout: 120_000 })
  expect(await maps()).toEqual({ images: 1, visible: 4, layers: before.layers })
  await expect(page.getByRole('region', { name: 'Result' })).toContainText('Fail')
  await shot(page, 'kicad-panel-result')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-map.png'))
  expect(await readFile(path.join(dir, 'demo.project.toml'), 'utf8'))
    .toMatch(/\+0V85_CORE[^]*"temp_c" = 60[^]*"r_ohm" = 0.0015/) // kept beside the board

  // 3. Drawing the map is not an edit of the board: past two hash polls the result is still current
  await page.waitForTimeout(9_000)
  expect(await state(page, (s) => s.dc.live.stale as boolean)).toBe(false)

  // The plane impedance at the worst frequency, in place of the voltage drop
  await page.getByLabel('Layer of the map').selectOption('|Z|')
  await expect.poll(() => state(page, (s) => s.kicadMap.layer as string | null), { timeout: 60_000 }).toBe('|Z|')
  expect((await maps()).images).toBe(1)
  await shot(page, 'kicad-panel-impedance')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-impedance.png'))

  // Capacitor help: solved changes, one shown as a close-up on the layout
  const caps = page.getByRole('region', { name: 'Capacitor help' })
  await caps.getByRole('button', { name: 'Check capacitors' }).click()
  await caps.getByRole('button', { name: /^Move C\d+/ }).first().click({ timeout: 120_000 })
  await expect.poll(() => state(page, (s) => s.kicadMap.fix as string | undefined), { timeout: 60_000 }).toMatch(/^CAP-/)
  expect((await maps()).images).toBe(1)
  await page.waitForTimeout(3_000) // KiCad redraws at the new zoom
  await caps.scrollIntoViewIfNeeded()
  await shot(page, 'kicad-panel-caps')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-caps.png'))

  // The capacitors found are listed with the values assumed; one typed is taken and asks for a new run
  await page.getByRole('tab', { name: 'Setup' }).click()
  await page.getByRole('button', { name: 'Capacitors' }).click()
  await page.getByRole('region', { name: 'Capacitors' }).scrollIntoViewIfNeeded()
  await expect(page.getByRole('button', { name: 'Confirm' }).first()).toBeVisible()
  await shot(page, 'kicad-panel-capacitors')
  await page.getByRole('tab', { name: 'Result' }).click()

  // 4. A finding selects its items in KiCad
  const items = await state(page, (s) => s.dc.result.findings.find((f: any) => f.severity === 'fail' && f.items.length).items as string[])
  await page.getByRole('region', { name: 'Findings' }).getByRole('button').first().click()
  await expect.poll(async () => (await helper<{ items: KicadItem[] }>('selection', rig.socket)).items.map((i) => i.uuid).sort()).toEqual([...items].sort())

  // 5. An edit in KiCad: the result is out of date, and its map leaves the layout
  await helper('move-track', rig.socket)
  await expect(page.getByText('Out of date')).toBeVisible({ timeout: 20_000 })
  await expect.poll(maps, { timeout: 15_000 }).toEqual(before)

  // 6. Run again, then Clear: no image, and every layer visible again
  await run.click()
  await expect.poll(async () => (await maps()).images, { timeout: 120_000 }).toBe(1)
  await expect(page.getByRole('region', { name: 'Before and after' })).toContainText('Since the last run')
  await shot(page, 'kicad-panel-compare')
  await page.getByRole('button', { name: 'Clear' }).click()
  await expect.poll(maps).toEqual(before)
  expect(await state(page, (s) => s.log.filter((l: any) => l.level === 'error').map((l: any) => l.text) as string[])).toEqual([])
})
