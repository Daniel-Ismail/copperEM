import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { Footprint, Rail } from '../engine/types'
import { BoardView } from './BoardView'
import { BoardTab } from '../views/BoardTab'
import { fit, screenToWorld, worldToScreen } from './camera'
import { NET_DIM, NET_HIDDEN, NET_HIGHLIGHT, NET_NORMAL, type BoardRenderer } from './renderer'
import type { Hit } from './hit'

// ---- stubs ---------------------------------------------------------------------------------------------------

const hitStub = vi.hoisted(() => ({
  hit: vi.fn((_layer: string, _x: number, _y: number, _tol: number, _opts?: { partSides?: string[]; above?: string[]; hidden?: (net: string) => boolean }): unknown => null),
  netBox: vi.fn((_net: string): unknown => null),
  zoneBox: vi.fn((_id: string): unknown => null),
}))
vi.mock('./hit', async (orig) => ({ ...(await orig<typeof import('./hit')>()), hitIndexFor: () => hitStub }))

class StubRenderer {
  renders = 0
  setLayersCalls = 0
  netStates: Uint8Array[] = []
  netColors: (Uint8Array | null)[] = []
  heat: { layer: string | null; t: Float32Array; opacity: number; contour: { values: Float32Array; level: number } | null | undefined }[] = []
  overlay: string[][] = []
  styles: Record<string, { visible?: boolean }> = {}
  active: string | null = null
  setLayers() { this.setLayersCalls++ }
  setLayerStyle(l: string, s: { visible?: boolean }) { this.styles[l] = { ...this.styles[l], ...s } }
  setActiveLayer(l: string | null) { this.active = l }
  setNetState(s: Uint8Array) { this.netStates.push(s) }
  setNetColors(c: Uint8Array | null) { this.netColors.push(c) }
  setHeatmap(layer: string | null, _g: unknown, t: Float32Array, _lut: unknown, opacity: number, contour?: { values: Float32Array; level: number } | null) { this.heat.push({ layer, t, opacity, contour }) }
  setOverlayLayers(names: string[]) { this.overlay.push([...names]) }
  setOutline() {}
  downsample = 1
  heatDownsample() { return this.downsample }
  render() { this.renders++ }
  stats() { return { drawCalls: 0, triangles: 0, passes: [], passTriangles: {}, lines: 0 } }
  dispose() {}
}

const W = 800
const H = 500

class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(el: Element) { this.cb([{ target: el, contentRect: { width: W, height: H } } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver) }
  unobserve() {}
  disconnect() {}
}

const saved: { [k: string]: PropertyDescriptor | undefined } = {}
beforeAll(() => {
  saved.cw = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
  saved.ch = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientHeight')
  saved.ctx = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => W })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => H })
  // jsdom has no canvas backend; the view must cope with a missing 2-D context.
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => null })
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
})
afterAll(() => {
  for (const [k, proto, name] of [['cw', HTMLElement.prototype, 'clientWidth'], ['ch', HTMLElement.prototype, 'clientHeight'], ['ctx', HTMLCanvasElement.prototype, 'getContext']] as const) {
    if (saved[k]) Object.defineProperty(proto, name, saved[k]!)
    else delete (proto as unknown as Record<string, unknown>)[name]
  }
  vi.unstubAllGlobals()
})

// ---- fixture ---------------------------------------------------------------------------------------------------

const rail: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const NETS = ['GND', 'VDD', 'DDR_DQ0', 'DDR_DQ1', 'SIG']
const board = {
  board_id: 'b1', layers: LAYERS, nets: NETS, warnings: [], outline_mm: sq(0, 0, 100, 40), stackup: [],
  footprints: [{ ref: 'U1', value: 'SoC', lib_id: 'x:y', layer: 'F.Cu', at_mm: [65, 15], angle_deg: 0, bbox_mm: [60, 10, 70, 20] }],
}
const geom = (layer: string) => ({
  layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [],
  zones: layer === 'In2.Cu' ? [{ net: 'VDD', rings: [sq(0, 0, 100, 40)] }] : [],
})
function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
// 2 x 1 cells of 50 mm: x 0..50 and 50..100, y 0..50. Maps for F.Cu and In2.Cu only (none for In1.Cu, B.Cu).
const dcWire = {
  converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.02, band_v: 0.03, budget_v: 0.03, passed: true,
  load_drops: {}, pad_drops: {}, grid: { x0_mm: 0, y0_mm: 0, h_mm: 50, nx: 2, ny: 1, layers: ['F.Cu', 'In2.Cu'] },
  drop_mv: [b64([1, 2]), b64([12.34, 20])], j_a_per_mm: [b64([0.1, 0.2]), b64([0.42, 1.5])],
  warnings: [], via_current_max_a: 0, vias: [], findings: [],
}
const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}

let client: FakeClient
let store: AppStore
let stub: StubRenderer

beforeEach(async () => {
  hitStub.hit.mockReset().mockReturnValue(null)
  hitStub.netBox.mockReset().mockReturnValue(null)
  hitStub.zoneBox.mockReset().mockReturnValue(null)
  client = new FakeClient()
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.open', board)
  client.on('board.geometry', (p: { layer: string }) => geom(p.layer))
  client.on('nets.classify', () => NETS.map(n => ({ net: n, cls: n === 'VDD' ? 'power' : n.startsWith('DDR') ? 'high_speed' : 'low_speed', rule: 6, reason: 'x', confirmed: false })))
  client.on('dc.run', { job_id: 'j1' })
  client.on('dc.result', dcWire)
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/demo.project.toml')
  stub = new StubRenderer()
})
afterEach(() => { Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 1 }) })

const factory = () => stub as unknown as BoardRenderer
function mount(ui: 'view' | 'tab' = 'view') {
  const r = render(<StoreProvider store={store}>{ui === 'view' ? <BoardView rendererFactory={factory} /> : <BoardTab rendererFactory={factory} />}</StoreProvider>)
  const root = screen.getByRole('application', { name: 'Board view' })
  return { ...r, root }
}
const frame = () => act(async () => { await new Promise(r => requestAnimationFrame(() => r(null))) })
const cam = () => store.getState().camera!
function click(el: Element, x: number, y: number, opts: { shiftKey?: boolean } = {}) {
  fireEvent.pointerDown(el, { clientX: x, clientY: y, button: 0, pointerId: 1, ...opts })
  fireEvent.pointerUp(el, { clientX: x, clientY: y, button: 0, pointerId: 1, ...opts })
}
const track = (net: string): Hit => ({ kind: 'track', net, layer: 'In2.Cu', index: 0 })

