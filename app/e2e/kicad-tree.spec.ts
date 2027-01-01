import { test, expect } from '@playwright/test'
import { execFileSync, type ChildProcess } from 'node:child_process'
import { copyFile, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { helper, startRig, state, stopRig, type Rig } from './kicadRig'
import { shot } from './shots'

// Every rail of a real board on one ground, from the small window beside real KiCad 10.0.9: the Kria K26 with the power tree of
// the examples kept beside the board. Runs only with EMSOLVER_KICAD_RIG=1.
test.skip(process.env.EMSOLVER_KICAD_RIG !== '1', 'needs the real KiCad rig (set EMSOLVER_KICAD_RIG=1)')
test.use({ viewport: { width: 420, height: 720 }, deviceScaleFactor: 2 })

const KRIA = fileURLToPath(new URL('../../examples/kria-k26/', import.meta.url))
const SHOTS = fileURLToPath(new URL('../test-results/shots/', import.meta.url))
const py = process.env.EMSOLVER_PY || path.join(KRIA, '..', '..', '.venv', 'bin', 'python')
interface Maps { images: number; visible: number; layers: number }

let dir = '', rigProc: ChildProcess | undefined, rig: Rig
test.beforeAll(async ({}, info) => {
  info.setTimeout(400_000)
  dir = await realpath(await mkdtemp(path.join(tmpdir(), 'copperem-tree-e2e-')))
  const board = execFileSync(py, ['-I', path.join(KRIA, 'unpack.py')], { encoding: 'utf8' }).trim().split('\n').pop()!
  await copyFile(board, path.join(dir, 'kria.kicad_pcb'))
  const toml = await readFile(path.join(KRIA, 'kria-k26-power-tree.project.toml'), 'utf8')
  await writeFile(path.join(dir, 'kria.project.toml'), toml.replace(/^(\s*"?(?:path|board)"?\s*=\s*)".*\.kicad_pcb"/m, '$1"kria.kicad_pcb"'))
  const started = await startRig(path.join(dir, 'kria.kicad_pcb'))
  rigProc = started.proc
  rig = started.rig
})
test.afterAll(async ({}, info) => {
  info.setTimeout(120_000)
  if (rigProc) await stopRig(rigProc)
  if (dir) await rm(dir, { recursive: true, force: true }).catch(() => {})
})

test('every rail of the Kria K26 is checked on one ground, on the layout open in KiCad', async ({ page }) => {
  test.setTimeout(1_200_000)
  const maps = () => helper<Maps>('maps', rig.socket)
  const before = await maps()
  await page.goto(`/?kicad=${encodeURIComponent(rig.socket)}`)
  await expect(page.getByRole('status', { name: 'KiCad link' })).toHaveText('KiCad: kria.kicad_pcb', { timeout: 90_000 })
  await expect(page.getByRole('combobox', { name: 'Rail to check' })).toHaveValue('all', { timeout: 120_000 })
  await expect(page.getByRole('list', { name: 'Parts of the power tree' }).getByRole('listitem').first()).toBeVisible()
  await shot(page, 'kicad-tree-setup')

  const run = page.getByRole('button', { name: 'Run on this layout' })
  await expect(run).toBeEnabled({ timeout: 60_000 })
  await run.click()
  await expect(page.getByRole('region', { name: 'Rails' })).toBeVisible({ timeout: 500_000 })
  await expect.poll(async () => (await maps()).images, { timeout: 120_000 }).toBe(1)
  await expect.poll(() => state(page, (s) => s.kicadMap.layer as string | null), { timeout: 30_000 }).toMatch(/^tree\|/)
  await shot(page, 'kicad-tree-result')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-current.png'))

  await page.getByLabel('Layer of the map').selectOption('tree-rise|In1.Cu')
  await expect.poll(() => state(page, (s) => s.kicadMap.layer as string | null), { timeout: 60_000 }).toBe('tree-rise|In1.Cu')
  await shot(page, 'kicad-tree-ground')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-ground.png'))

  // the suggested fixes, each solved, and one drawn on the layout; the board itself gets nothing but the map
  await page.getByRole('button', { name: 'Suggest fixes' }).click()
  const fixes = page.getByRole('region', { name: 'Suggested fixes' })
  await expect(fixes.getByRole('group', { name: 'All fixes together' })).toBeVisible({ timeout: 400_000 })
  await fixes.getByRole('button', { name: /Add \d+ .*via/ }).first().click()
  await expect.poll(() => state(page, (s) => s.kicadMap.fix as string | undefined), { timeout: 60_000 }).toMatch(/^FIX-/)
  await page.waitForTimeout(3_000) // KiCad redraws at the new zoom
  await fixes.scrollIntoViewIfNeeded()
  await shot(page, 'kicad-tree-fixes')
  await helper('screenshot', rig.display, path.join(SHOTS, 'kicad-pcbnew-fix.png'))
  expect((await maps()).images).toBe(1)

  // one rail of the result opens as that rail, still with the shared ground in it, and the tree's map leaves the layout
  await page.getByRole('region', { name: 'Rails' }).getByRole('button').first().click()
  await expect.poll(maps, { timeout: 60_000 }).toEqual(before)
  await expect(page.getByRole('region', { name: 'Shared ground' })).toHaveCount(0)
  await shot(page, 'kicad-tree-rail')
  expect(await state(page, (s) => s.log.filter((l: any) => l.level === 'error').map((l: any) => l.text) as string[])).toEqual([])
})
