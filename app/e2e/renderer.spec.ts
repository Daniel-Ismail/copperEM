import { test, expect, type Page } from '@playwright/test'

// The harness (src/test-pages/renderer.ts) exposes window.__h.
type Rect = { x0: number; y0: number; x1: number; y1: number; net: number }
type Scene = {
  /** `zones`: pour copper of the layer (drawn after `rects`, and never above the heatmap) */
  layers: { name: string; rects?: Rect[]; zones?: Rect[]; fill?: { n: number; net: number } }[]
  nNets: number
  active?: string | null
  vias?: { layer: string; x: number; y: number; r: number; net: number }[]
}
const CAM = { cx: 10, cy: 10, zoom: 10, w: 200, h: 200, dpr: 1 }
/** CAM shifted half a pixel: the centre of device pixel (x, y) is world (x / 10, y / 10), so pixel 50 is a texel centre. */
const CAM_C = { ...CAM, cx: 9.95, cy: 9.95 }
const rect = (x0: number, y0: number, x1: number, y1: number, net = 1): Rect => ({ x0, y0, x1, y1, net })
const SCENE: Scene = {
  nNets: 3,
  active: 'F.Cu',
  layers: [
    { name: 'B.Cu', rects: [rect(12, 2, 18, 8)] },
    { name: 'In2.Cu', rects: [rect(0, 0, 20, 20)] },
    { name: 'In1.Cu', rects: [rect(12, 12, 18, 18)] },
    { name: 'F.Cu', rects: [rect(2, 2, 8, 8)] },
  ],
}

async function open(page: Page, scene: Scene = SCENE, cam = CAM) {
  await page.goto('/src/test-pages/renderer.html')
  await page.waitForFunction(() => (window as any).__h?.ready)
  await page.evaluate(([s, c]) => (window as any).__h.load(s, c), [scene, cam] as const)
}
const pixel = (page: Page, x: number, y: number): Promise<number[]> =>
  page.evaluate(([px, py]) => (window as any).__h.pixel(px, py), [x, y])
const near = (a: number[], b: number[], tol = 3) => a.slice(0, 3).forEach((v, i) => expect(Math.abs(v - b[i])).toBeLessThanOrEqual(tol))
const lum = (p: number[]) => 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]

test('copper is drawn in its KiCad colour', async ({ page }) => {
  await open(page)
  // F.Cu square (2..8 mm) is centred on screen px (50, 50)
  near(await pixel(page, 50, 50), [0xc8, 0x34, 0x34])
  // outside the board outline: background #001023
  const bg = await pixel(page, 150, 20)
  expect(bg.slice(0, 3)).not.toEqual([0xc8, 0x34, 0x34])
})

test('background is #001023 outside the outline', async ({ page }) => {
  await open(page, { ...SCENE, layers: [{ name: 'F.Cu', rects: [rect(2, 2, 8, 8)] }] }, { ...CAM, cx: 40, cy: 40 })
  near(await pixel(page, 100, 100), [0x00, 0x10, 0x23], 1)
})

test('inactive layers draw at 35 % alpha, the active layer is opaque', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In1.Cu' })
  // F.Cu is inactive now and drawn after In2.Cu (also inactive): fill 06182E, then In2.Cu at 35 %, then F.Cu at 35 %
  const mix = (a: number[], b: number[]) => a.map((v, i) => 0.35 * v + 0.65 * b[i])
  const fill = [0x06, 0x18, 0x2e]
  near(await pixel(page, 50, 50), mix([0xc8, 0x34, 0x34], mix([0xce, 0x7d, 0x2c], fill)), 4)
  near(await pixel(page, 150, 150), [0x7f, 0xc8, 0x7f]) // In1.Cu active, opaque
})

test('NaN heatmap cells show the copper beneath', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 1, cells: [null, 1], cmap: 'viridis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM_C)
  near(await pixel(page, 50, 50), [0xce, 0x7d, 0x2c]) // left cell NaN (grid covers world 0..20 x 0..10): copper beneath
  near(await pixel(page, 150, 50), [253, 231, 37], 1) // right cell centre: viridis[255]
})