// ---- the brief's tests ---------------------------------------------------------------------------------------------

test('wheel zooms about the cursor', () => {
  const { root } = mount()
  const before = cam()
  const [wx, wy] = screenToWorld(before, W, H, 300, 200)
  fireEvent.wheel(root, { clientX: 300, clientY: 200, deltaY: -500 })
  const after = cam()
  expect(after.zoom).toBeGreaterThan(before.zoom)
  expect(after.zoom / before.zoom).toBeCloseTo(1.0015 ** 500, 6)
  const [ax, ay] = screenToWorld(after, W, H, 300, 200)
  expect(ax).toBeCloseTo(wx, 6)
  expect(ay).toBeCloseTo(wy, 6)
})

test('Home fits the board', () => {
  const { root } = mount()
  fireEvent.wheel(root, { clientX: 300, clientY: 200, deltaY: -800 })
  fireEvent.keyDown(root, { key: 'Home' })
  const c = cam()
  // the board box fills the area right of the 34 px ruler and below the 18 px ruler
  expect(c.zoom).toBeCloseTo(fit({ x0: 0, y0: 0, x1: 100, y1: 40 }, W - 34, H - 18).zoom, 9)
  const [sx, sy] = worldToScreen(c, W, H, 50, 20)
  expect(sx).toBeCloseTo(34 + (W - 34) / 2, 6)
  expect(sy).toBeCloseTo(18 + (H - 18) / 2, 6)
})

test('click selects the hit; Shift adds; empty clears', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValueOnce(track('A'))
  click(root, 300, 200)
  expect(store.getState().selection.nets).toEqual(['A'])
  hitStub.hit.mockReturnValueOnce(track('B'))
  click(root, 320, 210, { shiftKey: true })
  expect(store.getState().selection.nets).toEqual(['A', 'B'])
  click(root, 600, 400)
  expect(store.getState().selection.nets).toEqual([])
})

test('clicking a via selects the via and its net', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValueOnce({ kind: 'via', net: 'VDD', index: 3 })
  click(root, 300, 200)
  expect(store.getState().selection).toMatchObject({ vias: ['3'], nets: ['VDD'], parts: [], zones: [] })
  // Shift adds the via and keeps the net selected once, never toggling it off
  hitStub.hit.mockReturnValueOnce({ kind: 'via', net: 'VDD', index: 4 })
  click(root, 320, 210, { shiftKey: true })
  expect(store.getState().selection).toMatchObject({ vias: ['3', '4'], nets: ['VDD'] })
  hitStub.hit.mockReturnValueOnce(track('A'))
  click(root, 330, 210)
  expect(store.getState().selection).toMatchObject({ vias: [], nets: ['A'] })
})

test('double-click on a bus member selects the whole bus', () => {
  const { root } = mount()
  expect(store.getState().buses.map(b => b.name)).toContain('DDR_DQ[0..1]')
  hitStub.hit.mockReturnValue(track('DDR_DQ1'))
  fireEvent.doubleClick(root, { clientX: 300, clientY: 200 })
  expect(store.getState().selection.nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
})

test('probe tool adds a probe with the map value', async () => {
  await store.getState().runDc()
  const { root } = mount()
  fireEvent.keyDown(root, { key: 'p' })
  expect(store.getState().tool).toBe('probe')
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20) // first cell: 12.34 mV on In2.Cu
  click(root, sx, sy)
  expect(store.getState().probes).toHaveLength(1)
  expect(store.getState().probes[0]).toMatchObject({ layer: 'In2.Cu' })
  expect(screen.getByText('P1 12.3 mV')).toBeTruthy()
})

test('screen-to-world honours devicePixelRatio', () => {
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 })
  const { root, container } = mount()
  const canvas = container.querySelector('canvas[data-layer="copper"]') as HTMLCanvasElement
  expect(canvas.width).toBe(2 * canvas.clientWidth)
  expect(canvas.height).toBe(2 * canvas.clientHeight)
  hitStub.hit.mockClear()
  click(root, 100, 80)
  const [wx, wy] = screenToWorld(cam(), W, H, 100, 80)
  expect(hitStub.hit).toHaveBeenCalledWith('In2.Cu', wx, wy, expect.any(Number), expect.anything())
})

test('context menu is the app menu, not the browser one', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('VDD'))
  const notPrevented = fireEvent.contextMenu(root, { clientX: 200, clientY: 150 })
  expect(notPrevented).toBe(false)
  expect(screen.getByRole('menuitem', { name: 'Isolate net' })).toBeTruthy()
  for (const n of ['Highlight net', 'Zoom to net', 'Copy coordinates']) expect(screen.getByRole('menuitem', { name: n })).toBeTruthy()
})

// ---- interaction details (controller rulings) ----------------------------------------------------------------------

test('a press-release under 3 px is a click; a longer drag pans and does not select', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('A'))
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerMove(root, { clientX: 302, clientY: 201, button: 0, pointerId: 1 })
  fireEvent.pointerUp(root, { clientX: 302, clientY: 201, button: 0, pointerId: 1 })
  expect(store.getState().selection.nets).toEqual(['A'])
  store.getState().clearSelection()
  const c0 = cam()
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerMove(root, { clientX: 340, clientY: 230, button: 0, pointerId: 1 })
  fireEvent.pointerUp(root, { clientX: 340, clientY: 230, button: 0, pointerId: 1 })
  expect(store.getState().selection.nets).toEqual([])
  expect(cam().cx).toBeCloseTo(c0.cx - 40 / c0.zoom, 9)
  expect(cam().cy).toBeCloseTo(c0.cy - 30 / c0.zoom, 9)
  expect(cam().zoom).toBe(c0.zoom)
})

