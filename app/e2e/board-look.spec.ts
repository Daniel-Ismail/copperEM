import { test, expect, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'

// The board harness (src/test-pages/board.tsx) on the real engine through the dev bridge, at 1600 x 900.
// Screenshots go to the SDD workspace for a visual check against docs/mockup/board-fit.png and board-zoomed.png.
const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))
const OUT = fileURLToPath(new URL('../../.superpowers/sdd/2026-12-12-desktop-app/', import.meta.url))

test.use({ viewport: { width: 1600, height: 900 } })

async function open(page: Page, extra = '') {
  await page.goto(`/src/test-pages/board.html?project=${encodeURIComponent(DEMO)}${extra}`)
  await page.waitForFunction(() => (window as any).__board?.ready, null, { timeout: 60_000 })
  expect(await page.evaluate(() => (window as any).__board.error)).toBe('')
  await page.evaluate(() => document.fonts.ready)
  await page.waitForTimeout(300) // a few animation frames
}

/** Count of copper-canvas pixels that differ from the board background #001023. */
function nonBackground(page: Page) {
  return page.evaluate(() => {
    const c = document.querySelector('canvas[data-layer="copper"]') as HTMLCanvasElement
    const gl = c.getContext('webgl2') as WebGL2RenderingContext
    const px = new Uint8Array(c.width * c.height * 4)
    gl.readPixels(0, 0, c.width, c.height, gl.RGBA, gl.UNSIGNED_BYTE, px)
    let n = 0
    for (let i = 0; i < px.length; i += 4) if (Math.abs(px[i]) + Math.abs(px[i + 1] - 0x10) + Math.abs(px[i + 2] - 0x23) > 6) n++
    return { n, total: c.width * c.height }
  })
}

/** Page coordinates of board point (x, y) mm. */
function pagePoint(page: Page, x: number, y: number) {
  return page.evaluate(([wx, wy]) => {
    const st = (window as any).__board.store.getState()
    const el = document.querySelector('[aria-label="Board view"]') as HTMLElement
    const r = el.getBoundingClientRect()
    const c = st.camera
    return [r.left + (wx - c.cx) * c.zoom + r.width / 2, r.top + (wy - c.cy) * c.zoom + r.height / 2] as [number, number]
  }, [x, y])
}

test('board look: layout only, fitted', async ({ page }) => {
  await open(page)
  const px = await nonBackground(page)
  expect(px.n).toBeGreaterThan(0.05 * px.total)
  await expect(page.getByText('100 %')).toBeVisible()
  await page.screenshot({ path: `${OUT}task-11-board-fit.png` })
})