test('heatmap rows run in +y (row j at y0 + (j + 0.5) h) with no flip', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  // 1 column x 2 rows: row 0 (y 0..10, top of screen) t=0, row 1 (y 10..20) t=1
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 1, ny: 2, cells: [0, 1], cmap: 'viridis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM_C) // texel centres: the filtered value is the cell's own
  near(await pixel(page, 50, 50), [68, 1, 84], 1)
  near(await pixel(page, 50, 150), [253, 231, 37], 1)
  // swap the colormap: LUT-only change
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 1, ny: 2, cells: [0, 1], cmap: 'cividis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM_C)
  near(await pixel(page, 50, 50), [0, 34, 78], 1)
})

test('draw calls are independent of shape count', async ({ page }) => {
  const stats = async (n: number) => {
    const sc: Scene = {
      nNets: 3,
      active: 'F.Cu',
      layers: ['B.Cu', 'In2.Cu', 'In1.Cu', 'F.Cu'].map((name) => ({ name, fill: { n: n / 4, net: 1 } })),
      vias: Array.from({ length: n / 10 }, (_, i) => ({ layer: 'F.Cu', x: (i % 100) * 0.2, y: Math.floor(i / 100) * 0.2, r: 0.05, net: 1 })),
    }
    await open(page, sc)
    return page.evaluate((c) => (window as any).__h.render(c), CAM)
  }
  const s1 = await stats(100)
  const s2 = await stats(50_000)
  expect(s2.drawCalls).toBe(s1.drawCalls)
  expect(s2.drawCalls).toBeLessThanOrEqual(2 * 4 + 3)
  expect(s2.triangles).toBeGreaterThan(s1.triangles * 100)
})

test('dimmed nets draw darker than highlighted ones; hidden nets are not drawn', async ({ page }) => {
  const sc: Scene = { nNets: 3, active: 'F.Cu', layers: [{ name: 'F.Cu', rects: [rect(1, 1, 5, 5, 1), rect(7, 1, 11, 5, 2), rect(13, 1, 17, 5, 3)] }] }
  await open(page, sc)
  const at = (wx: number) => pixel(page, (wx - 10) * 10 + 100, (3 - 10) * 10 + 100)
  const normal = lum(await at(3))
  // state indexed by net id: [none, net1, net2, net3]
  await page.evaluate((c) => { (window as any).__h.netState([0, 1, 2, 3]); return (window as any).__h.render(c) }, CAM)
  const hi = lum(await at(3))
  const dim = lum(await at(9))
  const hidden = await at(15)
  expect(hi).toBeGreaterThan(normal + 10)
  expect(dim).toBeLessThan(normal * 0.5)
  expect(hi).toBeGreaterThan(dim * 2)
  near(hidden, [0x06, 0x18, 0x2e], 2) // outline fill only
})

test('net state beyond 4096 nets (2-D texture wrap)', async ({ page }) => {
  const sc: Scene = { nNets: 5000, active: 'F.Cu', layers: [{ name: 'F.Cu', rects: [rect(1, 1, 5, 5, 4999), rect(7, 1, 11, 5, 4500), rect(13, 1, 17, 5, 4095)] }] }
  await open(page, sc)
  const state = Array(5001).fill(0)
  state[4999] = 3
  state[4500] = 2
  await page.evaluate((s) => (window as any).__h.netState(s), state)
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
  const y = (3 - 10) * 10 + 100
  near(await pixel(page, (3 - 10) * 10 + 100, y), [0x06, 0x18, 0x2e], 2) // net 4999 hidden
  const dim = await pixel(page, (9 - 10) * 10 + 100, y)
  near(dim, [0xc8 * 0.25, 0x34 * 0.25, 0x34 * 0.25], 4)
  near(await pixel(page, (15 - 10) * 10 + 100, y), [0xc8, 0x34, 0x34]) // 4095 untouched
})