test('middle-drag pans with any tool; left-drag with the probe tool does not', () => {
  const { root } = mount()
  store.getState().setTool('probe')
  const c0 = cam()
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerMove(root, { clientX: 360, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerUp(root, { clientX: 360, clientY: 200, button: 0, pointerId: 1 })
  expect(cam()).toEqual(c0)
  expect(store.getState().probes).toHaveLength(0) // a drag is not a click
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 1, pointerId: 2 })
  fireEvent.pointerMove(root, { clientX: 360, clientY: 200, button: 1, pointerId: 2 })
  fireEvent.pointerUp(root, { clientX: 360, clientY: 200, button: 1, pointerId: 2 })
  expect(cam().cx).toBeCloseTo(c0.cx - 60 / c0.zoom, 9)
})

test('double-click on empty board zooms x2 about the point', () => {
  const { root } = mount()
  const c0 = cam()
  const [wx, wy] = screenToWorld(c0, W, H, 400, 300)
  fireEvent.doubleClick(root, { clientX: 400, clientY: 300 })
  expect(cam().zoom).toBeCloseTo(2 * c0.zoom, 9)
  const [ax, ay] = screenToWorld(cam(), W, H, 400, 300)
  expect(ax).toBeCloseTo(wx, 6); expect(ay).toBeCloseTo(wy, 6)
})

test('double-click on a track outside any bus selects its net', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('SIG'))
  fireEvent.doubleClick(root, { clientX: 300, clientY: 200 })
  expect(store.getState().selection.nets).toEqual(['SIG'])
})

test('keys: S / P / M tools, + / - zoom about the centre, arrows pan 10 %, Esc clears selection and measure', () => {
  const { root } = mount()
  fireEvent.keyDown(root, { key: 'm' }); expect(store.getState().tool).toBe('measure')
  fireEvent.keyDown(root, { key: 's' }); expect(store.getState().tool).toBe('select')
  const c0 = cam()
  fireEvent.keyDown(root, { key: '+' })
  expect(cam().zoom).toBeGreaterThan(c0.zoom)
  fireEvent.keyDown(root, { key: '-' })
  expect(cam().zoom).toBeCloseTo(c0.zoom, 9)
  const c1 = cam()
  fireEvent.keyDown(root, { key: 'ArrowRight' })
  expect(cam().cx).toBeCloseTo(c1.cx + (0.1 * W) / c1.zoom, 9)
  fireEvent.keyDown(root, { key: 'ArrowUp' })
  expect(cam().cy).toBeCloseTo(c1.cy - (0.1 * H) / c1.zoom, 9)

  store.getState().select('net', 'VDD')
  fireEvent.keyDown(root, { key: 'm' })
  click(root, 100, 100)
  expect(screen.getByTestId('measure')).toBeTruthy()
  fireEvent.keyDown(root, { key: 'Escape' })
  expect(store.getState().selection.nets).toEqual([])
  expect(screen.queryByTestId('measure')).toBeNull()
})

test('Z zooms to the selection bounds', () => {
  const { root } = mount()
  hitStub.netBox.mockImplementation((n: string) => (n === 'SIG' ? { x0: 10, y0: 10, x1: 20, y1: 15 } : null))
  store.getState().select('net', 'SIG')
  fireEvent.keyDown(root, { key: 'z' })
  const [x0, y0] = worldToScreen(cam(), W, H, 10, 10)
  const [x1, y1] = worldToScreen(cam(), W, H, 20, 15)
  expect(x0).toBeGreaterThanOrEqual(34); expect(x1).toBeLessThanOrEqual(W); expect(y0).toBeGreaterThanOrEqual(18); expect(y1).toBeLessThanOrEqual(H)
  expect(x1 - x0).toBeGreaterThan(0.8 * (W - 34)) // the 10 mm box spans most of the width
})

test('requestZoom box fits the box', () => {
  mount()
  act(() => { store.getState().requestZoom({ kind: 'box', box: { x0: 10, y0: 10, x1: 20, y1: 15 } }) })
  const [x0, y0] = worldToScreen(cam(), W, H, 10, 10)
  const [x1, y1] = worldToScreen(cam(), W, H, 20, 15)
  expect(x0).toBeGreaterThanOrEqual(34); expect(x1).toBeLessThanOrEqual(W); expect(y0).toBeGreaterThanOrEqual(18); expect(y1).toBeLessThanOrEqual(H)
  expect(x1 - x0).toBeGreaterThan(0.8 * (W - 34))
  const z = cam().zoom
  act(() => { store.getState().requestZoom({ kind: 'in' }) })
  expect(cam().zoom / z).toBeCloseTo(1.5, 6)
  act(() => { store.getState().requestZoom({ kind: 'fit' }) })
  expect(cam().zoom).toBeCloseTo(fit({ x0: 0, y0: 0, x1: 100, y1: 40 }, W - 34, H - 18).zoom, 9)
})

test('a center request centres the point in the view area, which is widthMm wide (finding focus)', () => {
  mount()
  act(() => { store.getState().requestZoom({ kind: 'center', x: 92.5, y: 33, widthMm: 4 }) })
  const c = cam()
  // the view area is right of the 34 px ruler and below the 18 px ruler (no legend without an overlay)
  const [wx0] = screenToWorld(c, W, H, 34, 0)
  const [wx1] = screenToWorld(c, W, H, W, 0)
  expect(wx1 - wx0).toBeCloseTo(4, 6)
  const [cx, cy] = screenToWorld(c, W, H, 34 + (W - 34) / 2, 18 + (H - 18) / 2)
  expect(cx).toBeCloseTo(92.5, 6); expect(cy).toBeCloseTo(33, 6)
  expect(store.getState().zoomRequest).toBeNull()
})

test('the view publishes its fit zoom for the status bar zoom %', () => {
  mount()
  expect(store.getState().fitZoom).toBeCloseTo(fit({ x0: 0, y0: 0, x1: 100, y1: 40 }, W - 34, H - 18).zoom, 9)
})

test('hovering copper reports its net with the cursor', () => {
  hitStub.hit.mockReturnValue(track('VDD'))
  const { root } = mount()
  fireEvent.pointerMove(root, { clientX: 400, clientY: 250, pointerId: 1 })
  expect(store.getState().cursor).toMatchObject({ layer: 'In2.Cu', net: 'VDD' })
})

test('a zoom request made before BoardView is sized is applied once it is', () => {
  store.getState().requestZoom({ kind: 'box', box: { x0: 10, y0: 10, x1: 20, y1: 15 } })
  mount()
  const [x0] = worldToScreen(cam(), W, H, 10, 10)
  const [x1] = worldToScreen(cam(), W, H, 20, 15)
  expect(x1 - x0).toBeGreaterThan(0.8 * (W - 34)) // the 10 mm box, not the whole board
})

