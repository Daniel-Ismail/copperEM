import { test, expect, type Page } from '@playwright/test'
import { copyFile, mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { MARGIN } from '../src/plots/axes'
import { areas, copperPoint, frames, hex, noPageScroll, openDemo, openTab, pagePoint, pixelAt, runAll, settle, showOnly, wrapped } from './helpers'
import { shot } from './shots'

// Task 19: acceptance on the demo board. The whole app in the browser (browserPlatform, ?project=<demo>) on the real
// engine through the dev bridge. Screenshots (shots.ts) are named `task-19-<what>` and reach the SDD workspace only when
// E2E_SHOTS=task-19.

const store = (page: Page) => page.evaluate(() => {
  const s = (window as any).__emsolver.store.getState()
  return { tab: s.tab, nets: [...s.selection.nets].sort() as string[], isolate: s.selection.isolate as boolean, zoom: s.camera.zoom as number, camera: s.camera }
})

/** A DDR_DQ track on F.Cu (0.1 mm wide) and a track of another net on F.Cu, both long enough to click in the middle. */
const tracks = (page: Page) => page.evaluate(() => {
  const s = (window as any).__emsolver.store.getState()
  const f = s.geometry['F.Cu'].tracks as { net: string; start: number[]; end: number[]; width: number }[]
  const mid = (t: { start: number[]; end: number[] }) => [(t.start[0] + t.end[0]) / 2, (t.start[1] + t.end[1]) / 2]
  const long = f.filter((t) => Math.hypot(t.end[0] - t.start[0], t.end[1] - t.start[1]) > 4)
  const bus = s.buses.find((b: any) => /^DDR_DQ/.test(b.name))
  const dq = long.filter((t) => bus.nets.includes(t.net))
  const other = long.find((t) => !bus.nets.includes(t.net) && !/^DDR/.test(t.net) && t.width >= 0.1 && t.width <= 0.2)!
  return { bus: bus as { name: string; nets: string[] }, dq: dq.map((t) => ({ net: t.net, at: mid(t) })), other: { net: other.net, at: mid(other) } }
})

for (const vp of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
  test(`no page scroll, nothing wraps and the board is the largest panel at ${vp.width}x${vp.height}`, async ({ page }) => {
    await page.setViewportSize(vp)
    await openDemo(page)
    await noPageScroll(page)
    expect(await wrapped(page)).toEqual([])
    const { board, others } = await areas(page)
    for (const [name, a] of Object.entries(others)) expect(board, `board vs ${name}`).toBeGreaterThan(a)
    if (vp.width === 1920) expect(board).toBeGreaterThanOrEqual(0.5 * vp.width * vp.height)
  })
}

test('no text is cut off in any toolbar, tab strip or status bar at 1280x720 (hidden or complete, never clipped)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openDemo(page)
  await runAll(page)
  for (const tab of [/^Board/, /PDN impedance/, 'Net classification']) {
    await openTab(page, tab)
    const cut = await page.evaluate(() => {
      const out: string[] = []
      for (const row of document.querySelectorAll('[data-nowrap]')) {
        const r = row.getBoundingClientRect()
        for (const el of row.querySelectorAll('*')) {
          if (el.children.length || !(el.textContent ?? '').trim()) continue
          const cs = getComputedStyle(el)
          if (cs.visibility === 'hidden' || cs.display === 'none') continue
          const b = el.getBoundingClientRect()
          // a leaf whose own text overflows its box, or whose box leaves the row
          // (a status-bar text that elides with an ellipsis is fine while it keeps a readable width)
          const clippedByBox = el.scrollWidth > el.clientWidth + 1 && cs.display !== 'inline' && !(cs.textOverflow === 'ellipsis' && el.clientWidth >= 80)
          const outsideRow = b.width > 0 && (b.right > r.right + 1 || b.left < r.left - 1)
          if (clippedByBox || outsideRow) out.push(`${row.getAttribute('aria-label') ?? row.getAttribute('role') ?? row.tagName}: ${(el.textContent ?? '').trim().slice(0, 40)}`)
        }
      }
      return out
    })
    expect(cut, String(tab)).toEqual([])
  }
})

