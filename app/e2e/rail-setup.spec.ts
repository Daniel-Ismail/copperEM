import { test, expect, type Page } from '@playwright/test'
import { copyFileSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { DEMO, noPageScroll, openDemo, pagePoint, settle } from './helpers'

// A first run without a project: the board only, then the guided window, then a real solve on the rail it made.
async function openBoardOnly(page: Page, file: string) {
  await openDemo(page) // brings the app and the engine up
  await page.evaluate((p) => (window as any).__emsolver.store.getState().openBoard(p), file)
  await page.waitForFunction(() => (window as any).__emsolver.store.getState().project?.rails[0].net === '')
  await settle(page)
}

test('a board without a project: the guided setup makes a rail that solves', async ({ page }) => {
  const errors: string[] = []
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.setViewportSize({ width: 1600, height: 900 })
  const board = path.join(mkdtempSync(path.join(tmpdir(), 'rails-')), 'demo.kicad_pcb')
  copyFileSync(path.join(path.dirname(DEMO), 'demo.kicad_pcb'), board)
  await openBoardOnly(page, board)

  await page.getByRole('button', { name: 'Set up rails for me…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Set up rails for me' })
  await expect(dialog.getByLabel('Rail voltage')).toHaveValue('0.85')
  await expect(dialog.getByLabel('Power source')).toHaveValue('U3')
  await expect(dialog.getByLabel('U1 current A')).toHaveValue('')
  await expect(dialog.getByLabel('U5 current A')).toHaveAttribute('placeholder', /\d/) // a suggestion, not an entry; the SoC U1 gets none
  await dialog.getByLabel('U1 current A').fill('9')
  await dialog.getByLabel('U5 current A').fill('2500m')
  await expect(dialog.getByRole('combobox', { name: 'Impedance port' })).toHaveValue('U1')
  // the board is beside the window: filling in lights up the net and the part, and a click on a part finds its row
  const selection = () => page.evaluate(() => { const { nets, parts } = (window as any).__emsolver.store.getState().selection; return { nets, parts } })
  expect(await selection()).toEqual({ nets: ['+0V85_CORE'], parts: ['U5'] })
  const at = await page.evaluate(() => (window as any).__emsolver.store.getState().project.board.footprints.find((f: any) => f.ref === 'U1').at_mm)
  await page.mouse.click(...await pagePoint(page, at[0], at[1]))
  await expect(dialog.getByLabel('U1 current A')).toBeFocused()
  await page.screenshot({ path: 'test-results/rail-setup/demo.png' })
  await noPageScroll(page)
  await dialog.getByRole('button', { name: 'Add +0V85_CORE' }).click()
  await expect(dialog).toHaveCount(0)

  await page.getByRole('region', { name: 'Analysis setup' }).getByRole('button', { name: 'Run all' }).click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!s.dc.result && !!s.pdn.result
  }, null, { timeout: 120_000 })
  const got = await page.evaluate(() => {
    const s = (window as any).__emsolver.store.getState()
    return { drop: s.dc.result.max_drop_v, converged: s.dc.result.converged, rails: s.project.rails.length, error: s.dc.error ?? s.pdn.error ?? null }
  })
  expect(got).toMatchObject({ converged: true, rails: 1, error: null })
  expect(got.drop).toBeGreaterThan(0)
  expect(errors).toEqual([])
})