test('keys typed in the overlay toolbar do not reach the board', () => {
  mount('tab')
  const select = screen.getByRole('combobox', { name: 'Colormap' })
  select.focus()
  fireEvent.keyDown(select, { key: 'p' })
  expect(store.getState().tool).toBe('select')
})

test('measure: two clicks show the distance, dx and dy in mm', () => {
  const { root } = mount()
  fireEvent.keyDown(root, { key: 'm' })
  const [ax, ay] = worldToScreen(cam(), W, H, 10, 10)
  const [bx, by] = worldToScreen(cam(), W, H, 13, 14)
  click(root, ax, ay)
  click(root, bx, by)
  expect(screen.getByTestId('measure').textContent).toMatch(/5\.000 mm\s+Δx 3\.00\s+Δy 4\.00/)
})

test('the status bar feed: cursor follows the pointer, hint follows the tool', () => {
  const { root } = mount()
  expect(store.getState().hint).toBe('Wheel zoom · drag pan · click select · Shift add · double-click bus')
  fireEvent.pointerMove(root, { clientX: 300, clientY: 200, pointerId: 1 })
  const [wx, wy] = screenToWorld(cam(), W, H, 300, 200)
  expect(store.getState().cursor).toEqual({ x: wx, y: wy, layer: 'In2.Cu' })
  fireEvent.keyDown(root, { key: 'p' })
  expect(store.getState().hint).toMatch(/probe/i)
  fireEvent.keyDown(root, { key: 'm' })
  expect(store.getState().hint).toMatch(/measure/i)
  fireEvent.pointerLeave(root)
  expect(store.getState().cursor).toBeNull()
})

test('tooltip shows net, class, kind and layer, plus drop and |J| with a DC result', async () => {
  await store.getState().runDc()
  const { root } = mount()
  hitStub.hit.mockReturnValue({ kind: 'zone', id: 'In2.Cu#0', net: 'VDD', layer: 'In2.Cu' })
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  fireEvent.pointerMove(root, { clientX: sx, clientY: sy, pointerId: 1 })
  const tip = screen.getByRole('tooltip')
  expect(tip.textContent).toContain('VDD')
  expect(tip.textContent).toContain('Zone · L3 In2.Cu · Power')
  expect(tip.textContent).toContain('12.34 mV drop · |J| 0.42 A/mm')
})

test('Copy coordinates writes x.xxx, y.yyy mm; a missing clipboard is harmless', async () => {
  const { root } = mount()
  const writeText = vi.fn(async () => {})
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  const [sx, sy] = worldToScreen(cam(), W, H, 12.3456, 7.5)
  fireEvent.contextMenu(root, { clientX: sx, clientY: sy })
  fireEvent.click(screen.getByRole('menuitem', { name: 'Copy coordinates' }))
  expect(writeText).toHaveBeenCalledWith('12.346, 7.500 mm')
  expect(screen.queryByRole('menu')).toBeNull()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })
  fireEvent.contextMenu(root, { clientX: sx, clientY: sy })
  expect(() => fireEvent.click(screen.getByRole('menuitem', { name: 'Copy coordinates' }))).not.toThrow()
})

test('context menu Isolate net selects and isolates; Zoom to net frames it', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('SIG'))
  hitStub.netBox.mockImplementation((n: string) => (n === 'SIG' ? { x0: 40, y0: 10, x1: 50, y1: 20 } : null))
  fireEvent.contextMenu(root, { clientX: 200, clientY: 150 })
  fireEvent.click(screen.getByRole('menuitem', { name: 'Isolate net' }))
  expect(store.getState().selection).toMatchObject({ nets: ['SIG'], isolate: true })
  fireEvent.contextMenu(root, { clientX: 200, clientY: 150 })
  fireEvent.click(screen.getByRole('menuitem', { name: 'Zoom to net' }))
  const [cx, cy] = worldToScreen(cam(), W, H, 45, 15)
  expect(cx).toBeCloseTo(34 + (W - 34) / 2, 6)
  expect(cy).toBeCloseTo(18 + (H - 18) / 2, 6)
})

// ---- renderer feed ---------------------------------------------------------------------------------------------------

const id = (net: string) => NETS.indexOf(net) + 1

test('net state: selected nets highlight, the others dim; isolate hides them; uploads only on change', async () => {
  mount()
  await frame()
  const n0 = stub.netStates.length
  act(() => store.getState().select('net', 'VDD'))
  let s = stub.netStates.at(-1)!
  expect(s[id('VDD')]).toBe(NET_HIGHLIGHT)
  expect(s[id('GND')]).toBe(NET_DIM)
  act(() => store.getState().setIsolate(true))
  s = stub.netStates.at(-1)!
  expect(s[id('GND')]).toBe(NET_HIDDEN)
  act(() => store.getState().setView({ dimUnselected: false }))
  act(() => store.getState().setIsolate(false))
  s = stub.netStates.at(-1)!
  expect(s[id('GND')]).toBe(NET_NORMAL)
  expect(s[id('VDD')]).toBe(NET_HIGHLIGHT)
  const n1 = stub.netStates.length
  expect(n1 - n0).toBe(4)
  act(() => { store.getState().setHint('x'); store.getState().setCursor({ x: 1, y: 1, layer: 'F.Cu' }) })
  expect(stub.netStates.length).toBe(n1)
})

test('trace colour by class uploads per-net class colours keyed on engine class names', () => {
  mount()
  expect(stub.netColors.at(-1)).toBeNull()
  act(() => store.getState().setView({ traceColour: 'class' }))
  const c = stub.netColors.at(-1)!
  const rgb = (net: string) => Array.from(c.slice(id(net) * 4, id(net) * 4 + 4))
  expect(rgb('VDD')).toEqual([0xE3, 0xB3, 0x41, 255]) // power
  expect(rgb('DDR_DQ0')).toEqual([0x6C, 0xB6, 0xFF, 255]) // high_speed
  expect(rgb('SIG')).toEqual([0xAE, 0xB5, 0xBF, 255]) // low_speed
  act(() => store.getState().setView({ traceColour: 'layer' }))
  expect(stub.netColors.at(-1)).toBeNull()
})