test('hidden layers are not drawn; setLayerStyle colour override applies', async ({ page }) => {
  await open(page)
  await page.evaluate((c) => { (window as any).__h.style('F.Cu', { visible: true, color: '#00FF00', alpha: 1 }); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 50, 50), [0, 255, 0])
  await page.evaluate((c) => { (window as any).__h.style('F.Cu', { visible: false, color: '#00FF00', alpha: 1 }); return (window as any).__h.render(c) }, CAM)
  // In2.Cu is now the visible copper there, inactive: 35 % of CE7D2C over the outline fill 06182E
  near(await pixel(page, 50, 50), [0.35 * 0xce + 0.65 * 0x06, 0.35 * 0x7d + 0.65 * 0x18, 0.35 * 0x2c + 0.65 * 0x2e], 4)
})

test('backing store follows the device pixel ratio', async ({ page }) => {
  await open(page, SCENE, { ...CAM, dpr: 2 })
  const size = await page.evaluate(() => (window as any).__h.size())
  expect(size).toEqual([400, 400])
  near(await pixel(page, 100, 100), [0xc8, 0x34, 0x34]) // device px of the same world point
  const f = await page.evaluate(() => (window as any).__h.render({ cx: 10, cy: 10, zoom: 10, w: 150, h: 100, dpr: 1.5 }))
  expect(f.drawCalls).toBeGreaterThan(0)
  expect(await page.evaluate(() => (window as any).__h.size())).toEqual([225, 150])
})

test('vias draw in one instanced call and respect net state', async ({ page }) => {
  const sc: Scene = { ...SCENE, vias: [{ layer: 'F.Cu', x: 15, y: 10, r: 1, net: 1 }, { layer: 'In1.Cu', x: 15, y: 10, r: 1, net: 1 }] }
  await open(page, sc)
  const p = await pixel(page, 150, 100)
  expect(p[0] + p[1] + p[2]).toBeGreaterThan(300) // light via disc over the board
  const f = await page.evaluate((c) => (window as any).__h.render(c), CAM)
  expect(f.drawCalls).toBe(1 + 4 + 1) // outline + 4 layers + vias, no heatmap
})

test('context loss: render is a no-op, restore re-creates the scene', async ({ page }) => {
  await open(page)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.evaluate(() => (window as any).__h.loseContext())
  const f = await page.evaluate((c) => (window as any).__h.render(c), CAM)
  expect(f.drawCalls).toBe(0)
  await page.evaluate(() => (window as any).__h.restoreContext())
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
  near(await pixel(page, 50, 50), [0xc8, 0x34, 0x34])
  expect(errors).toEqual([])
})

test('dispose frees every GL object', async ({ page }) => {
  await open(page)
  const left = await page.evaluate(() => (window as any).__h.disposeAndCount())
  expect(left).toBe(0)
})

test('per-net colours replace the layer colour (alpha 0 keeps it); null restores layer colours', async ({ page }) => {
  const sc: Scene = { nNets: 2, active: 'F.Cu', layers: [{ name: 'F.Cu', rects: [rect(1, 1, 5, 5, 1), rect(7, 1, 11, 5, 2)] }] }
  await open(page, sc)
  const at = (wx: number) => pixel(page, (wx - 10) * 10 + 100, (3 - 10) * 10 + 100)
  // [none, net1 = green, net2 = alpha 0]
  await page.evaluate((c) => { (window as any).__h.netColors([0, 0, 0, 0, 0, 255, 0, 255, 255, 0, 0, 0]); return (window as any).__h.render(c) }, CAM)
  near(await at(3), [0, 255, 0])
  near(await at(9), [0xc8, 0x34, 0x34])
  // net state still applies on top of the net colour: dimmed net 1 is 25 % of green
  await page.evaluate((c) => { (window as any).__h.netState([0, 2, 0]); return (window as any).__h.render(c) }, CAM)
  near(await at(3), [0, 0.25 * 255, 0], 4)
  await page.evaluate((c) => { (window as any).__h.netState([0, 0, 0]); (window as any).__h.netColors(null); return (window as any).__h.render(c) }, CAM)
  near(await at(3), [0xc8, 0x34, 0x34])
})

test('per-net colours survive a context loss', async ({ page }) => {
  const sc: Scene = { nNets: 1, active: 'F.Cu', layers: [{ name: 'F.Cu', rects: [rect(1, 1, 5, 5, 1)] }] }
  await open(page, sc)
  await page.evaluate(() => (window as any).__h.netColors([0, 0, 0, 0, 0, 0, 255, 255]))
  await page.evaluate(() => (window as any).__h.loseContext())
  await page.evaluate(() => (window as any).__h.restoreContext())
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
  near(await pixel(page, (3 - 10) * 10 + 100, (3 - 10) * 10 + 100), [0, 0, 255])
})