for (const vp of [{ width: 1920, height: 1080 }, { width: 1280, height: 720 }]) {
  test(`the rail caption of the board tab is whole when it is visible, and visible at 1920 (${vp.width}x${vp.height})`, async ({ page }) => {
    await page.setViewportSize(vp)
    await openDemo(page)
    const cap = page.locator('[data-caption]')
    const text = await cap.evaluate((e) => e.textContent ?? '')
    expect(text.length).toBeGreaterThan(10)
    const m = await cap.evaluate((e) => {
      const t = e.firstElementChild as HTMLElement
      return { vis: getComputedStyle(t).visibility, tw: t.scrollWidth, bw: (e as HTMLElement).clientWidth }
    })
    if (vp.width === 1920) {
      expect(m.vis, 'the caption must be shown at 1920').toBe('visible')
      await expect(cap.locator('span')).toBeVisible()
      await expect(cap.locator('span')).toHaveText(text)
    }
    // whole means its text fits its box; hidden is the allowed alternative
    if (m.vis === 'visible') expect(m.tw).toBeLessThanOrEqual(m.bw)
    else expect(vp.width).toBeLessThan(1920)
  })
}

test('run DC: converged, the FAIL IR-001 finding, the heatmap legend', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await page.getByRole('menubar').getByRole('menuitem', { name: 'Analysis' }).click()
  await page.getByRole('menuitem', { name: 'Run DC' }).click()
  await expect(page.locator('[data-field="run"]')).toHaveText(/DC solve converged in \d+ ms/, { timeout: 120_000 })
  const dc = await page.evaluate(() => (window as any).__emsolver.store.getState().dc.result)
  expect(dc.converged).toBe(true)
  await page.getByRole('tab', { name: /^Findings \(\d+\)$/ }).click()
  const row = page.locator('tr[data-finding="IR-001"]')
  await expect(row).toBeVisible()
  await expect(row).toContainText('FAIL')
  const drop = page.getByRole('radiogroup', { name: 'Overlay' }).getByRole('radio', { name: 'Voltage drop' })
  await drop.click()
  await expect(drop).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  // the heat is on the board: copper canvas pixels over the plane differ from the layout-only colour
  await settle(page)
  const px = await page.evaluate(() => {
    const c = document.querySelector('canvas[data-layer="copper"]') as HTMLCanvasElement
    const gl = c.getContext('webgl2') as WebGL2RenderingContext
    const a = new Uint8Array(c.width * c.height * 4)
    gl.readPixels(0, 0, c.width, c.height, gl.RGBA, gl.UNSIGNED_BYTE, a)
    const seen = new Set<number>()
    for (let i = 0; i < a.length; i += 4 * 97) seen.add((a[i] >> 4) << 8 | (a[i + 1] >> 4) << 4 | (a[i + 2] >> 4))
    return seen.size
  })
  expect(px).toBeGreaterThan(30) // a colour ramp, not four flat layer colours
})

