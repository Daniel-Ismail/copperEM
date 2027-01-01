import { test, expect, type Page } from '@playwright/test'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shot } from './shots'
import { yRange } from '../src/plots/axes'
import { markerLabelBoxes } from '../src/plots/placement'

// The real app (index.html, src/main.tsx) on the real engine through the dev bridge: the assembled window.
// Screenshots (shots.ts) are for the visual check against docs/mockup/board-zoomed.png; each is named for the task that
// owns it and reaches the SDD workspace only when E2E_SHOTS names that task.
const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))

async function openApp(page: Page) {
  await page.goto(`/?project=${encodeURIComponent(DEMO)}`)
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver?.store?.getState()
    return !!s && s.engine.status === 'ready' && !!s.project && Object.keys(s.geometry).length > 0 && !!s.camera
  }, null, { timeout: 60_000 })
  await page.evaluate(() => document.fonts.ready)
  await page.waitForTimeout(200)
}

/** No page scroll in either direction. */
async function noPageScroll(page: Page) {
  const s = await page.evaluate(() => ({
    h: document.scrollingElement!.scrollHeight, ch: innerHeight, w: document.scrollingElement!.scrollWidth, cw: innerWidth,
  }))
  expect(s.h).toBeLessThanOrEqual(s.ch)
  expect(s.w).toBeLessThanOrEqual(s.cw)
}

/** Areas of the board viewport and of every other panel of the shell. */
function areas(page: Page) {
  return page.evaluate(() => {
    const a = (sel: string) => { const r = document.querySelector(sel)!.getBoundingClientRect(); return r.width * r.height }
    return {
      board: a('[aria-label="Board view"]'),
      others: { left: a('[data-region="left"]'), right: a('[data-region="right"]'), dock: a('[data-region="dock"]') },
    }
  })
}

/** Every element that must not wrap or cut: its content fits on one line inside it. */
function wrapped(page: Page) {
  return page.evaluate(() => [...document.querySelectorAll('[data-nowrap]')]
    .filter((e) => e.scrollHeight > e.clientHeight + 1)
    .map((e) => e.getAttribute('aria-label') ?? e.getAttribute('role') ?? e.tagName))
}

/** Provenance tags (and `pending confirmation`) that are cut off or hidden by their cell (R34). */
function cutTags(page: Page, scope: string) {
  return page.evaluate((sel) => {
    const out: string[] = []
    for (const root of document.querySelectorAll(sel)) {
      for (const el of root.querySelectorAll('span')) {
        const t = el.textContent ?? ''
        if (!/^(STALE|NOT CONVERGED|UNVALIDATED|pending confirmation)$/.test(t)) continue
        const r = el.getBoundingClientRect()
        const cell = el.closest('td, [role="cell"], [data-row] > div') as HTMLElement | null
        const c = (cell ?? el.parentElement!).getBoundingClientRect()
        if (r.width < 1 || r.right > c.right + 0.5 || r.left < c.left - 0.5) out.push(t)
      }
    }
    return out
  }, scope)
}

async function runAll(page: Page) {
  await page.getByRole('toolbar', { name: 'Main toolbar' }).getByRole('button', { name: /Run all/ }).click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!s.dc.result && !!s.pdn.result
  }, null, { timeout: 120_000 })
}

for (const vp of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
  test(`fixed shell at ${vp.width}x${vp.height}: no page scroll, nothing wraps, the board is the largest panel`, async ({ page }) => {
    await page.setViewportSize(vp)
    await openApp(page)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    const { board, others } = await areas(page)
    for (const [name, a] of Object.entries(others)) expect(board, `board vs ${name}`).toBeGreaterThan(a)
    if (vp.width === 1920) expect(board).toBeGreaterThanOrEqual(0.5 * vp.width * vp.height)
  })
}

