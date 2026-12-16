import { test, expect, type Page } from '@playwright/test'
import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { noPageScroll, openDemo, openTab, pagePoint, runAll, wrapped } from './helpers'
import { shot } from './shots'
import { orbit3d, timings3d } from '../e2e-desktop/perf3d.mjs'

// The 3D view tab (Task 11) in the real app on the real engine: the scene of the demo rail after Run all, the docked
// shell rules (no page scroll, no wrapping or cut text, the canvas the largest element) and a screenshot named
// `view3d-<what>` (in the SDD workspace only when E2E_SHOTS names it).

/** Shows the 3D view tab and waits until its scene is loaded and drawn. */
async function open3d(page: Page) {
  const tab = page.getByRole('tab', { name: /3D view/ })
  await tab.click()
  await expect(tab).toHaveAttribute('aria-selected', 'true')
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver.store.getState()
    const d = (window as any).__emsolver3d
    return s.view3d.status === 'ready' && !!d && d.builds > 0 && d.frames > 0
  }, null, { timeout: 60_000 })
  // one more frame after the last build (labels placed)
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
}

/** Text leaves of [data-nowrap] rows cut by their box or outside the row (as acceptance.spec.ts). */
function cutText(page: Page) {
  return page.evaluate(() => {
    const out: string[] = []
    for (const row of document.querySelectorAll('[data-nowrap]')) {
      const r = row.getBoundingClientRect()
      for (const el of row.querySelectorAll('*')) {
        if (el.children.length || !(el.textContent ?? '').trim()) continue
        const cs = getComputedStyle(el)
        if (cs.visibility === 'hidden' || cs.display === 'none') continue
        const b = el.getBoundingClientRect()
        const clippedByBox = el.scrollWidth > el.clientWidth + 1 && cs.display !== 'inline' && !(cs.textOverflow === 'ellipsis' && el.clientWidth >= 80)
        const outsideRow = b.width > 0 && (b.right > r.right + 1 || b.left < r.left - 1)
        if (clippedByBox || outsideRow) out.push(`${row.getAttribute('aria-label') ?? row.getAttribute('role') ?? row.tagName}: ${(el.textContent ?? '').trim().slice(0, 40)}`)
      }
    }
    return out
  })
}

for (const vp of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
  test(`3D view after Run all: coloured scene, docked shell, canvas largest (${vp.width}x${vp.height})`, async ({ page }) => {
    await page.setViewportSize(vp)
    await openDemo(page)
    await runAll(page)
    await open3d(page)
    const st = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState()
      const d = (window as any).__emsolver3d
      return { forJob: s.view3d.forJob as string | undefined, stats: d.stats, empty: s.view3d.scene.empty_reason }
    })
    expect(st.empty).toBeNull()
    expect(st.forJob).toBeTruthy() // coloured by the run's DC job
    expect(st.stats.sheets.length).toBeGreaterThan(0)
    expect(st.stats.triangles).toBeLessThan(300_000) // spec §5.2 budget for a typical focused scene
    await expect(page.getByTestId('legend')).toBeVisible()
    await expect(page.getByRole('region', { name: 'Layers', exact: true })).toBeVisible()
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    expect(await cutText(page)).toEqual([])
    const a = await page.evaluate(() => {
      const r = (sel: string) => { const b = document.querySelector(sel)!.getBoundingClientRect(); return b.width * b.height }
      return { view: r('[aria-label="3D view"][role="application"]'), left: r('[data-region="left"]'), right: r('[data-region="right"]'), dock: r('[data-region="dock"]') }
    })
    for (const k of ['left', 'right', 'dock'] as const) expect(a.view, `3D view vs ${k}`).toBeGreaterThan(a[k])
    // the canvas really drew something other than the background
    const lit = await page.evaluate(() => {
      const c = document.querySelector('canvas[data-layer="view3d"]') as HTMLCanvasElement
      const o = document.createElement('canvas'); o.width = c.width; o.height = c.height
      const g = o.getContext('2d')!
      g.drawImage(c, 0, 0)
      const px = g.getImageData(0, 0, o.width, o.height).data
      let n = 0
      for (let i = 0; i < px.length; i += 4 * 97) if (Math.abs(px[i] - 0x00) + Math.abs(px[i + 1] - 0x10) + Math.abs(px[i + 2] - 0x23) > 30) n++
      return n
    })
    expect(lit).toBeGreaterThan(0)
    if (vp.width === 1920) await shot(page, 'view3d-task11')
  })
}

