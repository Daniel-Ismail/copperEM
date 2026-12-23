import { test, expect, type Page } from '@playwright/test'
import { copyFile, mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { DEMO, noPageScroll, openDemo, runAll, settle, wrapped } from './helpers'
import { shot } from './shots'

// Final review fix wave: the multi-rail Analysis setup (I8) and the unsaved-changes guard (I7), in the real app on the
// real engine. Screenshots are named `final-<what>` and reach the SDD workspace only when E2E_SHOTS=final.

const state = (page: Page) => page.evaluate(() => {
  const s = (window as any).__emsolver.store.getState()
  return {
    active: s.activeRail as number, rails: s.project.rails as { net: string; voltage: number; sinks: { ref: string }[] }[],
    dc: s.dc.result ? { max: s.dc.result.max_drop_v as number, rail: s.dc.forRail?.sinks.map((k: any) => k.ref).join(',') as string } : null,
    dirty: s.project.dirty as boolean,
  }
})

/** A copy of the demo project and board in a scratch folder (tests that save never write the demo). */
async function demoCopy() {
  const dir = await mkdtemp(path.join(tmpdir(), 'copperem-final-'))
  const src = path.dirname(DEMO)
  await copyFile(DEMO, path.join(dir, 'demo.project.toml'))
  await copyFile(path.join(src, 'demo.kicad_pcb'), path.join(dir, 'demo.kicad_pcb'))
  return { dir, project: path.join(dir, 'demo.project.toml') }
}

async function setField(page: Page, label: string, value: string) {
  const f = page.getByRole('region', { name: 'Analysis setup' }).getByLabel(label, { exact: true })
  await f.fill(value)
  await f.press('Enter')
}

test('two rails at 1280x720: the Rail selector fits Analysis setup, each rail shows only its own result, Save writes both', async ({ page }) => {
  const { dir, project } = await demoCopy()
  try {
    await page.setViewportSize({ width: 1280, height: 720 })
    await openDemo(page, project)
    const setup = page.getByRole('region', { name: 'Analysis setup' })
    await page.getByRole('button', { name: 'Run DC' }).first().click()
    await page.waitForFunction(() => { const s = (window as any).__emsolver.store.getState(); return s.running === null && !!s.dc.result })
    const a = (await state(page)).dc!
    expect(a.rail).toBe('U1,U5')

    // Add rail…: the demo has no other power net, so the new rail asks for one
    const rail = setup.getByLabel('Rail', { exact: true })
    await rail.selectOption('add')
    expect((await state(page)).active).toBe(1)
    expect((await state(page)).dc).toBeNull() // rail 1's result is not shown for rail 2
    await expect(setup.getByLabel('Net', { exact: true })).toHaveValue('')
    await setup.getByLabel('Net', { exact: true }).selectOption('+0V85_CORE')
    await setField(page, 'Voltage', '0.85')
    await setField(page, 'Source ref', 'U3')
    await setup.getByRole('button', { name: 'Add sink' }).click()
    await setField(page, 'Sink 1 ref', 'U5')
    await setField(page, 'Sink 1 current A', '2.5')
    await expect(rail.locator('option')).toHaveText(['1 · +0V85_CORE', '2 · +0V85_CORE', 'Add rail…'])

    // the selector and its Remove button sit inside the panel, nothing wraps, the page does not scroll
    await setup.scrollIntoViewIfNeeded()
    const box = await page.evaluate(() => {
      const panel = document.querySelector('[data-region="right"]')!.getBoundingClientRect()
      const row = document.querySelector('[data-field="rail"]')!
      const parts = [...row.querySelectorAll('select, button')].map((e) => e.getBoundingClientRect())
      return { panel: { l: panel.left, r: panel.right }, parts: parts.map((r) => ({ l: r.left, r: r.right, w: r.width })) }
    })
    for (const p of box.parts) {
      expect(p.w).toBeGreaterThan(10)
      expect(p.l).toBeGreaterThanOrEqual(box.panel.l)
      expect(p.r).toBeLessThanOrEqual(box.panel.r + 0.5)
    }
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])

    await setup.getByRole('button', { name: 'Run DC' }).click()
    await page.waitForFunction(() => { const s = (window as any).__emsolver.store.getState(); return s.running === null && !!s.dc.result })
    const b = (await state(page)).dc!
    expect(b.rail).toBe('U5')
    expect(b.max).toBeLessThan(a.max) // 2.5 A instead of 11.5 A
    await shot(page, 'final-setup-rails')

    await rail.selectOption('0')
    expect((await state(page)).dc).toEqual(a)
    await rail.selectOption('1')
    expect((await state(page)).dc).toEqual(b)

    // Save writes both rails; re-opening the project lists them
    await page.keyboard.press('Escape')
    await page.getByRole('menubar').getByRole('menuitem', { name: 'File' }).click()
    await page.getByRole('menuitem', { name: 'Save project', exact: true }).click()
    await expect.poll(async () => (await state(page)).dirty).toBe(false)
    const toml = await readFile(project, 'utf8')
    expect(toml.match(/\[\[rail\]\]/g)).toHaveLength(2)
    expect(toml).toMatch(/board = "demo\.kicad_pcb"/) // relative to the project file (I2)
    await page.evaluate((p) => (window as any).__emsolver.store.getState().openProject(p), project)
    await expect.poll(async () => (await state(page)).rails.map((r) => r.sinks.map((k) => k.ref).join(','))).toEqual(['U1,U5', 'U5'])
  } finally { await rm(dir, { recursive: true, force: true }) }
})