test('CopperEM branding: window title, menu bar mark and wordmark, Help > About CopperEM', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  await openApp(page)
  await expect(page).toHaveTitle('CopperEM')
  const bar = page.getByRole('menubar')
  await expect(bar.getByText('Copper', { exact: true })).toBeVisible()
  await expect(bar.getByText('EM', { exact: true })).toBeVisible()
  // the wordmark font is bundled (no network fetch at run time): both weights load from the app's own origin
  for (const w of ['500', '700']) {
    const faces = await page.evaluate((wt) => document.fonts.load(`${wt} 12px 'Space Grotesk'`, 'CopperEM').then((f) => f.length), w)
    expect(faces, `Space Grotesk ${w}`).toBeGreaterThan(0)
  }
  expect(await page.locator('link[rel="icon"]').getAttribute('href')).toBe('/copperem.svg')
  expect((await page.request.get('/copperem.svg')).ok()).toBe(true)
  await bar.getByRole('menuitem', { name: 'Help' }).click()
  await page.getByRole('menuitem', { name: 'About CopperEM' }).click()
  await expect(page.getByRole('dialog', { name: 'About CopperEM' })).toBeVisible()
  await shot(page, 'task-16b-about')
})

test('run all from the toolbar, screenshots at 1920 and 1600, then a DC finding focuses the board', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openApp(page)
  await runAll(page)
  await page.getByRole('radiogroup', { name: 'Overlay' }).getByRole('radio', { name: 'Voltage drop' }).click()
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await expect(page.getByRole('tab', { name: /^Findings \(\d+\)$/ })).toBeVisible()
  await expect(page.locator('[data-field="run"]')).toHaveText(/DC solve converged in \d+ ms/)
  await page.waitForTimeout(300)
  await noPageScroll(page)
  expect(await wrapped(page)).toEqual([])
  await shot(page, 'task-16-app-1920')

  await page.setViewportSize({ width: 1600, height: 900 })
  await page.waitForTimeout(400)
  await noPageScroll(page)
  expect(await wrapped(page)).toEqual([])
  expect(await cutTags(page, 'table[aria-label="Findings"]')).toEqual([])
  // layer labels (`L3 In2.Cu · PWR` with its ACTIVE pill) fit the 264 px left panel
  expect(await page.locator('[data-layer-label]').evaluateAll((els) => els.filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.textContent))).toEqual([])
  await shot(page, 'task-16b-app-1600')

  // the first DC finding (the engine sorts fail first; DC findings precede PDN ones of the same severity)
  const first = await page.evaluate(() => (window as any).__emsolver.store.getState().dc.result.findings[0])
  await page.getByRole('tab', { name: 'Net classification' }).click()
  await page.locator(`[data-finding="${first.id}"]`).click()
  const st = await page.evaluate(() => {
    const s = (window as any).__emsolver.store.getState()
    return { tab: s.tab, nets: s.selection.nets, layer: s.view.activeLayer }
  })
  expect(st.tab).toBe('board')
  expect(st.nets).toEqual([first.net])
  expect(st.layer).toBe(first.layer)
  // 20 mm of board or more around at_mm, its point ringed
  await expect(page.getByTestId('finding-mark')).toContainText(first.id)
  const view = await page.evaluate(() => {
    const s = (window as any).__emsolver.store.getState()
    const el = document.querySelector('[aria-label="Board view"]') as HTMLElement
    return { cam: s.camera, w: el.clientWidth, h: el.clientHeight }
  })
  expect(Math.min(view.w, view.h) / view.cam.zoom).toBeGreaterThanOrEqual(20)
  expect(Math.min(view.w, view.h) / view.cam.zoom).toBeLessThan(30)

  // a PDN finding opens the board too, from the PDN tab, with its parts outlined
  const pdn = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result.findings.find((f: any) => f.f_hz !== null && f.parts.length))
  await page.getByRole('tab', { name: /PDN impedance/ }).click()
  await page.locator(`[data-finding="${pdn.id}"]`).click()
  const on = await page.evaluate(() => { const s = (window as any).__emsolver.store.getState(); return { tab: s.tab, parts: s.selection.parts } })
  expect(on.tab).toBe('board')
  expect(on.parts).toEqual(expect.arrayContaining(pdn.parts))
  await expect(page.getByTestId('finding-mark')).toContainText(pdn.id)
  expect(errors).toEqual([])
})

