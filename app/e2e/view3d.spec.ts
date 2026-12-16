import { test, expect, type Page } from '@playwright/test'
import { noPageScroll, openDemo, runAll, wrapped } from './helpers'
import { shot } from './shots'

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
