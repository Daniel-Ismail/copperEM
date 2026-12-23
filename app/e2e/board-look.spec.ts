import { test, expect, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { shot } from './shots'

// The board harness (src/test-pages/board.tsx) on the real engine through the dev bridge, at 1600 x 900.
// Screenshots (shots.ts) are for a visual check against docs/mockup/board-fit.png and board-zoomed.png; each is named for
// the task that owns it and reaches the SDD workspace only when E2E_SHOTS names that task.
const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))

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
  await shot(page, 'task-11-board-fit')
})

test('board look: voltage drop after a DC run, then zoomed with a probe and the tooltip', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  const px = await nonBackground(page)
  expect(px.n).toBeGreaterThan(0.05 * px.total)
  await shot(page, 'task-11-board-drop')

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
  await shot(page, 'task-11-board-zoomed')
})

test('left panel look: layers, nets and buses, display', async ({ page }) => {
  await open(page)
  const panel = page.getByRole('complementary', { name: 'Left panel' })
  await expect(panel).toBeVisible()
  await expect(panel.getByText('L3 In2.Cu · PWR')).toBeVisible()
  await expect(panel.getByText('ACTIVE')).toBeVisible()
  expect(await page.locator('[data-row]').count()).toBeGreaterThan(0)
  await shot(page, 'task-12-left-panel')
})

test('classification look: net table, sources and rules after a DC and PDN run', async ({ page }) => {
  await open(page, '&run=dc&view=classification')
  await expect(page.getByRole('group', { name: 'Classification sources' })).toBeVisible()
  await expect(page.getByRole('table', { name: 'Classification rules' })).toBeVisible()
  expect(await page.locator('[data-row]').count()).toBeGreaterThan(5)
  await expect(page.locator('[data-row] [data-testid="status"]').filter({ hasText: /^(Fail|Pass|Not signed off)$/ }).first()).toBeVisible()
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight)).toBe(true)
  await shot(page, 'task-13-classification')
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
  await shot(page, 'task-14-right-panel')
  // the column scrolls on its own: 40 px into Selection its header is pinned to the top of the column
  const setup = panel.getByRole('region', { name: 'Selection' })
  const top = (await setup.boundingBox())!.y - (await panel.boundingBox())!.y
  await panel.evaluate((el, y) => { el.scrollTop = y }, top + 40)
  expect(await panel.evaluate((el) => el.scrollTop)).toBeGreaterThan(top)
  expect((await setup.locator('.ph').boundingBox())!.y).toBeCloseTo((await panel.boundingBox())!.y, 0)
  await panel.evaluate((el) => { el.scrollTop = el.scrollHeight })
  await shot(page, 'task-14-right-panel-bottom', { clip: { x: 1300, y: 0, width: 300, height: 900 } })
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
  // the demo rail runs on the plane model: the map is of its cavity, named under it (Task 22)
  await expect(card.getByRole('combobox', { name: 'Cavity' })).toHaveValue('In1.Cu/In2.Cu')
  const hz = await page.evaluate(() => (window as any).__board.store.getState().cursorF as number)
  expect(hz).toBeGreaterThan(11e6); expect(hz).toBeLessThan(13e6)
  await expect(page.getByRole('table', { name: 'Markers' })).toBeVisible()
  expect(await page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight)).toBe(true)
  await page.waitForTimeout(200)
  await shot(page, 'task-15-pdn')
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
  // on: the F.Cu colour #C83434, lifted 25 % toward white (R38), at 0.55 over that heat colour
  const fcu = [0xc8, 0x34, 0x34].map((v) => v + (255 - v) * 0.25)
  for (let i = 0; i < 3; i++) expect(Math.abs(on[i] - (0.55 * fcu[i] + 0.45 * heat[i]))).toBeLessThanOrEqual(4)
  expect(Math.abs(on[0] - off[0]) + Math.abs(on[1] - off[1]) + Math.abs(on[2] - off[2])).toBeGreaterThan(40)
})

/** CIE76 ΔE between two sRGB colours (D65). */
function deltaE(a: number[], b: number[]): number {
  const lab = (p: number[]) => {
    const [r, g, bl] = p.slice(0, 3).map((c) => { const v = c / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 })
    const f = (t: number) => (t > 216 / 24389 ? Math.cbrt(t) : (24389 / 27 * t + 16) / 116)
    const x = f((0.4124 * r + 0.3576 * g + 0.1805 * bl) / 0.95047), y = f(0.2126 * r + 0.7152 * g + 0.0722 * bl), z = f((0.0193 * r + 0.1192 * g + 0.9505 * bl) / 1.08883)
    return [116 * y - 16, 500 * (x - y), 200 * (y - z)]
  }
  const p = lab(a), q = lab(b)
  return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2])
}
const relLum = (p: number[]) => 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]