test('board look: voltage drop after a DC run, then zoomed with a probe and the tooltip', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  const px = await nonBackground(page)
  expect(px.n).toBeGreaterThan(0.05 * px.total)
  await page.screenshot({ path: `${OUT}task-11-board-drop.png` })

  // like docs/mockup/board-zoomed.png: 260 % around the DDR via row, a probe, hovering the plane
  await page.evaluate(() => {
    const st = (window as any).__board.store.getState()
    st.setCamera({ cx: 66, cy: 20, zoom: st.camera.zoom * 2.6 })
  })
  await page.waitForTimeout(100)
  const board = page.getByRole('application', { name: 'Board view' })
  await board.focus()
  await page.keyboard.press('p')
  const [px1, py1] = await pagePoint(page, 70, 22)
  await page.mouse.click(px1, py1)
  await page.keyboard.press('s')
  const [hx, hy] = await pagePoint(page, 58.5, 24.2)
  await page.mouse.move(hx, hy)
  await expect(page.getByRole('tooltip')).toBeVisible()
  await expect(page.getByRole('img', { name: /Navigator/ })).toBeVisible()
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}task-11-board-zoomed.png` })
})

test('left panel look: layers, nets and buses, display', async ({ page }) => {
  await open(page)
  const panel = page.getByRole('complementary', { name: 'Left panel' })
  await expect(panel).toBeVisible()
  await expect(panel.getByText('L3 In2.Cu · PWR')).toBeVisible()
  await expect(panel.getByText('ACTIVE')).toBeVisible()
  expect(await page.locator('[data-row]').count()).toBeGreaterThan(0)
  await page.screenshot({ path: `${OUT}task-12-left-panel.png` })
})

test('classification look: net table, sources and rules after a DC and PDN run', async ({ page }) => {
  await open(page, '&run=dc&view=classification')
  await expect(page.getByRole('group', { name: 'Classification sources' })).toBeVisible()
  await expect(page.getByRole('table', { name: 'Classification rules' })).toBeVisible()
  expect(await page.locator('[data-row]').count()).toBeGreaterThan(5)
  await expect(page.locator('[data-row] [data-testid="status"]').filter({ hasText: /^(Fail|Pass|Not signed off)$/ }).first()).toBeVisible()
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight)).toBe(true)
  await page.screenshot({ path: `${OUT}task-13-classification.png` })
})

test('right panel look: cursor, selection, distribution, setup and run quality after a DC and PDN run', async ({ page }) => {
  await open(page, '&run=dc')
  const panel = page.getByRole('complementary', { name: 'Right panel' })
  await expect(panel).toBeVisible()
  await page.evaluate(() => (window as any).__board.store.getState().select('part', 'U1'))
  const [hx, hy] = await pagePoint(page, 58.5, 24.2)
  await page.mouse.move(hx, hy)
  await expect(panel.getByRole('region', { name: 'Cursor' }).getByText(/^\d+\.\d\d mV$/)).toBeVisible()
  await expect(panel.getByRole('region', { name: 'Cursor' }).getByText(/converged/)).toBeVisible()
  await expect(panel.getByRole('region', { name: 'Selection' }).getByText(/converged/)).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Run all' })).toBeEnabled()
  await expect(panel.locator('canvas[data-histogram]')).toBeVisible()
  // one internal scroller: the page itself never scrolls, no section header wraps
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight)).toBe(true)
  expect(await panel.locator('.ph').evaluateAll((els) => els.every((e) => e.scrollWidth <= e.clientWidth))).toBe(true)
  await page.screenshot({ path: `${OUT}task-14-right-panel.png` })
  // the column scrolls on its own: 40 px into Selection its header is pinned to the top of the column
  const setup = panel.getByRole('region', { name: 'Selection' })
  const top = (await setup.boundingBox())!.y - (await panel.boundingBox())!.y
  await panel.evaluate((el, y) => { el.scrollTop = y }, top + 40)
  expect(await panel.evaluate((el) => el.scrollTop)).toBeGreaterThan(top)
  expect((await setup.locator('.ph').boundingBox())!.y).toBeCloseTo((await panel.boundingBox())!.y, 0)
  await panel.evaluate((el) => { el.scrollTop = el.scrollHeight })
  await page.screenshot({ path: `${OUT}task-14-right-panel-bottom.png`, clip: { x: 1300, y: 0, width: 300, height: 900 } })
})

test('PDN look: Z(f) plot hovered at 12 MHz with the linked plane map, tables and target derivation', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await open(page, '&run=dc&view=pdn')
  const plot = page.getByLabel('Z(f) plot')
  await expect(plot).toBeVisible()
  const box = (await plot.boundingBox())!
  const f = await page.evaluate(() => (window as any).__board.store.getState().pdn.result.f as number[])
  // x of 12 MHz on the log axis (plot margins 64 / 16 px)
  const x = 64 + ((Math.log10(12e6) - Math.log10(f[0])) / (Math.log10(f[f.length - 1]) - Math.log10(f[0]))) * (box.width - 80)
  await page.mouse.move(box.x + x, box.y + box.height / 2)
  const card = page.getByRole('region', { name: 'Plane map at cursor' })
  await expect(card.locator('canvas')).toBeVisible({ timeout: 10_000 })
  await expect(card.getByText('rectangular approximation')).toBeVisible()
  const hz = await page.evaluate(() => (window as any).__board.store.getState().cursorF as number)
  expect(hz).toBeGreaterThan(11e6); expect(hz).toBeLessThan(13e6)
  await expect(page.getByRole('table', { name: 'Markers' })).toBeVisible()
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight)).toBe(true)
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}task-15-pdn.png` })
  expect(errors).toEqual([])
})

