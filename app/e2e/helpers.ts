import { expect, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'

/** The demo project (read only: tests that write work on a copy). */
export const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))

/** Open the real app on the demo project and wait until the engine, the project and the geometry are in. */
export async function openDemo(page: Page, path = DEMO) {
  await page.goto(`/?project=${encodeURIComponent(path)}`)
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver?.store?.getState()
    return !!s && s.engine.status === 'ready' && !!s.project && Object.keys(s.geometry).length > 0 && !!s.camera
  }, null, { timeout: 60_000 })
  await page.evaluate(() => document.fonts.ready)
  await page.waitForTimeout(250)
}

export const frames = (page: Page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))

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
export async function pixelAt(page: Page, x: number, y: number, zoom = 80) {
  await page.evaluate(() => (window as any).__emsolver.store.getState().setView({ activeLayer: 'F.Cu' }))
  await page.evaluate(([cx, cy, z]) => (window as any).__emsolver.store.getState().setCamera({ cx, cy, zoom: z }), [x, y, zoom])
  await frames(page)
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