test('clicking the finding zooms to U1', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('tab', { name: /^Findings \(\d+\)$/ }).click()
  const id = 'IR-001' // the demo's DC failure: +0V85_CORE at (73, 15) mm, on U1
  const before = (await store(page)).zoom
  await page.locator(`tr[data-finding="${id}"]`).click()
  await expect.poll(async () => (await store(page)).zoom).toBeGreaterThan(before * 1.5)
  const r = await page.evaluate((fid) => {
    const s = (window as any).__emsolver.store.getState()
    const f = s.dc.result.findings.find((x: any) => x.id === fid)
    const u1 = s.project.board.footprints.find((p: any) => p.ref === 'U1')
    return { cam: s.camera, at: f.at_mm, bbox: u1.bbox_mm, tab: s.tab }
  }, id)
  expect(r.tab).toBe('board')
  // the camera centre sits at the finding location, which lies within U1's neighbourhood (bbox grown by 3 mm)
  const [x0, y0, x1, y1] = r.bbox
  expect(r.cam.cx).toBeGreaterThan(x0 - 3); expect(r.cam.cx).toBeLessThan(x1 + 3)
  expect(r.cam.cy).toBeGreaterThan(y0 - 3); expect(r.cam.cy).toBeLessThan(y1 + 3)
  // (the view area's middle is 17 px right of and 9 px below the canvas's, for the rulers)
  expect(Math.hypot(r.cam.cx - r.at[0], r.cam.cy - r.at[1]) * r.cam.zoom).toBeLessThan(20)
})

test('wheel zoom keeps the point under the cursor', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const worldAt = (px: number, py: number) => page.evaluate(([sx, sy]) => {
    const c = (window as any).__emsolver.store.getState().camera
    const r = (document.querySelector('[aria-label="Board view"]') as HTMLElement).getBoundingClientRect()
    return [(sx - r.left - r.width / 2) / c.zoom + c.cx, (sy - r.top - r.height / 2) / c.zoom + c.cy]
  }, [px, py])
  const [fx, fy] = await pagePoint(page, 40, 20)
  const x = Math.round(fx), y = Math.round(fy)
  const before = await worldAt(x, y)
  await page.mouse.move(x, y)
  await page.mouse.wheel(0, -300)
  await expect.poll(async () => (await store(page)).zoom).toBeGreaterThan(0)
  const z = (await store(page)).zoom
  await page.mouse.wheel(0, -300)
  await expect.poll(async () => (await store(page)).zoom).toBeGreaterThan(z)
  const after = await worldAt(x, y)
  expect(after[0]).toBeCloseTo(before[0], 5)
  expect(after[1]).toBeCloseTo(before[1], 5)
  await noPageScroll(page)
})

for (const dpr of [1, 2]) {
  test(`selects a track by clicking it at dpr ${dpr}`, async ({ browser }) => {
    const ctx = await browser.newContext({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: dpr })
    const page = await ctx.newPage()
    try {
      await openDemo(page)
      expect(await page.evaluate(() => devicePixelRatio)).toBe(dpr)
      // DDR_DQ1: a 0.1 mm F.Cu trace from (70, 15.5) to (82, 15.5); F.Cu active so no plane is drawn over it
      await page.evaluate(() => {
        const st = (window as any).__emsolver.store.getState()
        st.setView({ activeLayer: 'F.Cu' })
        st.setCamera({ cx: 76, cy: 15.5, zoom: 60 })
      })
      await settle(page)
      const [px, py] = await pagePoint(page, 76, 15.5)
      await page.mouse.click(px, py)
      expect((await store(page)).nets).toEqual(['DDR_DQ1'])
      await expect(page.getByRole('region', { name: /Selection/ })).toContainText('DDR_DQ1')
    } finally { await ctx.close() }
  })
}

test('probe tool reads a drop value', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('radiogroup', { name: 'Overlay' }).getByRole('radio', { name: 'Voltage drop' }).click()
  await page.getByRole('toolbar', { name: 'Main toolbar' }).getByRole('button', { name: /^Probe/ }).click()
  const u1 = await page.evaluate(() => (window as any).__emsolver.store.getState().project.board.footprints.find((p: any) => p.ref === 'U1').at_mm as number[])
  await page.evaluate(([x, y]) => (window as any).__emsolver.store.getState().setCamera({ cx: x, cy: y, zoom: 30 }), u1)
  await settle(page)
  const [px, py] = await pagePoint(page, u1[0], u1[1])
  await page.mouse.click(px, py)
  await expect.poll(async () => page.evaluate(() => (window as any).__emsolver.store.getState().probes.length)).toBe(1)
  await page.getByRole('tab', { name: /^Probes \(1\)$/ }).click()
  const cell = page.getByRole('table', { name: 'Probes' }).locator('tbody tr').first().locator('td').nth(4)
  await expect(cell).toContainText(/^\d+\.\d/)
})