// ---- Task 16b: traces over the heatmap, filtered heat, threshold contour, via class colours ----------------------------

const mix = (top: number[], bottom: number[], a: number) => top.map((v, i) => a * v + (1 - a) * bottom[i])
/** The over-heat body colour: the layer colour lifted 25 % toward white (R38). */
const lift = (c: number[]) => c.map((v) => v + (255 - v) * 0.25)
const FCU = [0xc8, 0x34, 0x34], IN1 = [0x7f, 0xc8, 0x7f], BCU = [0x4d, 0x7f, 0xc4], IN2 = [0xce, 0x7d, 0x2c]
const VIRIDIS0 = [68, 1, 84]
/** In2.Cu is the active (heat) layer; In1.Cu has a pour on the left half and a signal square; one via. */
const HEAT_SCENE: Scene = {
  nNets: 3,
  active: 'In2.Cu',
  layers: [
    { name: 'B.Cu', rects: [rect(12, 2, 18, 8, 1)] },
    { name: 'In2.Cu', rects: [rect(0, 0, 20, 20, 1)] },
    { name: 'In1.Cu', rects: [rect(12, 12, 18, 18, 1)], zones: [rect(0, 10, 10, 20, 3)] },
    { name: 'F.Cu', rects: [rect(2, 2, 8, 8, 2)] },
  ],
  vias: [{ layer: 'F.Cu', x: 15, y: 10, r: 1, net: 1 }, { layer: 'In2.Cu', x: 15, y: 10, r: 1, net: 1 }],
}
/** A uniform t = 0 map over the whole board (viridis[0], opaque), so a blend over it is easy to predict. */
async function flatHeat(page: Page) {
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 2, cells: [0, 0, 0, 0], cmap: 'viridis', opacity: 1 }))
}
const passes = (page: Page, cam = CAM): Promise<string[]> => page.evaluate((c) => (window as any).__h.render(c).passes, cam)

test('draws other visible layers above the heatmap when tracesOverHeat is on', async ({ page }) => {
  await open(page, HEAT_SCENE)
  await flatHeat(page)
  await page.evaluate(() => (window as any).__h.overlay(['B.Cu', 'In1.Cu', 'F.Cu']))
  expect(await passes(page)).toEqual(['outline', 'layer:In2.Cu', 'heat', 'over:B.Cu', 'edge:B.Cu', 'over:In1.Cu', 'edge:In1.Cu', 'over:F.Cu', 'edge:F.Cu', 'vias'])
  near(await pixel(page, 50, 50), mix(lift(FCU), VIRIDIS0, 0.55), 3) // F.Cu square over the map, lifted KiCad colour at 0.55
  near(await pixel(page, 150, 150), mix(lift(IN1), VIRIDIS0, 0.55), 3) // In1.Cu signal copper
  near(await pixel(page, 150, 50), mix(lift(BCU), VIRIDIS0, 0.55), 3) // B.Cu
  near(await pixel(page, 50, 150), VIRIDIS0, 2) // the In1.Cu pour is not drawn over the map
  // a hidden layer stays hidden over the map
  await page.evaluate(() => (window as any).__h.style('F.Cu', { visible: false, color: '#C83434', alpha: 1 }))
  expect(await passes(page)).toEqual(['outline', 'layer:In2.Cu', 'heat', 'over:B.Cu', 'edge:B.Cu', 'over:In1.Cu', 'edge:In1.Cu', 'vias'])
  near(await pixel(page, 50, 50), VIRIDIS0, 2)
})