test('layer visibility and the active layer reach the renderer', () => {
  mount()
  expect(stub.active).toBe('In2.Cu')
  act(() => store.getState().setView({ visible: { ...store.getState().view.visible, 'B.Cu': false } }))
  expect(stub.styles['B.Cu'].visible).toBe(false)
  expect(stub.styles['F.Cu'].visible).toBe(true)
})

test('Voltage drop draws the active layer map at 0.85; Current density swaps the map; legend shows units', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  const h = stub.heat.at(-1)!
  expect(h.layer).toBe('In2.Cu')
  expect(h.opacity).toBe(0.85)
  expect(Array.from(h.t)).toEqual([0, 1])
  expect(screen.getByText('Drop [mV]')).toBeTruthy()
  expect(screen.getByText('percentile')).toBeTruthy()
  expect(screen.queryByText('STALE')).toBeNull()
  act(() => store.getState().setView({ overlay: 'j' }))
  expect(stub.heat.at(-1)!.t).not.toBe(h.t)
  expect(screen.getByText('|J| [A/mm]')).toBeTruthy()
  act(() => store.getState().setView({ overlay: 'none' }))
  expect(stub.heat.at(-1)!.layer).toBeNull()
  expect(screen.queryByText('|J| [A/mm]')).toBeNull()
})

test('traces over the heatmap: every other layer goes above it, back to front; none when the flag is off', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  expect(stub.overlay.at(-1)).toEqual(['B.Cu', 'In1.Cu', 'F.Cu']) // the active In2.Cu stays under the map
  act(() => store.getState().setView({ tracesOverHeat: false }))
  expect(stub.overlay.at(-1)).toEqual([])
  act(() => store.getState().setView({ tracesOverHeat: true, activeLayer: 'F.Cu' }))
  expect(stub.overlay.at(-1)).toEqual(['B.Cu', 'In2.Cu', 'In1.Cu'])
})

// ---- hits in draw order with traces over the heatmap (fix round 1) ------------------------------------------------

/** DDR_DQ0 on F.Cu across the In2.Cu VDD plane (y = 20, x 10..40), solved; hits go through the real HitIndex. */
async function ddrOverPlane() {
  const g = store.getState().geometry
  store.setState({ geometry: { ...g, 'F.Cu': { ...g['F.Cu'], tracks: [{ net: 'DDR_DQ0', start: [10, 20], end: [40, 20], width: 0.5, uuid: '' }] } } })
  await store.getState().runDc()
  const { HitIndex } = await vi.importActual<typeof import('./hit')>('./hit')
  const idx = new HitIndex(store.getState().geometry, board.footprints as Footprint[])
  hitStub.hit.mockImplementation((l, x, y, t, o) => idx.hit(l, x, y, t, o))
}

test('with traces over the heatmap a click on an F.Cu track over the plane selects its net, a double-click its bus', async () => {
  await ddrOverPlane()
  const { root } = mount()
  act(() => store.getState().setView({ overlay: 'drop' })) // the active layer is the In2.Cu plane
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  click(root, sx, sy)
  expect(store.getState().selection).toMatchObject({ nets: ['DDR_DQ0'], zones: [] })
  fireEvent.doubleClick(root, { clientX: sx, clientY: sy })
  expect(store.getState().selection.nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  // beside the track: the plane
  const [px, py] = worldToScreen(cam(), W, H, 25, 30)
  click(root, px, py)
  expect(store.getState().selection).toMatchObject({ nets: [], zones: ['In2.Cu#0'] })
})

test('with traces over the heatmap off, or no heatmap, the same click selects the plane', async () => {
  await ddrOverPlane()
  const { root } = mount()
  act(() => store.getState().setView({ overlay: 'drop', tracesOverHeat: false }))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  click(root, sx, sy)
  expect(store.getState().selection).toMatchObject({ nets: [], zones: ['In2.Cu#0'] })
  act(() => store.getState().setView({ overlay: 'none', tracesOverHeat: true }))
  click(root, sx, sy)
  expect(store.getState().selection).toMatchObject({ nets: [], zones: ['In2.Cu#0'] })
  // a hidden F.Cu is not drawn over the map, so it is not hit either
  act(() => store.getState().setView({ overlay: 'drop', visible: { ...store.getState().view.visible, 'F.Cu': false } }))
  click(root, sx, sy)
  expect(store.getState().selection).toMatchObject({ nets: [], zones: ['In2.Cu#0'] })
})

test('hovering a trace over the heatmap: the tooltip names it and its layer, with the plane value labelled by the plane layer', async () => {
  await ddrOverPlane()
  const { root } = mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  fireEvent.pointerMove(root, { clientX: sx, clientY: sy, pointerId: 1 })
  const tip = screen.getByRole('tooltip')
  expect(tip.textContent).toContain('DDR_DQ0')
  expect(tip.textContent).toContain('Track · L1 F.Cu · High-speed')
  expect(tip.textContent).toContain('L3 In2.Cu · 12.34 mV drop · |J| 0.42 A/mm')
  // the cursor readout follows the same hit: the net under the pointer and its layer; the map value stays the plane's
  expect(store.getState().cursor).toMatchObject({ layer: 'In2.Cu', net: 'DDR_DQ0', netLayer: 'F.Cu' })
  // over the plane itself: unchanged
  const [px, py] = worldToScreen(cam(), W, H, 25, 30)
  fireEvent.pointerMove(root, { clientX: px, clientY: py, pointerId: 1 })
  expect(screen.getByRole('tooltip').textContent).toContain('Zone · L3 In2.Cu · Power12.34 mV drop')
  expect(store.getState().cursor).toEqual({ x: expect.any(Number), y: expect.any(Number), layer: 'In2.Cu', net: 'VDD' })
})

test('threshold contour: the drop map passes its values and the budget in mV (R39); the legend marks it through its scale', async () => {
  client.on('dc.result', { ...dcWire, budget_v: 0.015 }) // 15 mV, inside the In2.Cu map (12.34 .. 20 mV)
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop', scale: 'linear' }))
  // the line follows the drop values themselves, so it sits where the cursor readout crosses the budget on any scale
  const c = stub.heat.at(-1)!.contour!
  expect(c.level).toBeCloseTo(15, 9)
  expect(c.values).toBe(store.getState().dc.result!.drop[1])
  expect(screen.getByTestId('legend-mark').textContent).toBe('15 mV budget')
  act(() => store.getState().setView({ scale: 'percentile' }))
  expect(stub.heat.at(-1)!.contour).toEqual(c)
  act(() => store.getState().setView({ contour: false }))
  expect(stub.heat.at(-1)!.contour).toBeNull()
  expect(screen.queryByTestId('legend-mark')).toBeNull()
  act(() => store.getState().setView({ contour: true, overlay: 'j' })) // current density: no budget to draw
  expect(stub.heat.at(-1)!.contour).toBeNull()
  expect(screen.queryByTestId('legend-mark')).toBeNull()
})

test('threshold contour with the GND return in the budget: the map is the rail drop alone and its mark says so (R9)', async () => {
  client.on('dc.result', { ...dcWire, budget_v: 0.015, budget_mode: 'rail+return', load_total_v: {} })
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop', scale: 'linear' }))
  expect(stub.heat.at(-1)!.contour!.level).toBeCloseTo(15, 9)
  expect(screen.getByTestId('legend-mark').textContent).toBe('15 mV budget (rail)')
})

test('threshold contour: a budget outside the map draws no contour and no legend mark', async () => {
  await store.getState().runDc() // 30 mV budget over a 12.34 .. 20 mV map
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  expect(stub.heat.at(-1)!.contour).toBeNull()
  expect(screen.queryByTestId('legend-mark')).toBeNull()
})

test('a colormap change keeps the same t array (LUT-only upload)', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  const t = stub.heat.at(-1)!.t
  act(() => store.getState().setView({ colormap: 'viridis' }))
  expect(stub.heat.at(-1)!.t).toBe(t)
  act(() => store.getState().setView({ scale: 'linear' }))
  expect(stub.heat.at(-1)!.t).not.toBe(t)
})