test('PDN tab at 1600 x 900 after run all; provenance never cut in the classification and PDN tables', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  await openApp(page)
  await runAll(page)
  await page.getByRole('tab', { name: 'Net classification' }).click()
  await expect(page.locator('[data-row] [data-testid="status"]').first()).toBeVisible()
  expect(await cutTags(page, '[data-net-list]')).toEqual([])

  await page.getByRole('tab', { name: /PDN impedance/ }).click()
  const plot = page.getByRole('application', { name: 'Z(f) plot' })
  await expect(plot).toBeVisible()
  const box = (await plot.boundingBox())!
  const f = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result.f as number[])
  const x = 64 + ((Math.log10(12e6) - Math.log10(f[0])) / (Math.log10(f[f.length - 1]) - Math.log10(f[0]))) * (box.width - 80)
  await page.mouse.move(box.x + x, box.y + box.height / 2)
  await expect(page.getByRole('region', { name: 'Plane map at cursor' }).locator('canvas')).toBeVisible({ timeout: 10_000 })
  await expect(page.locator('[data-field="cursor"]')).toHaveText(/^f \d/)
  expect(await cutTags(page, 'table[aria-label="Markers"]')).toEqual([])
  // the demo's GND zone on B.Cu has no fill, so the rail's results are UNVALIDATED next to pending confirmation
  expect(await cutTags(page, 'section[aria-label="Cursor"]')).toEqual([])
  await noPageScroll(page)
  expect(await wrapped(page)).toEqual([])
  await page.waitForTimeout(200)
  // the Z(f) legend never covers a marker label (Task 16b)
  const legend = await page.locator('[data-legend]').boundingBox()
  expect(legend).not.toBeNull()
  const result = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result)
  const marks = markerLabelBoxes(result, box.width, box.height, yRange(result))
  expect(marks.length).toBeGreaterThan(0)
  for (const m of marks) {
    const l = { x0: legend!.x - box.x, y0: legend!.y - box.y, x1: legend!.x - box.x + legend!.width, y1: legend!.y - box.y + legend!.height }
    expect(l.x1 <= m.x0 || l.x0 >= m.x1 || l.y1 <= m.y0 || l.y0 >= m.y1, `legend ${JSON.stringify(l)} vs marker ${JSON.stringify(m)}`).toBe(true)
  }
  await shot(page, 'task-16b-pdn')
})