test('PDN: markers and a linked plane map', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('tab', { name: /PDN impedance/ }).click()
  const markers = page.getByRole('table', { name: 'Markers' })
  await expect(markers).toBeVisible()
  for (const m of ['M1', 'M2', 'M3']) await expect(markers.getByText(m, { exact: true })).toBeVisible()
  const plot = page.getByRole('application', { name: 'Z(f) plot' })
  const box = (await plot.boundingBox())!
  const f = await page.evaluate(() => (window as any).__emsolver.store.getState().pdn.result.f as number[])
  const x = MARGIN.l + ((Math.log10(12e6) - Math.log10(f[0])) / (Math.log10(f[f.length - 1]) - Math.log10(f[0]))) * (box.width - MARGIN.l - MARGIN.r)
  await page.mouse.move(box.x + x, box.y + box.height / 2)
  const card = page.getByRole('region', { name: 'Plane map at cursor' })
  await expect(card.locator('canvas')).toBeVisible({ timeout: 10_000 })
  // the demo rail runs on the plane model: the map is of its cavity, named under it (Task 22)
  await expect(card.getByRole('combobox', { name: 'Cavity' })).toHaveValue('In1.Cu/In2.Cu')
  const lit = await card.locator('canvas').evaluate((c: HTMLCanvasElement) => {
    const ctx = c.getContext('2d')
    if (!ctx) throw new Error('the plane map canvas has no 2D context')
    if (!c.width || !c.height) throw new Error('the plane map canvas is empty (0 px)')
    const d = ctx.getImageData(0, 0, c.width, c.height).data
    let n = 0
    for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 0 && (d[i] | d[i + 1] | d[i + 2])) n++
    return { lit: n, total: d.length / 4 }
  })
  expect(lit.lit).toBeGreaterThan(lit.total / 2) // a coloured map over most of the canvas, not a few stray pixels
})

test('HTML report export: the verdict word is FAIL and finding IR-001 is in the findings section', async ({ page, browser }) => {
  const dir = await mkdtemp(path.join(tmpdir(), 'copperem-report-'))
  try {
    await page.setViewportSize({ width: 1920, height: 1080 })
    await openDemo(page)
    await runAll(page)
    await page.getByRole('menubar').getByRole('menuitem', { name: 'File' }).click()
    await page.getByRole('menuitem', { name: 'Export report (HTML)…' }).click()
    const out = path.join(dir, 'report.html')
    await page.getByRole('dialog').getByLabel('Path').fill(out)
    await page.getByRole('dialog').getByLabel('Path').press('Enter')
    await expect.poll(() => readFile(out, 'utf8').then((t) => t.length, () => 0), { timeout: 120_000 }).toBeGreaterThan(1000)
    const html = await readFile(out, 'utf8')
    // The stylesheet names `.verdict.FAIL` in every report, so the words are read from the rendered elements.
    const view = await browser.newPage()
    try {
      await view.setContent(html)
      await expect(view.locator('.verdict .word')).toHaveText('FAIL')
      const ir = view.locator('h2:text-is("Findings") ~ .finding', { has: view.locator('.n', { hasText: /^IR-001$/ }) })
      await expect(ir).toHaveCount(1)
      await expect(ir.locator('.badge')).toHaveText('FAIL')
    } finally { await view.close() }
  } finally { await rm(dir, { recursive: true, force: true }) }
})

// ---- the owner's explicit UI asks (R61) ------------------------------------------------------------------------------