test('no map on the active layer: no heatmap and the hint names the layer', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop', activeLayer: 'In1.Cu' }))
  expect(stub.heat.at(-1)!.layer).toBeNull()
  expect(screen.getByText('No result on In1.Cu')).toBeTruthy()
})

test('a stale result shows the STALE pill on the legend', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  act(() => store.getState().markBoardChanged())
  expect(screen.getByText('STALE')).toBeTruthy()
  expect(stub.heat.at(-1)!.layer).toBe('In2.Cu')
})

test('a result is never drawn on newer geometry (engine restart re-reads the board)', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  expect(stub.heat.at(-1)!.layer).toBe('In2.Cu')
  const next = new FakeClient()
  next.on('board.open', board)
  next.on('board.geometry', (p: { layer: string }) => geom(p.layer))
  next.on('nets.classify', [])
  await act(async () => { await store.getState().restartEngine(next.asClient()) })
  expect(store.getState().dc.result).toBeDefined()
  expect(stub.heat.at(-1)!.layer).toBeNull()
  expect(screen.getByText(/earlier load of the board/)).toBeTruthy()
})

test('meshes rebuild only on new geometry; frames render only when something changed', async () => {
  mount()
  await frame()
  expect(stub.setLayersCalls).toBe(1)
  const r0 = stub.renders
  act(() => { store.getState().setHint('unrelated'); store.getState().setLayout({ ...store.getState().layout, dockPx: 200 }) })
  await frame()
  expect(stub.renders).toBe(r0)
  expect(stub.setLayersCalls).toBe(1)
  act(() => store.getState().setCamera({ ...cam(), cx: cam().cx + 1 }))
  await frame()
  expect(stub.renders).toBe(r0 + 1)
  act(() => store.setState({ geometry: { ...store.getState().geometry } }))
  await frame()
  expect(stub.setLayersCalls).toBe(2)
})

test('an untouched fitted view stays fitted when the legend appears; a moved view stays put', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  expect(cam().zoom).toBeCloseTo(fit({ x0: 0, y0: 0, x1: 100, y1: 40 }, W - 34 - 92, H - 18).zoom, 9)
  expect(screen.getByText('100 %')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  const moved = cam()
  act(() => store.getState().setView({ overlay: 'none' }))
  expect(cam()).toBe(moved)
})