test('unsaved changes: Open project asks Save / Discard / Cancel, and leaving the page asks too', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openDemo(page)
  await setField(page, 'Voltage', '0.9')
  expect((await state(page)).dirty).toBe(true)
  await page.getByRole('menubar').getByRole('menuitem', { name: 'File' }).click()
  await page.getByRole('menuitem', { name: 'Open project…' }).click()
  const dlg = page.getByRole('dialog', { name: 'Unsaved changes' })
  await expect(dlg).toContainText('demo.project.toml has unsaved changes')
  await dlg.getByRole('button', { name: 'Cancel' }).click()
  await expect(dlg).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0) // no path question after Cancel
  expect((await state(page)).rails[0].voltage).toBe(0.9)

  let asked = ''
  page.on('dialog', (d) => { asked = d.type(); void d.dismiss() })
  await page.close({ runBeforeUnload: true })
  await expect.poll(() => asked).toBe('beforeunload')
})

test('screenshot: board at 1600 x 900 after Run all', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('radiogroup', { name: 'Overlay' }).getByRole('radio', { name: 'Voltage drop' }).click()
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await settle(page)
  await shot(page, 'final-board-1600')
})

test('PDN column at 1280x720 with a stale result: the derivation keeps the solved rail and every pill stays inside the column (I11)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('tab', { name: /PDN impedance/ }).click()
  const plot = page.getByRole('application', { name: 'Z(f) plot' })
  await expect(plot).toBeVisible()
  const box = (await plot.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await expect(page.getByRole('region', { name: 'Plane map at cursor' }).locator('canvas')).toBeVisible({ timeout: 10_000 })
  const solved = (await state(page)).rails[0].voltage
  // the PDN tab shows its own column in place of Analysis setup: edit the rail through the store, as the field would
  await page.evaluate((v) => (window as any).__emsolver.store.getState().updateRail(0, { voltage: v }), solved + 0.05)
  const panel = page.getByRole('complementary', { name: 'PDN panel' })
  await expect(panel.getByRole('region', { name: 'Target derivation' })).toContainText(`${solved.toFixed(3)} V`)
  await expect(panel.getByTestId('planemap-lo')).toContainText('STALE')
  await settle(page)
  const out = await page.evaluate(() => {
    const aside = document.querySelector('aside[aria-label="PDN panel"]') as HTMLElement
    const a = aside.getBoundingClientRect(), right = a.left + aside.clientWidth
    const pills = [...aside.querySelectorAll('span')].filter((e) => /^(STALE|NOT CONVERGED|UNVALIDATED)( \+\d)?$/.test(e.textContent ?? ''))
    return { n: pills.length, cut: pills.map((e) => e.getBoundingClientRect()).filter((r) => r.width < 1 || r.right > right + 0.5).length }
  })
  expect(out.n).toBeGreaterThanOrEqual(7) // 5 derivation rows + plane-map lo and hi
  expect(out.cut).toBe(0)
  // the plot header (port selector, target, toggles, Export Touchstone…) fits its strip at this width too (Task 22)
  const strip = await page.getByRole('toolbar', { name: 'Plot options' }).evaluate((e) => ({ sw: e.scrollWidth, cw: e.clientWidth }))
  expect(strip.sw).toBeLessThanOrEqual(strip.cw)
  await noPageScroll(page)
  expect(await wrapped(page)).toEqual([])
  await shot(page, 'final-pdn-stale')
})

test('a Pass with warn findings reads "Pass · N warnings" in full in the Status column at 1280x720 (R65)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openDemo(page)
  await runAll(page)
  // the demo fails its IR budget: make the solved results a clean pass with two warn findings, as a passing board would be
  // (the engine then sends no PDN hold reason)
  await page.evaluate(() => {
    const st = (window as any).__emsolver.store
    const s = st.getState(), d = s.dc.result, p = s.pdn.result
    const warn = d.findings.find((f: any) => f.severity !== 'fail') ?? d.findings[0]
    st.setState({
      dc: { ...s.dc, result: { ...d, passed: true, converged: true, warnings: [], findings: [{ ...warn, severity: 'warn', rule: 'VIA-CURRENT' }, { ...warn, severity: 'warn', rule: 'DC-BAND' }] } },
      pdn: { ...s.pdn, result: { ...p, findings: [], warnings: [], unconfirmed: [], hold: [], markers: { ...p.markers, M1: null }, decaps: p.decaps.map((g: any) => ({ ...g, confirmed: true })) } },
    })
  })
  await page.getByRole('tab', { name: 'Net classification' }).click()
  const net = await page.evaluate(() => (window as any).__emsolver.store.getState().project.rails[0].net as string)
  const row = page.locator(`[data-row="${net}"]:has([data-testid="status"])`)
  const confirm = row.getByRole('button', { name: `Confirm ${net}` })
  if (await confirm.count()) await confirm.click()
  const status = row.getByTestId('status')
  await expect(status).toHaveText('Pass · 2 warnings')
  await settle(page)
  expect(await status.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true)
  await noPageScroll(page)
  expect(await wrapped(page)).toEqual([])
})