test.describe('Task 22: PDN tab on the plane model at 1600 x 1000 (device scale 2)', () => {
  test.use({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 })

  test('PDN plane model: legacy curve, port selector, run quality, plane map per cavity, Touchstone export', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    await openApp(page)
    await runAll(page)
    await page.getByRole('tab', { name: /PDN impedance/ }).click()
    const result = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result)
    expect(result.model).toBe('2d')
    // the demo project has no plane_model: the one-time note says the numbers changed
    await expect(page.getByRole('note', { name: 'Plane model note' }))
      .toContainText('PDN numbers now come from the plane model; the legacy curve is shown for comparison')

    const plot = page.getByRole('application', { name: 'Z(f) plot' })
    await expect(plot).toBeVisible()
    const box = (await plot.boundingBox())!
    const f = result.f as number[]
    const x = 64 + ((Math.log10(12e6) - Math.log10(f[0])) / (Math.log10(f[f.length - 1]) - Math.log10(f[0]))) * (box.width - 80)
    await page.mouse.move(box.x + x, box.y + box.height / 2)
    const card = page.getByRole('region', { name: 'Plane map at cursor' })
    await expect(card.locator('canvas')).toBeVisible({ timeout: 10_000 })

    // curves: the sign-off curve and the legacy model's dashed A/B curve, named in the legend
    const legend = page.locator('[data-legend]')
    await expect(legend).toContainText('U1 · plane model (2D)')
    await expect(legend).toContainText('Legacy (lumped + rectangle)')
    // the port selector lists the load ports, the sign-off port first and marked
    const port = page.getByRole('toolbar', { name: 'Plot options' }).getByRole('combobox', { name: 'Port' })
    await expect(port.locator('option').first()).toHaveText('U1 · sign-off')
    // run quality of the plane model
    const q = page.getByRole('region', { name: 'Run quality' })
    await expect(q).toContainText('2D plane model')
    await expect(q).toContainText('✓ converged')
    await expect(q.getByText('h/2', { exact: true })).toBeVisible()
    // the plane map of the cavity, with a marker per port of its kind from the result's ports
    await expect(card.getByRole('combobox', { name: 'Cavity' })).toHaveValue('In1.Cu/In2.Cu')
    const kinds = await card.locator('[data-port]').evaluateAll((els) => els.map((e) => e.getAttribute('data-kind')).sort())
    expect(kinds).toEqual(['decap', 'decap', 'decap', 'decap', 'decap', 'decap', 'load', 'vrm'])
    await expect(card).toContainText('at the pads')

    // docked layout: no page scroll, nothing wraps, the plot header fits its strip
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    const strip = await page.getByRole('toolbar', { name: 'Plot options' }).evaluate((e) => ({ sw: e.scrollWidth, cw: e.clientWidth }))
    expect(strip.sw).toBeLessThanOrEqual(strip.cw)
    expect(await cutTags(page, 'section[aria-label="Run quality"]')).toEqual([])
    // every pill of the PDN column (cursor, plane map scale and pads value, derivation, run quality) stays inside it
    const pills = await page.evaluate(() => {
      const aside = document.querySelector('aside[aria-label="PDN panel"]') as HTMLElement
      const right = aside.getBoundingClientRect().left + aside.clientWidth
      return [...aside.querySelectorAll('span')].filter((e) => /^(STALE|UNVALIDATED|LIVE)( \+\d)?$/.test(e.textContent ?? ''))
        .map((e) => e.getBoundingClientRect()).filter((r) => r.width < 1 || r.right > right + 0.5).length
    })
    expect(pills).toBe(0)
    await page.waitForTimeout(200)
    await shot(page, 'task-22-pdn-plane')

    // Export Touchstone…: the path dialog, then the engine writes the job's port matrix (8 ports on the demo rail)
    const dir = await mkdtemp(path.join(tmpdir(), 'copperem-touchstone-'))
    try {
      await page.getByRole('button', { name: 'Export Touchstone…' }).click()
      await page.getByRole('dialog').getByLabel('Path').fill(path.join(dir, 'vdd'))
      await page.getByRole('dialog').getByLabel('Path').press('Enter')
      const out = path.join(dir, 'vdd.s8p')
      await expect.poll(() => readFile(out, 'utf8').then((t) => t.length, () => 0), { timeout: 60_000 }).toBeGreaterThan(1000)
      expect(await readFile(out, 'utf8')).toContain('# Hz Z RI R 1')
    } finally { await rm(dir, { recursive: true, force: true }) }
    expect(errors).toEqual([])
  })

  test('PDN decap effectiveness table: a row per decap port, the share follows the cursor, a row click selects the part', async ({ page }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
    await openApp(page)
    await runAll(page)
    await page.getByRole('tab', { name: /PDN impedance/ }).click()
    await page.getByRole('tab', { name: 'Decap effectiveness' }).click()
    const table = page.getByRole('table', { name: 'Decap effectiveness' })
    await expect(table).toBeVisible()
    await expect(table.getByRole('columnheader')).toHaveText([/^Ref/, /^Value/, /^Distance \(mm\)/, /^L_eff to load \(pH\)/, /^Share \(A\/A\)/, /^ΔZ max if removed \(mΩ\)/, /^Connection/])
    const rows = table.locator('tbody tr')
    await expect(rows).toHaveCount(6) // the demo's six decap ports
    // every demo decap reaches the planes through its own vias
    await expect(rows.locator('td:nth-child(7)')).toHaveText(Array(6).fill('vias'))
    await expect(rows.locator('td:nth-child(7)').first()).toHaveAttribute('title', 'through vias')
    // the engine's relief pads and hold reasons reach the app (docs/rpc.md `relief`, `hold`): no demo port is in the
    // relief form, and the demo's models pending confirmation hold its PDN result in the report's words
    const wire = await page.evaluate(() => {
      const r = (window as any).__emsolver.store.getState().pdn.result
      return { relief: r.ports.map((p: any) => p.relief), hold: r.hold as string[] }
    })
    expect(wire.relief.length).toBeGreaterThan(0)
    expect(wire.relief.every((r: unknown) => Array.isArray(r) && r.length === 0)).toBe(true)
    expect(wire.hold[0]).toMatch(/^pending confirmation: /)
    expect(wire.hold.some((h) => h.includes('thermal relief'))).toBe(false)
    const caption = page.getByTestId('decap-eff-caption')
    await expect(caption).toContainText('A/A at U1')
    await expect(caption).toContainText('share at M1')
    const own = (await caption.textContent())!

    // hover 12 MHz on the plot: the share header's frequency follows the cursor (nearest sample to 12 MHz)
    const plot = page.getByRole('application', { name: 'Z(f) plot' })
    const box = (await plot.boundingBox())!
    const f = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result.f as number[])
    const x = 64 + ((Math.log10(12e6) - Math.log10(f[0])) / (Math.log10(f[f.length - 1]) - Math.log10(f[0]))) * (box.width - 80)
    await page.mouse.move(box.x + x, box.y + box.height / 2)
    await expect(caption).toContainText(/share at 1\d\.\d MHz|share at 1\d\.\d+ MHz/, { timeout: 15_000 })
    expect(await caption.textContent()).not.toBe(own)
    const shares = await rows.locator('td:nth-child(5)').allTextContents()
    expect(shares.every((t) => /^\d+\.\d+$/.test(t))).toBe(true)
    expect(await table.textContent()).not.toContain('%')

    // a row click selects the part (the board's selection)
    const ref = (await rows.nth(2).locator('td').first().textContent())!
    await rows.nth(2).click()
    await expect(rows.nth(2)).toHaveAttribute('aria-selected', 'true')
    expect(await page.evaluate(() => (window as any).__emsolver.store.getState().selection.parts)).toEqual([ref])

    // docked layout: no page scroll, nothing wraps, the header and every cell stay on one line
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    const tall = await table.evaluate((t) => [...t.querySelectorAll('th, td')].filter((e) => e.getBoundingClientRect().height > 27).length)
    expect(tall).toBe(0)
    await page.waitForTimeout(200)
    await shot(page, 'task-23-decap-table')
    expect(errors).toEqual([])
  })
})

