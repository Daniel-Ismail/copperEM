import { test, expect } from '@playwright/test'
import { execFileSync, type ChildProcess } from 'node:child_process'
import { copyFile, mkdtemp, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { helper, startRig, state, stopRig, type Rig } from './kicadRig'
import { shot } from './shots'

// A trace clicked in real KiCad 10.0.9 on the Kria K26, with nothing set up: its impedance, its delay and the breaks in its
// reference plane, drawn on the layout. Runs only with EMSOLVER_KICAD_RIG=1.
test.skip(process.env.EMSOLVER_KICAD_RIG !== '1', 'needs the real KiCad rig (set EMSOLVER_KICAD_RIG=1)')
test.use({ viewport: { width: 420, height: 720 }, deviceScaleFactor: 2 })

const KRIA = fileURLToPath(new URL('../../examples/kria-k26/', import.meta.url))
const SHOTS = fileURLToPath(new URL('../test-results/shots/', import.meta.url))
const py = process.env.EMSOLVER_PY || path.join(KRIA, '..', '..', '.venv', 'bin', 'python')
const PAIR = '/USB/USB3_TX_C_P', SINGLE = '/SD 3.0 card/SD_CMD', BUS = '/Ethernet/MIO64'
interface Maps { images: number; visible: number; layers: number }

let dir = '', rigProc: ChildProcess | undefined, rig: Rig
test.beforeAll(async ({}, info) => {
  info.setTimeout(400_000)
  dir = await realpath(await mkdtemp(path.join(tmpdir(), 'copperem-trace-e2e-')))
  const board = execFileSync(py, ['-I', path.join(KRIA, 'unpack.py')], { encoding: 'utf8' }).trim().split('\n').pop()!
  await copyFile(board, path.join(dir, 'kria.kicad_pcb'))
  const started = await startRig(path.join(dir, 'kria.kicad_pcb'))
  rigProc = started.proc
  rig = started.rig
})
test.afterAll(async ({}, info) => {
  info.setTimeout(120_000)
  if (rigProc) await stopRig(rigProc)
  if (dir) await rm(dir, { recursive: true, force: true }).catch(() => {})
})

test('a trace clicked in KiCad shows its impedance, delay and broken plane', async ({ page }) => {
  test.setTimeout(600_000)
  const maps = () => helper<Maps>('maps', rig.socket)
  const before = await maps()
  await page.goto(`/?kicad=${encodeURIComponent(rig.socket)}`)
  await expect(page.getByRole('status', { name: 'KiCad link' })).toHaveText('KiCad: kria.kicad_pcb', { timeout: 90_000 })
  await page.getByRole('tab', { name: 'Signal' }).click({ timeout: 120_000 })
  const signal = page.getByRole('region', { name: 'Signal' })
  await expect(signal).toContainText('Click a trace in KiCad')

  // 1. half of a USB 3 pair: the pair is known by its names, and nothing is judged
  await helper('select-track', rig.socket, PAIR)
  await expect(signal).toContainText('Differential impedance of this track', { timeout: 120_000 })
  await expect(signal).toContainText('not judged')
  await expect(signal).toContainText('LIVE')
  const plane = page.getByRole('region', { name: 'Reference plane' })
  await expect(plane.getByRole('button', { name: /^Missing for/ }).first()).toBeVisible()
  await shot(page, 'kicad-trace-pair')

  // 2. the pair on the layout, then a close-up of one break; the board itself gets nothing but the drawing
  await plane.getByRole('button', { name: 'Show the whole trace' }).click()
  await expect.poll(() => state(page, (s) => s.kicadMap.layer as string | null), { timeout: 60_000 }).toBe('|trace|')
  expect((await maps()).images).toBe(1)
  await page.waitForTimeout(3_000) // KiCad redraws at the new zoom
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-trace.png'))
  await plane.getByRole('button', { name: /^Missing for/ }).first().click()
  await expect.poll(() => state(page, (s) => s.kicadMap.fix as string | undefined), { timeout: 60_000 }).toBe('break 0')
  await page.waitForTimeout(3_000)
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-break.png'))
  await shot(page, 'kicad-trace-break')

  // 3. another trace: the drawing goes, the board is not read again, and the answer is quick
  const reads = () => state(page, (s) => s.log.filter((l: any) => l.text.startsWith('Read live board')).length as number)
  expect(await reads()).toBe(1)
  await helper('select-track', rig.socket, SINGLE)
  await expect(signal).toContainText('SD_CMD', { timeout: 60_000 })
  await expect(signal).toContainText('Impedance of this track', { timeout: 60_000 })
  await expect.poll(maps, { timeout: 30_000 }).toEqual(before)
  expect(await reads()).toBe(1)
  await shot(page, 'kicad-trace-single')

  // 4. a bus line among its neighbours: crosstalk, one of them on the layout, and an estimate of the emission
  await helper('select-track', rig.socket, BUS)
  const crosstalk = page.getByRole('region', { name: 'Crosstalk' }), emission = page.getByRole('region', { name: 'Noise emission' })
  await expect(crosstalk.getByRole('button', { name: /MIO65.*up to/ })).toBeVisible({ timeout: 120_000 })
  await crosstalk.getByRole('textbox', { name: 'Neighbour’s rise time' }).fill('1')
  await crosstalk.getByRole('textbox', { name: 'Neighbour’s rise time' }).press('Enter')
  await expect(crosstalk.getByRole('button', { name: /MIO65.*Near end/ })).toBeVisible({ timeout: 30_000 })
  await crosstalk.getByRole('button', { name: /MIO65/ }).click()
  await expect.poll(() => state(page, (s) => s.kicadMap.fix as string | undefined), { timeout: 60_000 }).toContain('MIO65')
  await page.waitForTimeout(3_000)
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-crosstalk.png'))
  await crosstalk.scrollIntoViewIfNeeded()
  await shot(page, 'kicad-trace-crosstalk')
  for (const [name, v] of [['Voltage swing', '1.8'], ['Rise time', '1'], ['Frequency', '125']] as const) {
    await emission.getByRole('textbox', { name, exact: true }).fill(v)
    await emission.getByRole('textbox', { name, exact: true }).press('Enter')
  }
  await expect(emission.getByRole('group', { name: 'Estimate' })).toContainText('the Class B limit', { timeout: 30_000 })
  await emission.scrollIntoViewIfNeeded()
  await shot(page, 'kicad-trace-emission')
  await crosstalk.getByRole('button', { name: 'Clear' }).click()
  await expect.poll(maps, { timeout: 30_000 }).toEqual(before)
  expect(await reads()).toBe(1)

  // 5. an edit in KiCad: the values are out of date, and are read again on request
  await helper('move-track', rig.socket)
  await expect(signal).toContainText('Out of date', { timeout: 30_000 })
  await signal.getByRole('button', { name: 'Calculate again' }).click()
  await expect(signal).toContainText('Impedance of this track', { timeout: 120_000 })
  await expect(signal).not.toContainText('Out of date')
  expect(await reads()).toBe(2)
  expect(await state(page, (s) => s.log.filter((l: any) => l.level === 'error').map((l: any) => l.text) as string[])).toEqual([])
})