test('draws nothing above the heatmap but vias when tracesOverHeat is off', async ({ page }) => {
  await open(page, HEAT_SCENE)
  await flatHeat(page)
  await page.evaluate(() => (window as any).__h.overlay([]))
  expect(await passes(page)).toEqual(['outline', 'layer:B.Cu', 'layer:In1.Cu', 'layer:F.Cu', 'layer:In2.Cu', 'heat', 'vias'])
  near(await pixel(page, 50, 50), VIRIDIS0, 2) // pure heat over the F.Cu square
  const via = await pixel(page, 150, 100)
  expect(via[0] + via[1] + via[2]).toBeGreaterThan(450) // the via is drawn above the map
  // no map: the layout order is unchanged (inactive layers, then the active one, then vias)
  await page.evaluate(() => (window as any).__h.clearHeatmap())
  expect(await passes(page)).toEqual(['outline', 'layer:B.Cu', 'layer:In1.Cu', 'layer:F.Cu', 'layer:In2.Cu', 'vias'])
})

test('over the heatmap the net state still applies: isolating a net hides the others, dim darkens them', async ({ page }) => {
  await open(page, HEAT_SCENE)
  await flatHeat(page)
  await page.evaluate(() => (window as any).__h.overlay(['B.Cu', 'In1.Cu', 'F.Cu']))
  await page.evaluate((c) => { (window as any).__h.netState([0, 1, 3, 0]); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 50, 50), VIRIDIS0, 2) // net 2 (F.Cu square) hidden
  near(await pixel(page, 150, 150), mix(lift(IN1).map((v) => v + (255 - v) * 0.45), VIRIDIS0, 0.55), 4) // net 1 highlighted
  await page.evaluate((c) => { (window as any).__h.netState([0, 0, 2, 0]); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 50, 50), mix(lift(FCU).map((v) => v * 0.25), VIRIDIS0, 0.55), 4) // dimmed
})

test('heat is filtered bilinearly: smooth between valid cells, no bleed into or out of NaN cells', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  const lut: number[] = await page.evaluate(() => (window as any).__h.lut('viridis'))
  const at = (k: number) => lut.slice(k * 4, k * 4 + 3)
  // 2 x 1 cells of 10 mm over world x 0..20, y 0..10
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 1, cells: [0, 1], cmap: 'viridis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM_C)
  near(await pixel(page, 50, 50), at(0), 1) // texel centres keep their own value
  near(await pixel(page, 150, 50), at(255), 1)
  near(await pixel(page, 75, 50), at(64), 2) // a quarter of the way: t = 0.25 (63.75 of 255)
  near(await pixel(page, 100, 50), at(128), 2) // the shared edge: halfway
  // a valid cell next to a NaN one keeps its own value right up to the edge; the NaN cell shows the copper beneath
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 1, cells: [0.25, null], cmap: 'viridis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM_C)
  const own = await pixel(page, 50, 50)
  near(own, at(64), 1)
  near(await pixel(page, 99, 50), own, 1)
  near(await pixel(page, 101, 50), IN2, 1)
})

test('the threshold contour is a light line where the map crosses the level, about 1.5 CSS px wide at any zoom and dpr', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  // a ramp of 10 cells over x 0..20 mm: t = i / 9; t = 0.5 lies at x = 10 mm
  const cells = Array.from({ length: 10 }, (_, i) => i / 9)
  const width = async (cam: typeof CAM, cx: number) => {
    await page.evaluate(([c, cl]) => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 2, nx: 10, ny: 1, cells: cl, cmap: 'viridis', opacity: 1, contour: 0.5 }), [cam, cells] as const)
    await page.evaluate((c) => (window as any).__h.render(c), cam)
    const y = Math.round(cam.h * cam.dpr * 0.5) // world y = 1 mm: inside the 2 mm tall grid
    const row: number[][] = await page.evaluate(([w, yy]) => Array.from({ length: w }, (_, x) => (window as any).__h.pixel(x, yy)), [cam.w * cam.dpr, y] as const)
    // near-white: every channel high (viridis itself never has all three above 170)
    const bright = row.map((p, x) => [Math.min(p[0], p[1], p[2]), x]).filter(([m]) => m > 170).map(([, x]) => x)
    expect(bright.length).toBeGreaterThan(0)
    expect(Math.max(...bright) - Math.min(...bright)).toBeLessThan(4 * cam.dpr) // one line, not a band
    const mid = (Math.min(...bright) + Math.max(...bright) + 1) / 2
    expect(Math.abs(mid - cx * cam.dpr)).toBeLessThan(1.5 * cam.dpr)
    return bright.length / cam.dpr
  }
  const w1 = await width({ ...CAM, cy: 1 }, 100)
  const w4 = await width({ cx: 10, cy: 1, zoom: 40, w: 200, h: 200, dpr: 1 }, 100)
  const w2 = await width({ ...CAM, cy: 1, dpr: 2 }, 100)
  for (const w of [w1, w4, w2]) { expect(w).toBeGreaterThanOrEqual(1); expect(w).toBeLessThanOrEqual(3) }
  // no contour: nothing bright
  await page.evaluate((cl) => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 2, nx: 10, ny: 1, cells: cl, cmap: 'viridis', opacity: 1, contour: null }), cells)
  await page.evaluate((c) => (window as any).__h.render(c), { ...CAM, cy: 1 })
  expect(Math.min(...(await pixel(page, 100, 100)).slice(0, 3))).toBeLessThan(170)
})