test('3D picking: hover shows the value, a double-clicked via becomes the Board tab selection (Task 12)', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await runAll(page)
  await open3d(page)
  await page.getByRole('toolbar', { name: '3D camera' }).getByRole('button', { name: 'Top' }).click()
  // the via drawn first (top-down: its barrel end-on), and where it is on the page
  const target = await page.evaluate(() => {
    const s = (window as any).__emsolver.store.getState()
    const d = (window as any).__emsolver3d
    const rail = s.view3d.forRail.net
    const v = s.view3d.scene.vias.find((x: any) => x.net === rail && x.segments.some((g: any) => g.current_a !== null))
    const seg = v.segments[0]
    const [sx, sy] = d.screenOf(v.at_mm[0], v.at_mm[1], Math.min(seg.z0_mm, seg.z1_mm))
    const r = document.querySelector('[aria-label="3D view"][role="application"]')!.getBoundingClientRect()
    return { name: v.name as string, net: v.net as string, x: r.left + sx, y: r.top + sy }
  })
  await page.mouse.move(target.x, target.y)
  await expect(page.getByRole('tooltip')).toContainText(target.name)
  await expect(page.getByRole('tooltip')).toContainText(/limit|not connected/)
  await page.mouse.dblclick(target.x, target.y)
  const sel = await page.evaluate(() => (window as any).__emsolver.store.getState().selection)
  expect(sel.pick3d).toMatchObject({ kind: 'via', name: target.name })
  expect(sel.vias).toHaveLength(1) // the board via at the same place (R29)
  expect(sel.nets).toEqual([]) // a via pick selects the via only, as in 2D
  await expect(page.getByRole('group', { name: `3D ${target.name}` })).toBeVisible()
  // the Board tab shows the same selection
  await page.getByRole('tab', { name: /Board/ }).click()
  const after = await page.evaluate(() => (window as any).__emsolver.store.getState().selection)
  expect(after.vias).toEqual(sel.vias)
  await expect(page.getByRole('region', { name: 'Selection' })).toContainText(target.name)
})

// ---- Task 15: the whole tab end to end on the real engine, at 1920x1080 and device scale 2 (the screenshots Daniel sees) ----
const RECORD = fileURLToPath(new URL('../test-results/', import.meta.url))
const WS = /:8765/

/** The scene's state the tests read: builds, the built sheets (`<layer>/<net>`), triangles, the store's view3d. */
function sceneState(page: Page) {
  return page.evaluate(() => {
    const s = (window as any).__emsolver.store.getState()
    const d = (window as any).__emsolver3d
    return {
      builds: d.builds as number, sheets: d.stats.sheets as string[], triangles: d.stats.triangles as number, arrows: d.stats.arrows as number,
      show: s.view3d.show, peeled: s.view3d.peeled as string[], stale: s.view3d.stale as boolean, ref: s.view3d.forRail?.ref_net as string,
      layers: (s.view3d.scene?.layers ?? []).map((l: any) => l.name) as string[],
    }
  })
}
/** Waits until the scene was built again after `builds` and drawn. */
async function rebuilt(page: Page, builds: number) {
  await page.waitForFunction((b) => (window as any).__emsolver3d.builds > b, builds, { timeout: 30_000 })
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
}
const status3d = (page: Page) => page.getByRole('status', { name: '3D view status' })

