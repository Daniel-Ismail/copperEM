import { test, expect, type Page } from '@playwright/test'

// The harness (src/test-pages/renderer.ts) exposes window.__h.
type Rect = { x0: number; y0: number; x1: number; y1: number; net: number }
type Scene = {
  layers: { name: string; rects?: Rect[]; fill?: { n: number; net: number } }[]
  nNets: number
  active?: string | null
  vias?: { layer: string; x: number; y: number; r: number; net: number }[]
}
const CAM = { cx: 10, cy: 10, zoom: 10, w: 200, h: 200, dpr: 1 }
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
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
  near(await pixel(page, 50, 50), [0xce, 0x7d, 0x2c]) // left cell NaN (grid covers world 0..20 x 0..10): copper beneath
  near(await pixel(page, 150, 50), [253, 231, 37], 1) // right cell: viridis[255]
})

test('heatmap rows run in +y (row j at y0 + (j + 0.5) h) with no flip', async ({ page }) => {
  await open(page, { ...SCENE, active: 'In2.Cu' })
  // 1 column x 2 rows: row 0 (y 0..10, top of screen) t=0, row 1 (y 10..20) t=1
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 1, ny: 2, cells: [0, 1], cmap: 'viridis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
  near(await pixel(page, 50, 50), [68, 1, 84], 1)
  near(await pixel(page, 50, 150), [253, 231, 37], 1)
  // swap the colormap: LUT-only change
  await page.evaluate(() => (window as any).__h.heatmap({ layer: 'In2.Cu', x0: 0, y0: 0, h: 10, nx: 1, ny: 2, cells: [0, 1], cmap: 'cividis', opacity: 1 }))
  await page.evaluate((c) => (window as any).__h.render(c), CAM)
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