// ---- fix round 1: legible copper over the heatmap (R38), context loss with a heatmap (R40) ------------------------------

test('copper over the heatmap is lifted toward white and cased by a dark edge 1 CSS px wide, at any zoom and dpr', async ({ page }) => {
  await open(page, HEAT_SCENE)
  const lut: number[] = await page.evaluate(() => (window as any).__h.lut('turbo'))
  const hot = lut.slice(255 * 4, 255 * 4 + 3) // the red end of Turbo under the whole board
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 2, cells: [1, 1, 1, 1], cmap: 'turbo', opacity: 1 }))
  await page.evaluate(() => (window as any).__h.overlay(['B.Cu', 'In1.Cu', 'F.Cu']))
  // a row of device pixels across the left edge of the F.Cu square (world x = 2 mm, y = 5 mm)
  const across = async (cam: typeof CAM) => {
    await page.evaluate((c) => (window as any).__h.render(c), cam)
    const ex = ((2 - cam.cx) * cam.zoom + cam.w / 2) * cam.dpr
    const y = Math.floor(((5 - cam.cy) * cam.zoom + cam.h / 2) * cam.dpr)
    const xs = Array.from({ length: Math.round(8 * cam.dpr) }, (_, i) => Math.round(ex - 4 * cam.dpr) + i)
    const row: number[][] = await page.evaluate(([xx, yy]) => xx.map((x) => (window as any).__h.pixel(x, yy)), [xs, y] as const)
    return { row, xs, ex }
  }
  for (const cam of [CAM, { cx: 3, cy: 5, zoom: 40, w: 200, h: 200, dpr: 1 }, { ...CAM, dpr: 2 }]) {
    const { row, xs, ex } = await across(cam)
    near(row[row.length - 1], mix(lift(FCU), hot, 0.55), 3) // inside: the lifted F.Cu colour at 0.55 over the heat
    near(row[0], hot, 2) // 4 CSS px outside: the heat alone
    const dark = xs.filter((_, i) => lum(row[i]) < 0.5 * lum(hot))
    expect(dark.length / cam.dpr, `dark edge at zoom ${cam.zoom}, dpr ${cam.dpr}`).toBeGreaterThanOrEqual(0.5)
    expect(dark.length / cam.dpr).toBeLessThanOrEqual(1.5)
    for (const x of dark) expect(x).toBeLessThan(ex) // outside the copper, right against it
    expect(Math.max(...dark)).toBeGreaterThanOrEqual(Math.floor(ex) - 1)
  }
  // the edge follows the net state: an isolated-away (hidden) net has neither body nor edge
  await page.evaluate((c) => { (window as any).__h.netState([0, 0, 3, 0]); return (window as any).__h.render(c) }, CAM)
  const { row } = await across(CAM)
  for (const p of row) near(p, hot, 2)
})