test('selecting a bus highlights all its nets on the board and dims the rest', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const t = await tracks(page)
  expect(t.bus.nets).toEqual(['DDR_DQ0', 'DDR_DQ1', 'DDR_DQ2', 'DDR_DQ3'])
  expect(t.bus.name).toBe('DDR_DQ[0..3]')
  const dq = t.bus.nets.map((n) => t.dq.find((d) => d.net === n)!)
  expect(dq.every(Boolean)).toBe(true)
  const before: string[] = []
  for (const d of dq) before.push(hex(await pixelAt(page, d.at[0], d.at[1])))
  const otherBefore = hex(await pixelAt(page, t.other.at[0], t.other.at[1]))
  expect(new Set(before).size).toBe(1) // every DQ trace has the F.Cu colour
  expect(before[0]).toBe('#C83434')
  expect(otherBefore).toBe('#C83434')

  await page.getByRole('searchbox', { name: 'Filter nets and buses' }).fill('DDR_DQ')
  await page.locator('[data-net-list] [data-row="DDR_DQ[0..3]"]').click()
  expect((await store(page)).nets).toEqual(t.bus.nets)
  const lum = (h: string) => parseInt(h.slice(1, 3), 16) + parseInt(h.slice(3, 5), 16) + parseInt(h.slice(5, 7), 16)
  const base = lum(before[0])
  const after: string[] = []
  for (const d of dq) after.push(hex(await pixelAt(page, d.at[0], d.at[1])))
  const dimmed = lum(hex(await pixelAt(page, t.other.at[0], t.other.at[1])))
  // the ordering selected > base > dimmed, each step by a clear margin (a quarter of the base brightness)
  const margin = base / 4
  for (const a of after) expect(lum(a), 'the selected bus nets are lifted above the unselected look').toBeGreaterThan(base + margin)
  expect(dimmed, 'the other net is dimmed below the unselected look').toBeLessThan(base - margin)
})

test('double-clicking a track selects its whole bus', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const t = await tracks(page)
  const d = t.dq.find((x) => x.net === 'DDR_DQ2')!
  // F.Cu active: with In2.Cu active its +0V85_CORE plane is drawn over the DDR traces and gets the click
  await page.evaluate(([x, y]) => {
    const st = (window as any).__emsolver.store.getState()
    st.setView({ activeLayer: 'F.Cu' })
    st.setCamera({ cx: x, cy: y, zoom: 60 })
  }, d.at)
  await settle(page)
  const [px, py] = await pagePoint(page, d.at[0], d.at[1])
  await page.mouse.move(px, py)
  await page.mouse.dblclick(px, py)
  expect((await store(page)).nets).toEqual(t.bus.nets)
})

test('isolate hides the other nets', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const t = await tracks(page)
  const d = t.dq[0]
  const layers = await page.evaluate(() => (window as any).__emsolver.store.getState().project.board.layers as string[])
  await page.evaluate((ls) => (window as any).__emsolver.store.getState().setView({ visible: Object.fromEntries(ls.map((l) => [l, false])) }), layers)
  const bare = hex(await pixelAt(page, t.other.at[0], t.other.at[1]))
  await page.evaluate((ls) => (window as any).__emsolver.store.getState().setView({ visible: Object.fromEntries(ls.map((l) => [l, true])) }), layers)
  expect(hex(await pixelAt(page, t.other.at[0], t.other.at[1]))).toBe('#C83434') // visible before
  await page.getByRole('searchbox', { name: 'Filter nets and buses' }).fill('DDR_DQ')
  await page.locator('[data-net-list] [data-row="DDR_DQ[0..3]"]').click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Isolate' }).click()
  expect((await store(page)).isolate).toBe(true)
  // hidden: what is left under the other net's track is what an all-layers-hidden board shows there
  expect(hex(await pixelAt(page, t.other.at[0], t.other.at[1]))).toBe(bare)
  expect(hex(await pixelAt(page, d.at[0], d.at[1]))).not.toBe(bare) // the isolated bus is still drawn
})

