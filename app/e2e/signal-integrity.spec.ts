import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { noPageScroll, openDemo, openTab, settle } from './helpers'

// The Signal integrity tab on the demo board: from what the names suggest to a solved, judged and reported pair and bus.
const DEMO_DIR = fileURLToPath(new URL('../../examples/demo/', import.meta.url))

test('signals: suggested, values entered, solved, shown on the board, saved and reported', async ({ page }) => {
  test.setTimeout(180_000)
  const errors: string[] = []
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e) => errors.push(String(e)))
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'si-'))
  for (const f of fs.readdirSync(DEMO_DIR)) if (/^demo\./.test(f)) fs.copyFileSync(path.join(DEMO_DIR, f), path.join(dir, f))
  await page.setViewportSize({ width: 1600, height: 900 })
  await openDemo(page, path.join(dir, 'demo.project.toml'))
  await openTab(page, 'Signal integrity')
  await expect(page.getByText('Set up the signals to check', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Set up…' }).click()
  const dialog = page.getByRole('dialog', { name: 'Signal integrity setup' })
  const targets = dialog.getByRole('table', { name: 'Impedance targets' }), groups = dialog.getByRole('table', { name: 'Matching groups' })
  await expect(targets.getByRole('row')).not.toHaveCount(1)
  // nothing the board does not say is filled in, and nothing can run without it
  await expect(dialog.getByLabel('Pairs tolerance %')).toHaveValue('')
  await expect(dialog.getByRole('button', { name: 'Save and run' })).toBeDisabled()
  await dialog.getByLabel('Pairs impedance Ω').fill('90')
  await dialog.getByLabel('Pairs tolerance %').fill('10')
  await dialog.getByLabel('Pairs confirmed').check()
  if (await groups.getByRole('row').count() > 1) {
    await groups.getByPlaceholder('enter').first().fill('10')
    await groups.getByRole('checkbox').first().check()
  }
  await page.screenshot({ path: 'test-results/si/setup.png' })
  await dialog.getByRole('button', { name: 'Save and run' }).click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!(s.siRun.result || s.siRun.error)
  }, null, { timeout: 120_000 })
  const got = await page.evaluate(() => { const s = (window as any).__emsolver.store.getState(); return { error: s.siRun.error, checks: s.siRun.result?.checks.map((c: any) => [c.label, c.status, c.z_min, c.z_max]) } })
  console.log(JSON.stringify(got))
  expect(got.error).toBeUndefined()
  const table = page.getByRole('table', { name: 'Signal integrity checks' })
  await table.getByRole('row').nth(1).click()
  await settle(page)
  await expect(page.getByRole('img', { name: /^Cross-section: trace/ })).toBeVisible()
  await expect(page.getByRole('table', { name: 'Delay per layer' })).toBeVisible()
  await page.screenshot({ path: 'test-results/si/target.png' })
  await page.getByRole('radio', { name: 'Impedance' }).click()
  await page.getByRole('application', { name: 'Board view' }).press('Home')
  await settle(page)
  await page.screenshot({ path: 'test-results/si/impedance.png' })
  await page.getByRole('tab', { name: /^Findings/ }).click()
  await page.screenshot({ path: 'test-results/si/findings.png' })
  await noPageScroll(page)

  await page.getByRole('button', { name: 'Report…' }).click()
  const report = path.join(dir, 'si.html')
  await page.getByRole('dialog').getByRole('textbox').fill(report)
  await page.getByRole('dialog').getByRole('textbox').press('Enter')
  await expect.poll(() => fs.existsSync(report) && fs.existsSync(path.join(dir, 'si.signals.json')), { timeout: 20_000 }).toBe(true)
  expect(fs.readFileSync(report, 'utf8')).toContain('Signal integrity sign-off report')

  await page.evaluate(() => (window as any).__emsolver.store.getState().saveProject())
  expect(fs.readFileSync(path.join(dir, 'demo.project.toml'), 'utf8')).toMatch(/version = 3[\s\S]*\[\[si\.targets\]\]/)
  // a class change can make a net a plane: the result on screen is no longer current, and says so
  await page.evaluate(() => (window as any).__emsolver.store.getState().overrideClass('USB_D_P', 'high_speed'))
  await expect(page.getByRole('alert', { name: 'Stale results' })).toBeVisible()
  expect(errors).toEqual([])
})