test('context loss with a heatmap, overlay layers and a contour: restore brings all three back', async ({ page }) => {
  await open(page, HEAT_SCENE)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  const lut: number[] = await page.evaluate(() => (window as any).__h.lut('viridis'))
  // 2 x 2 cells of 10 mm: row 0 (y 0..10) t 0, 0; row 1 (y 10..20) t 0.25, 1. The 0.5 level crosses row 1 a third of the
  // way from the centre of cell (0, 1) (x 5) to that of cell (1, 1) (x 15): x 8.33 mm.
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 2, cells: [0, 0, 0.25, 1], cmap: 'viridis', opacity: 1, contour: 0.5 }))
  await page.evaluate(() => (window as any).__h.overlay(['B.Cu', 'In1.Cu', 'F.Cu']))
  const check = async () => {
    expect(await passes(page, CAM_C)).toEqual(['outline', 'layer:In2.Cu', 'heat', 'over:B.Cu', 'edge:B.Cu', 'over:In1.Cu', 'edge:In1.Cu', 'over:F.Cu', 'edge:F.Cu', 'vias'])
    near(await pixel(page, 50, 150), lut.slice(64 * 4, 64 * 4 + 3), 1) // the texel centre of cell (0, 1): t 0.25
    near(await pixel(page, 50, 50), mix(lift(FCU), VIRIDIS0, 0.55), 3) // the F.Cu square over the map
    const row: number[][] = await page.evaluate(() => Array.from({ length: 60 }, (_, i) => (window as any).__h.pixel(60 + i, 150)))
    const bright = row.map((p, i) => [Math.min(p[0], p[1], p[2]), 60 + i]).filter(([m]) => m > 170).map(([, x]) => x)
    expect(bright.length).toBeGreaterThan(0) // the contour
    expect(Math.abs((Math.min(...bright) + Math.max(...bright) + 1) / 2 - 83.3)).toBeLessThan(1.5)
  }
  await check()
  await page.evaluate(() => (window as any).__h.loseContext())
  expect(await passes(page, CAM_C)).toEqual([]) // lost: nothing drawn
  await page.evaluate(() => (window as any).__h.restoreContext())
  await check()
  expect(errors).toEqual([])
})

test('the contour is drawn where the interpolated value crosses the level, as the cursor readout reads it, on any colour scale', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  // 2 cells of 10 mm over x 0..20 (centres x 5 and 15): 20 and 30 mV, coloured t 0 and 1, then t 0 and 0.2 (a strongly
  // non-linear scale). The 25.5 mV level is crossed 55 % of the way between the centres: x 10.5 mm, device px 105.
  for (const cells of [[0, 1], [0, 0.2]]) {
    await page.evaluate((cl) => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 2, ny: 1, cells: cl, cmap: 'viridis', opacity: 1, contour: 25.5, values: [20, 30] }), cells)
    await page.evaluate((c) => (window as any).__h.render(c), CAM)
    const row: number[][] = await page.evaluate(() => Array.from({ length: 200 }, (_, x) => (window as any).__h.pixel(x, 50)))
    const bright = row.map((p, x) => [Math.min(p[0], p[1], p[2]), x]).filter(([m]) => m > 170).map(([, x]) => x)
    expect(bright.length, `t ${cells}`).toBeGreaterThan(0)
    expect(Math.abs((Math.min(...bright) + Math.max(...bright) + 1) / 2 - 105), `t ${cells}: line at ${bright}`).toBeLessThan(1.5)
  }
})

test('vias take their net class colour; dim still applies', async ({ page }) => {
  await open(page, { ...SCENE, vias: [{ layer: 'F.Cu', x: 15, y: 10, r: 1, net: 1 }] })
  // [none, net1 = green]
  await page.evaluate((c) => { (window as any).__h.netColors([0, 0, 0, 0, 0, 255, 0, 255, 0, 0, 0, 0, 0, 0, 0, 0]); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 156, 100), [0, 255, 0], 3) // the via annulus, 0.65 r from its centre
  await page.evaluate((c) => { (window as any).__h.netState([0, 2, 0, 0]); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 156, 100), [0, 0.25 * 255, 0], 4)
  await page.evaluate((c) => { (window as any).__h.netState([0, 0, 0, 0]); (window as any).__h.netColors(null); return (window as any).__h.render(c) }, CAM)
  near(await pixel(page, 156, 100), [0xd2, 0xd2, 0xd2], 3)
})

// ---- Final review fix wave, I10: the over-heat edge pass costs nothing where it cannot be seen --------------------------

