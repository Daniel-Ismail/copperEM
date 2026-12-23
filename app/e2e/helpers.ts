import { expect, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'

/** The demo project (read only: tests that write work on a copy). */
export const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))

/**
 * Open the real app on the demo project and wait until the engine, the project and the geometry are in. `query` adds
 * to the URL (`&bridge=8766`: another dev bridge's engine).
 */
export async function openDemo(page: Page, path = DEMO, query = '') {
  await page.goto(`/?project=${encodeURIComponent(path)}${query}`)
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver?.store?.getState()
    return !!s && s.engine.status === 'ready' && !!s.project && Object.keys(s.geometry).length > 0 && !!s.camera
  }, null, { timeout: 60_000 })
  await page.evaluate(() => document.fonts.ready)
  await settle(page)
}

export const frames = (page: Page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))

/**
 * Wait until the board has drawn what the store currently says: at least one frame has been rendered, and (after two
 * animation frames, so React has committed and queued its invalidate) no frame is pending. State based, no sleeping.
 * Needs the DEV-only `window.__emsolverBoard` (frame counter and idle check).
 */
export async function settle(page: Page) {
  await frames(page)
  await page.waitForFunction(() => {
    const b = (window as any).__emsolverBoard
    return !!b && b.frames > 0 && b.idle()
  }, null, { timeout: 30_000 })
}

/** Click a tab and wait until it is the selected one and the board (if any) is drawn. */
export async function openTab(page: Page, name: string | RegExp) {
  const tab = page.getByRole('tab', { name }).first()
  await tab.click()
  await expect(tab).toHaveAttribute('aria-selected', 'true')
  await settle(page)
}

export async function runAll(page: Page) {
  await page.getByRole('toolbar', { name: 'Main toolbar' }).getByRole('button', { name: /Run all/ }).click()
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    return s.running === null && !!s.dc.result && !!s.pdn.result
  }, null, { timeout: 120_000 })
}

/** Page coordinates of board point (x, y) mm under the current camera. */
export function pagePoint(page: Page, x: number, y: number) {
  return page.evaluate(([wx, wy]) => {
    const c = (window as any).__emsolver.store.getState().camera
    const r = (document.querySelector('[aria-label="Board view"]') as HTMLElement).getBoundingClientRect()
    return [r.left + (wx - c.cx) * c.zoom + r.width / 2, r.top + (wy - c.cy) * c.zoom + r.height / 2] as [number, number]
  }, [x, y])
}

/** RGBA of the copper canvas at the centre of the board view. */
export function centrePixel(page: Page) {
  return page.evaluate(() => {
    const c = document.querySelector('canvas[data-layer="copper"]') as HTMLCanvasElement
    const gl = c.getContext('webgl2') as WebGL2RenderingContext
    const out = new Uint8Array(4)
    gl.readPixels(Math.floor(c.width / 2), Math.floor(c.height / 2), 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, out)
    return [...out]
  })
}

/** Centre the camera on board point (x, y) at `zoom` px/mm, then read the copper pixel under the view centre. */
export async function pixelAt(page: Page, x: number, y: number, zoom = 80, layer = 'F.Cu') {
  await page.evaluate((l) => (window as any).__emsolver.store.getState().setView({ activeLayer: l }), layer)
  await page.evaluate(([cx, cy, z]) => (window as any).__emsolver.store.getState().setCamera({ cx, cy, zoom: z }), [x, y, zoom])
  await settle(page)
  return centrePixel(page)
}

export const hex = (c: number[]) => '#' + c.slice(0, 3).map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase()

export async function noPageScroll(page: Page) {
  const s = await page.evaluate(() => ({
    h: document.scrollingElement!.scrollHeight, ch: innerHeight, w: document.scrollingElement!.scrollWidth, cw: innerWidth,
  }))
  expect(s.h).toBe(s.ch)
  expect(s.w).toBe(s.cw)
}

/** Every [data-nowrap] element whose content does not fit on one line. */
export function wrapped(page: Page) {
  return page.evaluate(() => [...document.querySelectorAll('[data-nowrap]')]
    .filter((e) => e.scrollHeight > e.clientHeight + 1)
    .map((e) => e.getAttribute('aria-label') ?? e.getAttribute('role') ?? e.tagName))
}

export function areas(page: Page) {
  return page.evaluate(() => {
    const a = (sel: string) => { const r = document.querySelector(sel)!.getBoundingClientRect(); return r.width * r.height }
    return {
      board: a('[aria-label="Board view"]'),
      others: { left: a('[data-region="left"]'), right: a('[data-region="right"]'), dock: a('[data-region="dock"]') },
    }
  })
}

/** Show only `layers` (every other copper layer hidden). */
export function showOnly(page: Page, layers: string[]) {
  return page.evaluate((keep) => {
    const st = (window as any).__emsolver.store.getState()
    st.setView({ visible: Object.fromEntries((st.project.board.layers as string[]).map((l) => [l, keep.includes(l)])) })
  }, layers)
}

/**
 * A board point where `layer` has copper and nothing else of the board is near (no via within 0.5 mm (vias are drawn in their own colour)), found in the
 * geometry: the middle of the layer's longest track, else a grid point inside a zone (even-odd over its rings).
 */
export function copperPoint(page: Page, layer: string) {
  return page.evaluate((l) => {
    const g = (window as any).__emsolver.store.getState().geometry[l]
    const clear = (x: number, y: number, d = 1.5) => !g.vias.map((v: any) => v.at).some((q: number[]) => Math.hypot(q[0] - x, q[1] - y) < d)
    const tr = [...g.tracks].sort((a: any, b: any) => Math.hypot(b.end[0] - b.start[0], b.end[1] - b.start[1]) - Math.hypot(a.end[0] - a.start[0], a.end[1] - a.start[1]))
    for (const t of tr) {
      const x = (t.start[0] + t.end[0]) / 2, y = (t.start[1] + t.end[1]) / 2
      if (clear(x, y, 0.5)) return [x, y] as [number, number]
    }
    const inside = (rings: number[][][], x: number, y: number) => {
      let c = false
      for (const r of rings) for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
        if ((r[i][1] > y) !== (r[j][1] > y) && x < ((r[j][0] - r[i][0]) * (y - r[i][1])) / (r[j][1] - r[i][1]) + r[i][0]) c = !c
      }
      return c
    }
    for (const z of g.zones) for (let y = 2; y < 38; y += 0.5) for (let x = 2; x < 98; x += 0.5) {
      if (inside(z.rings, x, y) && inside(z.rings, x + 0.6, y) && inside(z.rings, x - 0.6, y) && inside(z.rings, x, y + 0.6) && inside(z.rings, x, y - 0.6) && clear(x, y)) return [x, y] as [number, number]
    }
    throw new Error(`no copper point found on ${l}`)
  }, layer)
}