test('classification at 1280 x 720 after run all: Status, every tag and the row actions stay inside the net list', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openApp(page)
  await runAll(page)
  await page.getByRole('tab', { name: 'Net classification' }).click()
  await expect(page.locator('[data-row] [data-testid="status"]').first()).toBeVisible()
  await page.waitForTimeout(200)
  const outside = await page.evaluate(() => {
    const list = document.querySelector('[data-net-list]:has([role="columnheader"])')!
    const l = list.getBoundingClientRect()
    const out: string[] = []
    const check = (what: string, el: Element) => {
      const r = el.getBoundingClientRect()
      if (r.width < 1 || r.left < l.left - 0.5 || r.right > l.left + list.clientWidth + 0.5) out.push(`${what} [${Math.round(r.left)}..${Math.round(r.right)}] list [${Math.round(l.left)}..${Math.round(l.left + list.clientWidth)}]`)
    }
    const rows = list.querySelectorAll('[data-row]')
    for (const row of rows) {
      const name = row.getAttribute('data-row')!
      check(`status of ${name}`, row.querySelector('[data-testid="status"]')!)
      for (const b of row.querySelectorAll('button[aria-label^="Confirm"], button[aria-label^="Highlight"]')) check(`${b.getAttribute('aria-label')}`, b)
      for (const el of row.querySelectorAll('span')) if (/^(STALE|NOT CONVERGED|UNVALIDATED|pending confirmation)$/.test(el.textContent ?? '')) check(`tag ${el.textContent} of ${name}`, el)
    }
    return { out, rows: rows.length, tags: [...list.querySelectorAll('[data-row] span')].filter((e) => /^(STALE|NOT CONVERGED|UNVALIDATED|pending confirmation)$/.test(e.textContent ?? '')).length }
  })
  expect(outside.rows).toBeGreaterThan(0)
  expect(outside.out).toEqual([])
  expect(await cutTags(page, '[data-net-list]')).toEqual([])
  await noPageScroll(page)
  await shot(page, 'task-16-classification-1280')
})