test('in the browser: wheel zooms about the cursor without scrolling the page, drag pans', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  await open(page)
  /** Board point (mm) under page pixel (px, py). */
  const worldAt = (px: number, py: number) => page.evaluate(([sx, sy]) => {
    const c = (window as any).__board.store.getState().camera
    const r = (document.querySelector('[aria-label="Board view"]') as HTMLElement).getBoundingClientRect()
    return [(sx - r.left - r.width / 2) / c.zoom + c.cx, (sy - r.top - r.height / 2) / c.zoom + c.cy]
  }, [px, py])
  const [fx, fy] = await pagePoint(page, 40, 20)
  const x = Math.round(fx), y = Math.round(fy)
  const before = await worldAt(x, y)
  await page.mouse.move(x, y)
  await page.mouse.wheel(0, -300)
  await expect(page.getByText('157 %')).toBeVisible() // 1.0015 ** 300 = 1.57
  const after = await worldAt(x, y)
  expect(after[0]).toBeCloseTo(before[0], 6)
  expect(after[1]).toBeCloseTo(before[1], 6)
  expect(await page.evaluate(() => document.scrollingElement!.scrollTop)).toBe(0)
  await page.mouse.down()
  await page.mouse.move(x + 100, y + 40, { steps: 5 })
  await page.mouse.up()
  const panned = await worldAt(x + 100, y + 40)
  expect(panned[0]).toBeCloseTo(before[0], 6)
  expect(panned[1]).toBeCloseTo(before[1], 6)
  expect(errors).toEqual([])
})

// ---- Task 16b: the board visual pass ------------------------------------------------------------------------------

/** RGBA of the copper canvas at page point (px, py) (dpr 1: one device pixel per CSS pixel). */
function copperPixel(page: Page, px: number, py: number) {
  return page.evaluate(([x, y]) => {
    const c = document.querySelector('canvas[data-layer="copper"]') as HTMLCanvasElement
    const r = c.getBoundingClientRect()
    const gl = c.getContext('webgl2') as WebGL2RenderingContext
    const out = new Uint8Array(4)
    gl.readPixels(Math.floor(x - r.left), c.height - 1 - Math.floor(y - r.top), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, out)
    return [...out]
  }, [px, py])
}
const frames = (page: Page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))

test('board look 16b: an F.Cu trace reads through the DC map with traces over the heatmap on, and not with it off', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await expect(page.getByTestId('legend-mark')).toHaveText('25.5 mV budget') // 3 % of 0.85 V
  // the 1 mm SW_CORE trace on F.Cu from U3 (12, 17.4) to (18, 17.4), over the +0V85_CORE plane on In2.Cu
  const [x, y] = await pagePoint(page, 15.5, 17.4)
  const on = await copperPixel(page, x, y)
  await page.getByRole('checkbox', { name: 'Signal traces over heatmap' }).click()
  await frames(page)
  const off = await copperPixel(page, x, y)
  await page.evaluate(() => {
    const st = (window as any).__board.store.getState()
    st.setView({ visible: { ...st.view.visible, 'F.Cu': false } })
  })
  await frames(page)
  const heat = await copperPixel(page, x, y)
  // off: the pixel is the heat colour alone (identical with F.Cu hidden altogether)
  for (let i = 0; i < 3; i++) expect(Math.abs(off[i] - heat[i])).toBeLessThanOrEqual(1)
  // on: the F.Cu colour #C83434 at 0.55 over that heat colour
  const fcu = [0xc8, 0x34, 0x34]
  for (let i = 0; i < 3; i++) expect(Math.abs(on[i] - (0.55 * fcu[i] + 0.45 * heat[i]))).toBeLessThanOrEqual(4)
  expect(Math.abs(on[0] - off[0]) + Math.abs(on[1] - off[1]) + Math.abs(on[2] - off[2])).toBeGreaterThan(40)
})

test('board look 16b: screenshots at fit and at 260 % over C30–C33', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}task-16b-board-fit.png` })
  await page.evaluate(() => {
    const st = (window as any).__board.store.getState()
    st.setCamera({ cx: 68, cy: 14, zoom: st.camera.zoom * 2.6 })
  })
  await page.waitForTimeout(100)
  await expect(page.getByText('260 %')).toBeVisible()
  const [hx, hy] = await pagePoint(page, 60, 22)
  await page.mouse.move(hx, hy)
  await expect(page.getByRole('tooltip')).toBeVisible()
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}task-16b-board-zoomed.png` })
})