test('board look 16b: F.Cu traces over the map stand out from the heat at its hot and cool ends, on every colormap', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  // hot: DDR_DQ1 (0.1 mm, y 15.5) right of U1, beside DDR_DQ2 (y 14.5); cool: SW_CORE (1 mm, y 17.4) at the VRM
  const spots = [
    { name: 'hot', cx: 78, trace: 15.5, heat: 15.0, hw: 0.05 },
    { name: 'cool', cx: 16, trace: 17.4, heat: 18.6, hw: 0.5 },
  ]
  for (const cmap of ['Turbo', 'Viridis', 'Cividis (CVD-safe)']) {
    await page.getByRole('combobox', { name: 'Colormap' }).selectOption({ label: cmap })
    for (const s of spots) {
      await page.evaluate(([x, y]) => (window as any).__board.store.getState().setCamera({ cx: x, cy: y, zoom: 80 }), [s.cx, s.trace])
      await frames(page)
      const [x, y] = await pagePoint(page, s.cx, s.trace)
      const [, hy] = await pagePoint(page, s.cx, s.heat)
      const body = await copperPixel(page, x, y)
      const heat = await copperPixel(page, x, hy)
      if (cmap === 'Turbo' && s.name === 'hot') expect(heat[0], `Turbo red end at the DDR traces: ${heat}`).toBeGreaterThan(heat[1] + 60)
      if (cmap === 'Turbo' && s.name === 'cool') expect(heat[2], `Turbo blue end at the VRM: ${heat}`).toBeGreaterThan(heat[0])
      expect(deltaE(body, heat), `${cmap} ${s.name}: trace ${body} vs heat ${heat}`).toBeGreaterThanOrEqual(15)
      // the dark edge: within 2 px outside the copper there is a pixel well below the heat's luminance
      const ey = y - s.hw * 80
      const edge = await Promise.all([0.5, 1.5].map((d) => copperPixel(page, x, ey - d)))
      expect(Math.min(...edge.map(relLum)), `${cmap} ${s.name}: edge ${edge.join(' / ')} vs heat ${heat}`).toBeLessThan(0.85 * relLum(heat))
    }
  }
})

test('board look 16b: with traces over the heatmap, hover and clicks pick the F.Cu DDR trace over the plane, in draw order', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  // DDR_DQ1: 0.1 mm on F.Cu from (70, 15.5) to (82, 15.5), over the +0V85_CORE plane on the active In2.Cu
  await page.evaluate(() => {
    const st = (window as any).__board.store.getState()
    st.setCamera({ cx: 76, cy: 15.5, zoom: st.camera.zoom * 4 })
  })
  await frames(page)
  const state = () => page.evaluate(() => {
    const s = (window as any).__board.store.getState()
    return { nets: [...s.selection.nets].sort(), zones: s.selection.zones, cursor: s.cursor }
  })
  const [x, y] = await pagePoint(page, 78, 15.5)
  await page.mouse.move(x, y)
  const tip = page.getByRole('tooltip')
  await expect(tip).toContainText('DDR_DQ1')
  await expect(tip).toContainText('Track · L1 F.Cu')
  await expect(tip).toContainText(/L3 In2\.Cu · \d+\.\d\d mV drop/) // the plane's value, labelled with the plane's layer
  expect((await state()).cursor).toMatchObject({ layer: 'In2.Cu', net: 'DDR_DQ1', netLayer: 'F.Cu' })
  await expect(page.getByRole('region', { name: 'Cursor' }).getByText(/^\d+\.\d\d mV$/)).toBeVisible()
  await page.mouse.click(x, y)
  expect(await state()).toMatchObject({ nets: ['DDR_DQ1'], zones: [] })
  await page.mouse.dblclick(x, y)
  expect((await state()).nets).toEqual(['DDR_DQ0', 'DDR_DQ1', 'DDR_DQ2', 'DDR_DQ3'])
  // traces over the heatmap off: the trace is under the map, so the same click picks the plane
  await page.getByRole('checkbox', { name: 'Signal traces over heatmap' }).click()
  await page.mouse.click(x, y)
  const off = await state()
  expect(off.nets).toEqual([])
  expect(off.zones).toHaveLength(1)
  expect(off.zones[0]).toMatch(/^In2\.Cu#/)
  expect(off.cursor).toMatchObject({ layer: 'In2.Cu', net: '+0V85_CORE' })
})

test('board look 16b: screenshots at fit and at 260 % over C30–C33', async ({ page }) => {
  await open(page, '&run=dc')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await page.waitForTimeout(200)
  await shot(page, 'task-16b-board-fit')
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
  await shot(page, 'task-16b-board-zoomed')
})