test.describe('Task 15: 3D view end to end (1920x1080 at device scale 2)', () => {
  test.use({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 2 })
  test.setTimeout(240_000)

  test('the Show toggles and peeling rebuild the scene; the stale banner after a board change; Run DC clears it', async ({ page }) => {
    await openDemo(page)
    await runAll(page)
    await open3d(page)
    await shot(page, 'view3d-overview')
    const a = await sceneState(page)
    expect(a.show).toMatchObject({ current: true, return: true })
    const show = page.getByRole('group', { name: 'Show' })
    // Return off: no reference-net sheet is drawn and the return selector is disabled
    await expect(page.getByRole('combobox', { name: 'Return shown' })).toBeEnabled()
    expect(a.sheets.some((n) => n.endsWith(`/${a.ref}`))).toBe(true)
    await show.getByRole('button', { name: 'Return' }).click()
    await rebuilt(page, a.builds)
    const b = await sceneState(page)
    expect(b.show.return).toBe(false)
    expect(b.sheets.filter((n) => n.endsWith(`/${a.ref}`))).toEqual([])
    await expect(page.getByRole('combobox', { name: 'Return shown' })).toBeDisabled()
    await expect(show.getByRole('button', { name: 'Return' })).toHaveAttribute('aria-pressed', 'false')
    // Current off: the legend goes (no colouring); on again: it comes back
    await show.getByRole('button', { name: 'Current' }).click()
    await rebuilt(page, b.builds)
    await expect(page.getByTestId('legend')).toHaveCount(0)
    const c = await sceneState(page)
    await show.getByRole('button', { name: 'Current' }).click()
    await rebuilt(page, c.builds)
    await expect(page.getByTestId('legend')).toBeVisible()
    const c2 = await sceneState(page)
    await show.getByRole('button', { name: 'Return' }).click()
    await rebuilt(page, c2.builds)
    // peel from the top: the top drawn layer's sheets go, its checkbox clears; Show all brings them back
    const layers = page.getByRole('region', { name: 'Layers', exact: true })
    const d0 = await sceneState(page)
    const top = d0.sheets[0].split('/')[0]
    await layers.getByRole('button', { name: 'Peel from top' }).click()
    await rebuilt(page, d0.builds)
    const d1 = await sceneState(page)
    expect(d1.peeled).toEqual([top])
    expect(d1.sheets.some((n) => n.startsWith(`${top}/`))).toBe(false)
    expect(d1.sheets.length).toBeGreaterThan(0)
    await expect(layers.getByRole('checkbox', { name: top, exact: true })).not.toBeChecked()
    await layers.getByRole('button', { name: 'Peel from top' }).click()
    await rebuilt(page, d1.builds)
    expect((await sceneState(page)).peeled).toHaveLength(2)
    await shot(page, 'view3d-peeled')
    const d2 = await sceneState(page)
    await layers.getByRole('button', { name: 'Show all' }).click()
    await rebuilt(page, d2.builds)
    expect((await sceneState(page)).sheets).toEqual(d0.sheets)
    // the board file changed on disk (what the file watcher calls): currents greyed, the stale banner up, Run DC offered
    await page.evaluate(() => (window as any).__emsolver.store.getState().markBoardChanged('disk'))
    await expect(page.getByRole('alert', { name: 'Stale results' })).toBeVisible()
    await expect(status3d(page)).toContainText('Currents greyed: the DC result is stale · re-run to update')
    expect((await sceneState(page)).stale).toBe(true)
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    await shot(page, 'view3d-stale')
    await status3d(page).getByRole('button', { name: 'Run DC' }).click()
    await page.waitForFunction(() => {
      const s = (window as any).__emsolver.store.getState()
      return s.running === null && !s.view3d.stale && s.view3d.status === 'ready'
    }, null, { timeout: 120_000 })
    await expect(status3d(page)).toHaveCount(0)
    expect(await page.evaluate(() => (window as any).__emsolver.store.getState().log.some((l: any) => l.text === 'Board file changed on disk: re-opening it'))).toBe(true)
  })

  test('a scene over 25 MB (1006) points to the Region tool; a Board-tab region round trip opens the smaller area', async ({ page }) => {
    // The demo's whole-rail scene is well under the cap, so the engine's answer to a whole-rail view3d.scene is replaced by
    // its own 1006 error text (docs/rpc.md); every other call, the region's included, goes to the real engine unchanged.
    const whole = new Set<number>()
    let rail: number[] | null = null
    await page.routeWebSocket(WS, (ws) => {
      const server = ws.connectToServer()
      ws.onMessage((m) => {
        const q = JSON.parse(String(m))
        if (q.method === 'view3d.scene' && !q.params.region_mm) whole.add(q.id)
        server.send(m)
      })
      server.onMessage((m) => {
        const r = JSON.parse(String(m))
        if (!whole.has(r.id)) { ws.send(m); return }
        rail = r.result?.region_mm ?? rail
        ws.send(JSON.stringify({ jsonrpc: '2.0', id: r.id, error: { code: 1006, message: 'scene is 31.20 MB, over the 25 MB limit: pick a smaller region' } }))
      })
    })
    await openDemo(page)
    await runAll(page)
    const tab = page.getByRole('tab', { name: /3D view/ })
    await tab.click()
    await expect(status3d(page)).toContainText('scene is 31.20 MB, over the 25 MB limit: pick a smaller region · Use the Region tool on the Board tab (R) to view a smaller area')
    expect(await page.evaluate(() => (window as any).__emsolver.store.getState().view3d.errorCode)).toBe(1006)
    await shot(page, 'view3d-too-large')
    expect(rail).not.toBeNull()
    // the Region tool on the Board tab: a box over the middle of the rail's copper, then Open in 3D
    await openTab(page, /Board/)
    await page.getByRole('toolbar', { name: 'Main toolbar' }).getByRole('button', { name: 'Region for 3D view (R)' }).click()
    const [x0, y0, x1, y1] = rail!
    const box = [x0 + (x1 - x0) * 0.25, y0 + (y1 - y0) * 0.25, x0 + (x1 - x0) * 0.75, y0 + (y1 - y0) * 0.75]
    const [ax, ay] = await pagePoint(page, box[0], box[1])
    const [bx, by] = await pagePoint(page, box[2], box[3])
    await page.mouse.move(ax, ay)
    await page.mouse.down()
    await page.mouse.move((ax + bx) / 2, (ay + by) / 2, { steps: 4 })
    await page.mouse.move(bx, by, { steps: 4 })
    await page.mouse.up()
    await page.getByRole('button', { name: 'Open in 3D' }).click()
    await expect(tab).toHaveAttribute('aria-selected', 'true')
    await page.waitForFunction(() => {
      const s = (window as any).__emsolver.store.getState(), d = (window as any).__emsolver3d
      return s.view3d.status === 'ready' && !!s.view3d.region && !!d && d.builds > 0 && d.frames > 0
    }, null, { timeout: 60_000 })
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    await expect(page.getByRole('radiogroup', { name: 'Region' }).getByRole('radio', { name: 'Region' })).toHaveAttribute('aria-checked', 'true')
    const got = await page.evaluate(() => {
      const s = (window as any).__emsolver.store.getState()
      return { region: s.view3d.region as { x0: number; y0: number; x1: number; y1: number }, scene: s.view3d.scene.region_mm as number[], empty: s.view3d.scene.empty_reason }
    })
    const tol = Math.max(0.5, (x1 - x0) * 0.01) // the drag lands on whole pixels
    expect(Math.abs(got.region.x0 - box[0])).toBeLessThan(tol)
    expect(Math.abs(got.region.y0 - box[1])).toBeLessThan(tol)
    expect(Math.abs(got.region.x1 - box[2])).toBeLessThan(tol)
    expect(Math.abs(got.region.y1 - box[3])).toBeLessThan(tol)
    expect(got.empty).toBeNull()
    // the engine drew that region: its scene box lies inside the dragged box
    expect(got.scene[0]).toBeGreaterThanOrEqual(got.region.x0 - 1e-6)
    expect(got.scene[2]).toBeLessThanOrEqual(got.region.x1 + 1e-6)
    await expect(status3d(page)).toHaveCount(0)
    await shot(page, 'view3d-region')
    // back to the whole rail: the engine's 1006 again
    await page.getByRole('radiogroup', { name: 'Region' }).getByRole('radio', { name: 'Whole rail' }).click()
    await expect(status3d(page)).toContainText('Use the Region tool on the Board tab (R)')
  })

  test('performance record: payload, first frame and a scripted 360° orbit (60 frames)', async ({ page }) => {
    await openDemo(page)
    await runAll(page)
    await open3d(page)
    const t = await page.evaluate(timings3d)
    const framesBefore = await page.evaluate(() => (window as any).__emsolver3d.frames as number)
    const o = await page.evaluate(orbit3d, 60)
    const framesAfter = await page.evaluate(() => (window as any).__emsolver3d.frames as number)
    expect(framesAfter - framesBefore).toBeGreaterThanOrEqual(60) // every orbit step drew a frame
    const rec = { build: 'browser (vite dev, headless Chrome)', viewport: '1920x1080', ...t, orbit: o }
    await mkdir(RECORD, { recursive: true })
    await writeFile(`${RECORD}perf-view3d-browser.json`, JSON.stringify(rec, null, 2))
    console.log(`[perf3d] ${JSON.stringify(rec)}`)
    expect(t.bytes).toBeLessThan(25_000_000)
    expect(t.triangles).toBeLessThan(300_000)
    expect(t.payloadToFirstFrameMs).toBeLessThan(1500)
  })
})