test('a layer visibility toggle hides that layer: the pixel becomes the bare-board pixel', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const t = await tracks(page)
  const [x, y] = t.other.at
  const layers = await page.evaluate(() => (window as any).__emsolver.store.getState().project.board.layers as string[])
  await showOnly(page, [])
  const bare = hex(await pixelAt(page, x, y)) // every layer hidden: the board background under that point
  await showOnly(page, ['F.Cu'])
  expect(hex(await pixelAt(page, x, y))).toBe('#C83434')
  expect(bare).not.toBe('#C83434')
  await showOnly(page, layers)
  await page.getByRole('button', { name: 'Hide In1.Cu' }).click()
  await page.getByRole('button', { name: 'Hide In2.Cu' }).click()
  await page.getByRole('button', { name: 'Hide B.Cu' }).click()
  expect(hex(await pixelAt(page, x, y))).toBe('#C83434')
  await page.getByRole('button', { name: 'Hide F.Cu' }).click()
  expect(hex(await pixelAt(page, x, y)), 'F.Cu hidden: nothing is left but the bare board').toBe(bare)
  await page.getByRole('button', { name: 'Show F.Cu' }).click()
  expect(hex(await pixelAt(page, x, y))).toBe('#C83434')
})

test('the four copper layers carry their KiCad default colours: swatches and canvas pixels', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const want: Record<string, string> = { 'F.Cu': '#C83434', 'In1.Cu': '#7FC87F', 'In2.Cu': '#CE7D2C', 'B.Cu': '#4D7FC4' }
  const got = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll('[data-swatch]')].map((sw) => {
    const [R, G, B] = getComputedStyle(sw).backgroundColor.match(/\d+/g)!.map(Number)
    return [sw.getAttribute('data-swatch'), '#' + [R, G, B].map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase()]
  })))
  expect(got).toMatchObject(want)
  // and on the canvas: a point of known copper of each layer, that layer alone visible and active, against the bare board
  const [bx, by] = await copperPoint(page, 'F.Cu')
  await showOnly(page, [])
  const bare = hex(await pixelAt(page, bx, by))
  for (const [layer, colour] of Object.entries(want)) {
    const [x, y] = await copperPoint(page, layer)
    await showOnly(page, [layer])
    const px = hex(await pixelAt(page, x, y, 80, layer))
    expect(px, `${layer} copper at (${x}, ${y})`).toBe(colour)
    expect(px).not.toBe(bare)
  }
})

test('the CopperEM wordmark is in the menu bar', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  const bar = page.getByRole('menubar')
  await expect(bar.getByText('Copper', { exact: true })).toBeVisible()
  await expect(bar.getByText('EM', { exact: true })).toBeVisible()
})

// ---- screenshots for the visual review (Step 3) -------------------------------------------------------------------

test('screenshots: board 1920 and 1280, PDN 1920, classification 1920', async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 })
  await openDemo(page)
  await runAll(page)
  await page.getByRole('radiogroup', { name: 'Overlay' }).getByRole('radio', { name: 'Voltage drop' }).click()
  await expect(page.getByText('Drop [mV]')).toBeVisible()
  await settle(page)
  await shot(page, 'task-19-board-1920')
  await openTab(page, /PDN impedance/)
  await expect(page.getByRole('application', { name: 'Z(f) plot' })).toBeVisible()
  await frames(page)
  await shot(page, 'task-19-pdn-1920')
  await openTab(page, 'Net classification')
  await expect(page.locator('[data-row] [data-testid="status"]').first()).toBeVisible()
  await frames(page)
  await shot(page, 'task-19-classification-1920')
  await openTab(page, /^Board/)
  await page.setViewportSize({ width: 1280, height: 720 })
  await expect.poll(() => page.evaluate(() => innerWidth)).toBe(1280)
  await settle(page)
  await shot(page, 'task-19-board-1280')
})