test('classification at 1280 x 720 with STALE + UNVALIDATED + pending: the compact pill, Status and the actions stay inside the net list', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openApp(page)
  await runAll(page)
  // The demo has no unvalidated warning: inject one (dev hook) and mark both results stale.
  await page.evaluate(() => {
    const st = (window as any).__emsolver.store
    const { dc, pdn } = st.getState()
    const unv = { severity: 'unvalidated', text: 'injected for the layout check' }
    st.setState({
      dc: { ...dc, stale: true, result: { ...dc.result, warnings: [...dc.result.warnings, unv] } },
      pdn: { ...pdn, stale: true, result: { ...pdn.result, warnings: [...pdn.result.warnings, unv] } },
    })
  })
  await page.getByRole('tab', { name: 'Net classification' }).click()
  await expect(page.locator('[data-row] [data-testid="status"]').first()).toBeVisible()
  await page.waitForTimeout(200)
  const r = await page.evaluate(() => {
    const list = document.querySelector('[data-net-list]:has([role="columnheader"])')!
    const right = list.getBoundingClientRect().left + list.clientWidth
    const left = list.getBoundingClientRect().left
    const s = (window as any).__emsolver.store.getState()
    const net = s.project.rails[s.activeRail].net
    const rail = [...list.querySelectorAll('[data-row]')].find((row) => row.getAttribute('data-row') === net)
    if (!rail) return { error: 'no rail row' }
    const inside = (el: Element | null) => { if (!el) return false; const b = el.getBoundingClientRect(); return b.width > 1 && b.left >= left - 0.5 && b.right <= right + 0.5 }
    const pill = rail.querySelector('[aria-label*="STALE"]')
    return {
      status: inside(rail.querySelector('[data-testid="status"]')),
      confirm: inside(rail.querySelector('button[aria-label^="Confirm"]')),
      highlight: inside(rail.querySelector('button[aria-label^="Highlight"]')),
      pill: pill ? { text: pill.textContent, label: pill.getAttribute('aria-label'), inside: inside(pill) } : null,
    }
  })
  expect(r).not.toHaveProperty('error')
  expect(r).toMatchObject({ status: true, confirm: true, highlight: true })
  // at this width the full tags cannot fit: one compact pill that lists them all
  expect((r as any).pill).toMatchObject({ text: 'STALE +2', label: 'STALE, UNVALIDATED, pending confirmation', inside: true })
  await noPageScroll(page)
  await shot(page, 'task-16-classification-1280-tags')
})