test('zoom control: + and - about the centre, fit; percent is relative to fit', () => {
  mount()
  expect(screen.getByText('100 %')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  expect(screen.getByText('150 %')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom out' }))
  expect(screen.getByText('100 %')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  fireEvent.click(screen.getByRole('button', { name: 'Zoom to fit' }))
  expect(screen.getByText('100 %')).toBeTruthy()
})

test('the navigator appears when zoomed in and a click recentres the view there', () => {
  mount()
  expect(screen.queryByRole('img', { name: /Navigator/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  const nav = screen.getByRole('img', { name: /Navigator/ })
  // the navigator maps the board box plus 2 mm on each side onto its width
  const w = Number(nav.getAttribute('width')), h = Number(nav.getAttribute('height'))
  fireEvent.click(nav, { clientX: w / 2, clientY: h / 2 })
  // the clicked board point (50, 20) moves to the centre of the area right of and below the rulers
  const [sx, sy] = worldToScreen(cam(), W, H, 50, 20)
  expect(sx).toBeCloseTo(34 + (W - 34) / 2, 6)
  expect(sy).toBeCloseTo(18 + (H - 18) / 2, 6)
})

test('rulers: 18 px top and 34 px left, labelled in mm with a cursor mark', () => {
  const { root } = mount()
  const top = screen.getByTestId('ruler-top'), left = screen.getByTestId('ruler-left')
  expect(top.getAttribute('height')).toBe('18')
  expect(left.getAttribute('width')).toBe('34')
  expect(within(top).getByText('50')).toBeTruthy()
  expect(within(left).getByText('20')).toBeTruthy()
  fireEvent.pointerMove(root, { clientX: 300, clientY: 200, pointerId: 1 })
  expect(screen.getByTestId('ruler-top-mark')).toBeTruthy()
  expect(screen.getByTestId('ruler-left-mark')).toBeTruthy()
})

// ---- fix round 1 (R20): provenance, hidden layers, shift double-click ---------------------------------------------

function hover(root: Element, x: number, y: number) {
  fireEvent.pointerMove(root, { clientX: x, clientY: y, pointerId: 1 })
}
async function probeAt(root: Element, x: number, y: number) {
  fireEvent.keyDown(root, { key: 'p' })
  const [sx, sy] = worldToScreen(cam(), W, H, x, y)
  click(root, sx, sy)
}

test('probe and tooltip values carry STALE when results are stale', async () => {
  await store.getState().runDc()
  const { root } = mount()
  await probeAt(root, 25, 20)
  expect(within(screen.getByTestId('probes')).queryByText('STALE')).toBeNull()
  act(() => store.getState().markBoardChanged())
  // overlay is 'none': no legend, so the tags must sit on the numbers themselves
  expect(store.getState().view.overlay).toBe('none')
  expect(screen.queryByTestId('legend')).toBeNull()
  expect(within(screen.getByTestId('probes')).getByText('STALE')).toBeTruthy()
  fireEvent.keyDown(root, { key: 's' })
  hitStub.hit.mockReturnValue(track('VDD'))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  hover(root, sx, sy)
  expect(within(screen.getByRole('tooltip')).getByText('STALE')).toBeTruthy()
})

test('tooltip shows NOT CONVERGED for an unconverged result', async () => {
  client.on('dc.result', { ...dcWire, converged: false })
  await store.getState().runDc()
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('VDD'))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  hover(root, sx, sy)
  expect(within(screen.getByRole('tooltip')).getByText('NOT CONVERGED')).toBeTruthy()
  expect(within(screen.getByRole('tooltip')).queryByText('STALE')).toBeNull()
})

test('an unvalidated warning tags the tooltip UNVALIDATED', async () => {
  client.on('dc.result', { ...dcWire, warnings: [{ text: 'x', severity: 'unvalidated' }] })
  await store.getState().runDc()
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('VDD'))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  hover(root, sx, sy)
  expect(within(screen.getByRole('tooltip')).getByText('UNVALIDATED')).toBeTruthy()
})

test('a hidden active layer is not hit', () => {
  const { root } = mount()
  hitStub.hit.mockReturnValue(track('SIG'))
  click(root, 300, 200)
  expect(store.getState().selection.nets).toEqual(['SIG'])
  act(() => { store.getState().clearSelection(); store.getState().setView({ visible: { ...store.getState().view.visible, 'In2.Cu': false } }) })
  hover(root, 300, 200)
  expect(screen.queryByRole('tooltip')).toBeNull()
  click(root, 300, 200)
  expect(store.getState().selection.nets).toEqual([])
})

test('clicking a part selects it while the plane layer is active', () => {
  const { root } = mount()
  // like the real index: a part hits when its side is listed, otherwise the pour underneath does
  hitStub.hit.mockImplementation((_l: string, _x: number, _y: number, _t: number, o?: { partSides?: string[] }) =>
    o?.partSides?.includes('F.Cu') ? { kind: 'part', ref: 'U1' } : { kind: 'zone', id: 'In2.Cu#0', net: 'GND', layer: 'In2.Cu' })
  expect(store.getState().view.activeLayer).toBe('In2.Cu')
  click(root, 300, 200)
  expect(store.getState().selection.parts).toContain('U1')
  act(() => { store.getState().clearSelection(); store.getState().setView({ visible: { ...store.getState().view.visible, 'F.Cu': false } }) })
  click(root, 300, 200)
  expect(store.getState().selection.parts).toEqual([])
})

test('Shift double-click adds the whole bus without toggling', () => {
  const { root } = mount()
  // a net outside a bus, already selected: the two clicks and the dblclick must leave it selected
  act(() => store.getState().select('net', 'SIG'))
  hitStub.hit.mockReturnValue(track('SIG'))
  click(root, 300, 200, { shiftKey: true })
  click(root, 300, 200, { shiftKey: true })
  fireEvent.doubleClick(root, { clientX: 300, clientY: 200, shiftKey: true })
  expect(store.getState().selection.nets).toEqual(['SIG'])
  // a bus: partly selected first
  act(() => store.getState().select('net', 'DDR_DQ0'))
  hitStub.hit.mockReturnValue(track('DDR_DQ1'))
  click(root, 300, 200, { shiftKey: true })
  click(root, 300, 200, { shiftKey: true })
  fireEvent.doubleClick(root, { clientX: 300, clientY: 200, shiftKey: true })
  expect([...store.getState().selection.nets].sort()).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  // plain double-click replaces
  fireEvent.doubleClick(root, { clientX: 300, clientY: 200 })
  expect([...store.getState().selection.nets].sort()).toEqual(['DDR_DQ0', 'DDR_DQ1'])
})

test('under Isolate the hidden nets take no click or tooltip: the hit test skips what the view hides (I9)', () => {
  const { root } = mount()
  act(() => { store.getState().select('net', 'SIG'); store.getState().setIsolate(true) })
  // the hit index honours `hidden`: here a hidden GND track lies over visible SIG copper
  hitStub.hit.mockImplementation((_l, _x, _y, _t, o) => (o?.hidden?.('GND') ? track('SIG') : track('GND')))
  click(root, 300, 200)
  expect(store.getState().selection).toMatchObject({ nets: ['SIG'], isolate: true }) // the click did not swap the isolated net
  const opts = hitStub.hit.mock.calls.at(-1)![4]!
  expect(['GND', 'VDD', 'DDR_DQ0', 'DDR_DQ1'].every((n) => opts.hidden!(n))).toBe(true)
  expect(opts.hidden!('SIG')).toBe(false)
  act(() => store.getState().setIsolate(false))
  click(root, 300, 200)
  expect(hitStub.hit.mock.calls.at(-1)![4]!.hidden!('GND')).toBe(false) // dimmed nets stay hittable
})

test('a heat map drawn downsampled (longer than the GPU texture limit) says so on the board, with the readouts exact (I13)', async () => {
  stub.downsample = 3
  mount()
  expect(screen.queryByRole('note', { name: 'Heat map resolution' })).toBeNull() // no map yet
  await act(async () => { await store.getState().runDc() })
  act(() => store.getState().setView({ overlay: 'drop', activeLayer: 'In2.Cu' }))
  const note = await screen.findByRole('note', { name: 'Heat map resolution' })
  expect(note.textContent).toBe('Map drawn at 1/3 resolution (GPU texture limit) · readouts use the full map')
})

// ---- Region tool (Task 13) -------------------------------------------------------------------------------------------

function drag(el: Element, a: [number, number], b: [number, number]) {
  fireEvent.pointerDown(el, { clientX: a[0], clientY: a[1], button: 0, pointerId: 1 })
  fireEvent.pointerMove(el, { clientX: b[0], clientY: b[1], button: 0, pointerId: 1 })
  fireEvent.pointerUp(el, { clientX: b[0], clientY: b[1], button: 0, pointerId: 1 })
}

test('R selects the Region tool; its hint matches the 3D tab wording', () => {
  const { root } = mount()
  fireEvent.keyDown(root, { key: 'r' })
  expect(store.getState().tool).toBe('region')
  expect(store.getState().hint).toMatch(/box/i)
})

test('region: a drag draws a box in board mm (normalised, any direction); Open in 3D sets the region and the tab', () => {
  const { root } = mount()
  store.getState().setTool('region')
  const c0 = cam()
  const [ax, ay] = worldToScreen(c0, W, H, 30, 25), [bx, by] = worldToScreen(c0, W, H, 10, 12)
  drag(root, [ax, ay], [bx, by]) // right-bottom to left-top
  expect(cam()).toEqual(c0) // a region drag never pans
  expect(screen.getByTestId('region-box')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Open in 3D' }))
  const r = store.getState().view3d.region!
  expect(r.x0).toBeCloseTo(10, 6); expect(r.y0).toBeCloseTo(12, 6); expect(r.x1).toBeCloseTo(30, 6); expect(r.y1).toBeCloseTo(25, 6)
  expect(store.getState().tab).toBe('view3d')
})

test('region: a click without a drag does nothing; Esc cancels the box', () => {
  const { root } = mount()
  store.getState().setTool('region')
  click(root, 300, 200)
  expect(screen.queryByTestId('region-box')).toBeNull()
  expect(store.getState().view3d.region).toBeNull()
  drag(root, [300, 200], [400, 300])
  expect(screen.getByTestId('region-box')).toBeTruthy()
  fireEvent.keyDown(root, { key: 'Escape' })
  expect(screen.queryByTestId('region-box')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Open in 3D' })).toBeNull()
  expect(store.getState().view3d.region).toBeNull()
})

test('region: a cancelled pointer (pointercancel) mid-drag leaves no box', () => {
  const { root } = mount()
  store.getState().setTool('region')
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerMove(root, { clientX: 400, clientY: 300, button: 0, pointerId: 1 })
  expect(screen.getByTestId('region-box')).toBeTruthy()
  fireEvent.pointerCancel(root, { clientX: 400, clientY: 300, button: 0, pointerId: 1 })
  expect(screen.queryByTestId('region-box')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Open in 3D' })).toBeNull()
})

test('region: Esc during a drag ends it: the next pointer move draws no box', () => {
  const { root } = mount()
  store.getState().setTool('region')
  fireEvent.pointerDown(root, { clientX: 300, clientY: 200, button: 0, pointerId: 1 })
  fireEvent.pointerMove(root, { clientX: 400, clientY: 300, button: 0, pointerId: 1 })
  fireEvent.keyDown(root, { key: 'Escape' })
  expect(screen.queryByTestId('region-box')).toBeNull()
  fireEvent.pointerMove(root, { clientX: 450, clientY: 350, button: 0, pointerId: 1 })
  expect(screen.queryByTestId('region-box')).toBeNull()
  fireEvent.pointerUp(root, { clientX: 450, clientY: 350, button: 0, pointerId: 1 })
  expect(screen.queryByTestId('region-box')).toBeNull()
})

test('region: a zero-area drag (a horizontal line) draws nothing', () => {
  const { root } = mount()
  store.getState().setTool('region')
  drag(root, [300, 200], [400, 200])
  expect(screen.queryByTestId('region-box')).toBeNull()
})

test('context menu "3D view of selection": the selection bounds plus 2 mm', () => {
  const { root } = mount()
  hitStub.netBox.mockReturnValue({ x0: 10, y0: 10, x1: 20, y1: 15 })
  store.getState().select('net', 'VDD')
  fireEvent.contextMenu(root, { clientX: 200, clientY: 150 })
  fireEvent.click(screen.getByRole('menuitem', { name: '3D view of selection' }))
  expect(store.getState().view3d.region).toEqual({ x0: 8, y0: 8, x1: 22, y1: 17 })
  expect(store.getState().tab).toBe('view3d')
})

test('context menu "3D view of selection" is disabled with nothing selected', () => {
  const { root } = mount()
  fireEvent.contextMenu(root, { clientX: 200, clientY: 150 })
  expect((screen.getByRole('menuitem', { name: '3D view of selection' }) as HTMLButtonElement).disabled).toBe(true)
})

// ---- Task 13 fix round 1: LIVE and STALE on every surface -------------------------------------------------------------

const LIVE_PROV = { sha256: 'a'.repeat(64), snapshotPath: '/s/x.kicad_pcb.zst', stale: false }
const setLive = (stale: boolean) => act(() => store.setState((s) => ({ dc: { ...s.dc, live: { ...LIVE_PROV, stale } } })))

test('the legend shows LIVE for a live result and STALE (not LIVE) once the live board is stale', async () => {
  await store.getState().runDc()
  mount()
  act(() => store.getState().setView({ overlay: 'drop' }))
  setLive(false)
  expect(within(screen.getByTestId('legend')).getByText('LIVE')).toBeTruthy()
  setLive(true)
  expect(within(screen.getByTestId('legend')).getByText('STALE')).toBeTruthy()
  expect(within(screen.getByTestId('legend')).queryByText('LIVE')).toBeNull()
})

test('probe labels and the hover readout show LIVE, and STALE when the live board is stale', async () => {
  await store.getState().runDc()
  setLive(false)
  const { root } = mount()
  await probeAt(root, 25, 20)
  expect(within(screen.getByTestId('probes')).getByText('LIVE')).toBeTruthy()
  fireEvent.keyDown(root, { key: 's' })
  hitStub.hit.mockReturnValue(track('VDD'))
  const [sx, sy] = worldToScreen(cam(), W, H, 25, 20)
  hover(root, sx, sy)
  expect(within(screen.getByRole('tooltip')).getByText('LIVE')).toBeTruthy()
  setLive(true)
  expect(within(screen.getByTestId('probes')).getByText('STALE')).toBeTruthy()
  expect(within(screen.getByTestId('probes')).queryByText('LIVE')).toBeNull()
  hover(root, sx + 1, sy)
  expect(within(screen.getByRole('tooltip')).getByText('STALE')).toBeTruthy()
})