test('over the heatmap, copper under 1.5 px gets no edge and is drawn at least 1 px wide; the triangle count stays bounded (I10)', async ({ page }) => {
  // F.Cu over the In2.Cu map: a 6 mm square (an edge at any zoom here) and a 0.05 mm trace (0.5 px at zoom 10)
  const scene: Scene = {
    nNets: 3, active: 'In2.Cu',
    layers: [{ name: 'In2.Cu', rects: [rect(0, 0, 20, 20, 1)] }, { name: 'F.Cu', rects: [rect(2, 2, 8, 8, 2), rect(2, 12, 18, 12.05, 2)] }],
  }
  await open(page, scene, CAM_C)
  await flatHeat(page)
  await page.evaluate(() => (window as any).__h.overlay(['F.Cu']))
  const s = await page.evaluate((c) => (window as any).__h.render(c), CAM_C)
  expect(s.passes).toEqual(['outline', 'layer:In2.Cu', 'heat', 'over:F.Cu', 'thin:F.Cu', 'edge:F.Cu'])
  expect(s.passTriangles['edge:F.Cu']).toBe(2 * 8) // the square's edge only, not the trace's
  // the trace shows as a 1 px line of its body colour, never as a dark casing alone
  const row = Math.floor(((12.025 - CAM_C.cy) * CAM_C.zoom) + CAM_C.h / 2)
  const onTrace: number[][] = await page.evaluate(([y]) => [80, 100, 120].map((x) => (window as any).__h.pixel(x, y)), [row] as const)
  for (const p of onTrace) near(p, mix(lift(FCU), VIRIDIS0, 0.55), 4)
  for (const dy of [-2, 2]) near(await pixel(page, 100, row + dy), VIRIDIS0, 2) // no casing around it

  // a dense layer: 400 squares of 0.6 mm (0.3 mm thick). Zoomed in, each gets its edge (9x the body); at a zoom where
  // they are under 1.5 px the edge pass is skipped and the frame costs about what it costs without the overlay
  const dense: Scene = {
    nNets: 3, active: 'In2.Cu',
    layers: [{ name: 'In2.Cu', rects: [rect(0, 0, 20, 20, 1)] }, { name: 'F.Cu', fill: { n: 400, net: 2 } }],
  }
  await open(page, dense, CAM)
  await flatHeat(page)
  const tris = async (zoom: number, over: string[]) => {
    await page.evaluate((o) => (window as any).__h.overlay(o), over)
    return page.evaluate((c) => (window as any).__h.render(c), { ...CAM, zoom })
  }
  const near10 = await tris(10, ['F.Cu'])
  expect(near10.passTriangles['edge:F.Cu']).toBe(8 * near10.passTriangles['over:F.Cu'])
  const far = await tris(4, ['F.Cu']), plain = await tris(4, [])
  expect(far.passes).not.toContain('edge:F.Cu')
  expect(far.triangles).toBeLessThanOrEqual(plain.triangles)
})

// ---- I13: a heat map longer than MAX_TEXTURE_SIZE is drawn downsampled, never silently missing --------------------------

test('a heat map wider than the GPU texture limit is downsampled to fit and drawn; the renderer says by how much (I13)', async ({ page }) => {
  await open(page, HEAT_SCENE)
  const max: number = await page.evaluate(() => (document.createElement('canvas').getContext('webgl2') as WebGL2RenderingContext).getParameter(0x0D33))
  const nx = max + 10 // one row of cells across the board, every one at t = 1 (the red end of Turbo)
  const lut: number[] = await page.evaluate(() => (window as any).__h.lut('turbo'))
  const hot = lut.slice(255 * 4, 255 * 4 + 3)
  // 1 mm cells from x = 0 far past the board; the camera looks at the row's start (y 0..1 mm is screen rows 95..105)
  await page.evaluate(([n]) => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 1, nx: n, ny: 1, cells: new Array(n).fill(1), cmap: 'turbo', opacity: 1 }), [nx] as const)
  const s = await page.evaluate((c) => (window as any).__h.render(c), { ...CAM, cy: 0.5 })
  expect(s.passes).toContain('heat')
  expect(await page.evaluate(() => (window as any).__h.heatDownsample())).toBe(2)
  near(await pixel(page, 100, 100), hot, 3) // the map is drawn, not silently missing
})
