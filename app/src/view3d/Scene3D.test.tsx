import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import { EngineError } from '../engine/rpc'
import { fakeDcResult, fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import type { Platform } from '../platform/platform'
import type { Rail } from '../engine/types'
import View3dTab from './Scene3D'
import { Layers3D } from './Layers3D'

// ---- three's WebGL renderer mocked: jsdom has no WebGL ----------------------------------------------------------------

const gl = vi.hoisted(() => ({ fail: null as string | null, renderers: [] as { renders: number; disposed: boolean; canvas: HTMLCanvasElement; size: number[]; calls: string[] }[] }))
vi.mock('three', async (importOriginal) => {
  const m = await importOriginal<typeof import('three')>()
  class WebGLRenderer {
    renders = 0; disposed = false; size = [0, 0]; calls: string[] = []; canvas: HTMLCanvasElement; domElement: HTMLCanvasElement
    constructor(p: { canvas: HTMLCanvasElement }) {
      if (gl.fail) throw new Error(gl.fail)
      this.canvas = p.canvas; this.domElement = p.canvas
      gl.renderers.push(this)
    }
    setPixelRatio() {}
    setSize(w: number, h: number) { this.size = [w, h] }
    setClearColor() {}
    render() { this.renders++ }
    forceContextLoss() { this.calls.push('forceContextLoss') }
    dispose() { this.disposed = true; this.calls.push('dispose') }
  }
  return { ...m, WebGLRenderer }
})

const saved: Record<string, PropertyDescriptor | undefined> = {}
const ctx2d = { calls: [] as string[], texts: [] as string[] }
beforeAll(() => {
  for (const k of ['clientWidth', 'clientHeight']) saved[k] = Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 500 })
  saved.ctx = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
    configurable: true,
    value: (kind: string) => kind !== '2d' ? null : new Proxy({} as Record<string, unknown>, {
      get(t, p: string) {
        if (p in t) return t[p]
        if (p === 'measureText') return () => ({ width: 40 })
        if (p === 'createLinearGradient') return () => ({ addColorStop() {} })
        return (...a: unknown[]) => { ctx2d.calls.push(p); if (p === 'fillText') ctx2d.texts.push(String(a[0])) }
      },
      set(t, p: string, v) { t[p] = v; return true },
    }),
  })
  saved.toBlob = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'toBlob')
  Object.defineProperty(HTMLCanvasElement.prototype, 'toBlob', {
    configurable: true, value(cb: (b: Blob | null) => void, type?: string) { cb(new Blob([new Uint8Array([137, 80, 78, 71])], { type })) },
  })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})
afterAll(() => {
  for (const k of ['clientWidth', 'clientHeight', 'ctx', 'toBlob']) {
    const d = saved[k]
    const owner = k === 'ctx' || k === 'toBlob' ? HTMLCanvasElement.prototype : HTMLElement.prototype
    if (d) Object.defineProperty(owner, k === 'ctx' ? 'getContext' : k, d)
  }
  vi.unstubAllGlobals()
})

// ---- fixture ---------------------------------------------------------------------------------------------------------

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const board = { board_id: 'b1', layers: LAYERS, nets: ['GND', 'VDD', 'VCC'], warnings: [], outline_mm: sq(0, 0, 10, 10), stackup: [], footprints: [] }
const rail: Rail = { ...FAKE_RAIL, ref_net: 'GND' }
const noSinks: Rail = { net: 'VCC', voltage: 3.3, source: { ref: '' }, sinks: [] }

let client: FakeClient
let store: AppStore
let savePng: ReturnType<typeof vi.fn<(png: Blob, name: string) => Promise<string | null>>>
function setup(rails: Rail[] = [rail]) {
  client = new FakeClient()
  client.on('project.open', (p: { path: string }) => ({ path: p.path, board_path: '/p/demo.kicad_pcb', board, rails, overrides: {} }))
  client.on('board.open', board)
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  client.on('nets.classify', [])
  client.on('dc.run', (_p: unknown, n: number) => ({ job_id: `j${n}` }))
  client.on('dc.result', fakeDcResult())
  savePng = vi.fn(async (_png: Blob, _name: string): Promise<string | null> => '/tmp/view.png')
  const platform: Platform = {
    openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
    savePng,
  }
  store = createAppStore(client.asClient(), platform)
}
const mount = () => render(<StoreProvider store={store}><View3dTab /></StoreProvider>)
type Cam = { target: number[]; dist: number; az: number; el: number }
const dev = () => (window as unknown as { __emsolver3d: {
  frames: number; builds: number; flashing: boolean; idle: () => boolean; camera: () => Cam; screenOf: (x: number, y: number, d: number) => [number, number]
} }).__emsolver3d
const open = async () => { await act(async () => { await store.getState().openProject('/p/demo.project.toml') }) }
const ready = () => waitFor(() => expect(store.getState().view3d.status).toBe('ready'))

beforeEach(() => { gl.fail = null; gl.renderers.length = 0; ctx2d.calls.length = 0; ctx2d.texts.length = 0; setup() })

// ---- states ----------------------------------------------------------------------------------------------------------

test('without a board the tab says so', () => {
  mount()
  expect(screen.getByText('No board loaded')).toBeTruthy()
})

test('WebGL unavailable: a message, no renderer, no crash', async () => {
  gl.fail = 'Error creating WebGL context.'
  await open()
  mount()
  expect(await screen.findByText(/3D view needs WebGL/)).toBeTruthy()
})

test('before a DC run: the geometry draws uncoloured with "Run DC to see current" and a Run DC button', async () => {
  await open()
  mount()
  await ready() // the tab loads its scene when shown
  expect(client.count('view3d.scene')).toBe(1)
  expect(client.last('view3d.scene').params).not.toHaveProperty('dc_job_id')
  const note = await screen.findByRole('status', { name: '3D view status' })
  expect(note.textContent).toContain('Run DC to see current')
  await waitFor(() => expect(gl.renderers[0].renders).toBeGreaterThan(0))
  expect(screen.queryByTestId('legend')).toBeNull()
  fireEvent.click(within(note).getByRole('button', { name: 'Run DC' }))
  await waitFor(() => expect(client.count('dc.run')).toBe(1))
  // the run reloads the scene with its job: coloured, the legend shows, the note goes
  await waitFor(() => expect(client.last('view3d.scene').params.dc_job_id).toBe('j1'))
  await waitFor(() => expect(screen.getByTestId('legend')).toBeTruthy())
  expect(screen.queryByText(/Run DC to see current/)).toBeNull()
  expect(screen.getByLabelText('Via current legend').textContent).toMatch(/50 %.*80 %.*100 %/)
})

test('a solved scene: top-5 via labels and dielectric gap labels', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(screen.getByText('via 2: 2 A (143 %)')).toBeTruthy())
  expect(screen.getByText('via 0: 1.2 A (67 %)')).toBeTruthy()
  expect(screen.getByText('0.2 mm (FR-4)')).toBeTruthy()
  expect(screen.getByText('1.065 mm (FR-4 / core)')).toBeTruthy()
})

test('stale currents: greyed with "re-run to update", geometry still drawn', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) }) // the DC result becomes stale
  await waitFor(() => expect(store.getState().view3d.stale).toBe(true))
  const note = await screen.findByRole('status', { name: '3D view status' })
  expect(note.textContent).toContain('re-run to update')
  expect(screen.queryByTestId('legend')).toBeNull() // currents greyed: no colour scale
  expect(dev().flashing).toBe(false)
})

test('an engine error shows its message; 1006 (too large) points to the Region tool', async () => {
  client.fail('view3d.scene', 1006, 'scene is 31.20 MB, over the 25 MB limit: pick a smaller region')
  await open()
  mount()
  await waitFor(() => expect(store.getState().view3d.status).toBe('error'))
  const note = await screen.findByRole('status', { name: '3D view status' })
  expect(note.textContent).toContain('over the 25 MB limit')
  expect(note.textContent).toContain('Region tool')
})

test('an evicted DC job (1004): geometry kept, "run DC again"', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  client.on('view3d.scene', (p: { dc_job_id?: string }) => {
    if (p.dc_job_id) throw new EngineError(1004, 'result gone')
    return fakeScene({ board_id: 'b1', rail })
  })
  mount()
  await ready()
  const note = await screen.findByRole('status', { name: '3D view status' })
  expect(note.textContent).toMatch(/run DC again/i)
  expect(within(note).getByRole('button', { name: 'Run DC' })).toBeTruthy()
})

test('a region with no rail copper shows the empty reason', async () => {
  await open()
  act(() => { store.getState().setView3d({ region: { x0: 50, y0: 50, x1: 60, y1: 60 } }) })
  mount()
  await ready()
  expect((await screen.findByRole('status', { name: '3D view status' })).textContent).toContain('no VDD copper in the region')
})

// ---- toolbar ---------------------------------------------------------------------------------------------------------

test('toggles, Z slider and return mode update the store; all rails fetches the combined return', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  const bar = screen.getByRole('toolbar', { name: '3D view' })
  fireEvent.click(within(bar).getByRole('button', { name: 'Current' }))
  expect(store.getState().view3d.show.current).toBe(false)
  fireEvent.click(within(bar).getByRole('button', { name: 'Decap loops' }))
  expect(store.getState().view3d.show.loops).toBe(false)
  fireEvent.click(within(bar).getByRole('button', { name: 'Return' }))
  expect(store.getState().view3d.show.return).toBe(false)
  expect(within(bar).getByRole('button', { name: 'Current' }).getAttribute('aria-pressed')).toBe('false')
  const z = within(bar).getByRole('slider', { name: 'Z exaggeration' }) as HTMLInputElement
  expect([z.min, z.max]).toEqual(['1', '50'])
  fireEvent.change(z, { target: { value: '20' } })
  expect(z.value).toBe('20') // the slider follows at once; the store (and the rebuild) after the gesture
  await waitFor(() => expect(store.getState().view3d.zScale).toBe(20))
  fireEvent.change(within(bar).getByRole('combobox', { name: 'Return shown' }), { target: { value: 'all' } })
  expect(store.getState().view3d.returnMode).toBe('all')
  await waitFor(() => expect(client.count('dc.gnd_combined')).toBe(1))
  expect(client.last('dc.gnd_combined').params).toEqual({ board_id: 'b1', job_ids: ['j1'] })
  await waitFor(() => expect(store.getState().view3d.combined).not.toBeNull())
})

test('the rail picker lists the rails with a DC setup; the region switch keeps the stored box', async () => {
  setup([rail, { ...rail, net: 'VCC' }, noSinks])
  await open()
  act(() => { store.getState().openRegionIn3d({ x0: 1, y0: 1, x1: 4, y1: 3 }) })
  mount()
  await ready()
  const bar = screen.getByRole('toolbar', { name: '3D view' })
  const pick = within(bar).getByRole('combobox', { name: 'Rail' }) as HTMLSelectElement
  expect([...pick.options].map(o => o.value)).toEqual(['VDD', 'VCC'])
  fireEvent.change(pick, { target: { value: 'VCC' } })
  expect(store.getState().view3d.rail).toBe('VCC')
  const region = within(bar).getByRole('radiogroup', { name: 'Region' })
  fireEvent.click(within(region).getByRole('radio', { name: 'Whole rail' }))
  expect(store.getState().view3d.region).toBeNull()
  fireEvent.click(within(region).getByRole('radio', { name: /^Region/ }))
  expect(store.getState().view3d.region).toEqual({ x0: 1, y0: 1, x1: 4, y1: 3 })
})

test('Region is unavailable until a box was drawn', async () => {
  await open()
  mount()
  await ready()
  const r = within(screen.getByRole('radiogroup', { name: 'Region' })).getByRole('radio', { name: /^Region/ }) as HTMLButtonElement
  expect(r.disabled).toBe(true)
  expect(r.title).toMatch(/Region tool/)
})

// ---- layers panel ----------------------------------------------------------------------------------------------------

test('layers panel: a checkbox per drawn layer; peel from top / bottom step one layer at a time', async () => {
  await open()
  render(<StoreProvider store={store}><Layers3D /></StoreProvider>)
  await act(async () => { await store.getState().loadScene() })
  const panel = screen.getByRole('region', { name: 'Layers' })
  const boxes = within(panel).getAllByRole('checkbox') as HTMLInputElement[]
  expect(boxes.map(b => b.getAttribute('aria-label'))).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu'])
  expect(boxes.every(b => b.checked)).toBe(true)
  fireEvent.click(within(panel).getByRole('button', { name: 'Peel from top' }))
  expect(store.getState().view3d.peeled).toEqual(['F.Cu'])
  fireEvent.click(within(panel).getByRole('button', { name: 'Peel from top' }))
  expect(store.getState().view3d.peeled).toEqual(['F.Cu', 'In1.Cu'])
  fireEvent.click(within(panel).getByRole('button', { name: 'Peel from bottom' }))
  expect(store.getState().view3d.peeled).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu'])
  expect((within(panel).getByRole('button', { name: 'Peel from top' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(within(panel).getByRole('checkbox', { name: 'In1.Cu' }))
  expect(store.getState().view3d.peeled).toEqual(['F.Cu', 'In2.Cu'])
  fireEvent.click(within(panel).getByRole('button', { name: 'Show all' }))
  expect(store.getState().view3d.peeled).toEqual([])
})

// ---- camera, render loop, image ---------------------------------------------------------------------------------------

test('Save PNG composites the canvas and the legend and hands a PNG blob to the platform', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(screen.getByTestId('legend')).toBeTruthy())
  fireEvent.click(screen.getByRole('button', { name: 'Save PNG' }))
  await waitFor(() => expect(savePng).toHaveBeenCalledTimes(1))
  const [blob, name] = savePng.mock.calls[0] as [Blob, string]
  expect(blob).toBeInstanceOf(Blob); expect(blob.type).toBe('image/png')
  expect(name).toMatch(/^VDD.*\.png$/)
  expect(ctx2d.calls).toContain('drawImage') // the 3D canvas
  expect(ctx2d.calls).toContain('fillText') // the legend
})

test('renders on change only; a via over its limit pulses only while current colouring is on', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  expect(dev().flashing).toBe(true) // via 2 at 143 %
  act(() => { store.getState().setView3d({ show: { ...store.getState().view3d.show, current: false } }) })
  await waitFor(() => expect(dev().flashing).toBe(false))
  await waitFor(() => expect(dev().idle()).toBe(true)) // the rebuild's one frame drawn
  const before = gl.renderers[0].renders
  await new Promise(r => setTimeout(r, 120))
  expect(gl.renderers[0].renders).toBe(before) // idle: no frames
  fireEvent.click(screen.getByRole('button', { name: 'Top' }))
  await waitFor(() => expect(gl.renderers[0].renders).toBe(before + 1))
})

test('a lost WebGL context pauses drawing and the scene is rebuilt on restore; unmount disposes the renderer', async () => {
  await open()
  const { unmount } = mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBe(1))
  const canvas = gl.renderers[0].canvas
  act(() => { canvas.dispatchEvent(new Event('webglcontextlost', { cancelable: true })) })
  expect(await screen.findByText(/Restoring the 3D view/)).toBeTruthy()
  act(() => { canvas.dispatchEvent(new Event('webglcontextrestored')) })
  await waitFor(() => expect(dev().builds).toBe(2))
  expect(screen.queryByText(/Restoring the 3D view/)).toBeNull()
  unmount()
  expect(gl.renderers[0].disposed).toBe(true)
  expect(gl.renderers[0].calls).toEqual(['forceContextLoss', 'dispose']) // the GL context is given back at once
})

// ---- fix round 1 -------------------------------------------------------------------------------------------------------

test('the camera pose is kept per store across tab switches (unmount and mount)', async () => {
  await open()
  const first = mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBe(1))
  fireEvent.click(screen.getByRole('button', { name: 'Top' }))
  const top = dev().camera()
  expect(top.el).toBeGreaterThan(1.5)
  first.unmount()
  mount()
  await waitFor(() => expect(dev().builds).toBe(1))
  expect(dev().camera()).toMatchObject({ az: top.az, el: top.el, dist: top.dist, target: top.target })
})

test('label sizes are measured once per overlay change, not on every frame', async () => {
  let reads = 0
  const d = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth')
  Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get() { reads++; return 60 } })
  try {
    await open()
    await act(async () => { await store.getState().runDc() })
    mount()
    await ready()
    await waitFor(() => expect(screen.getByText('via 2: 2 A (143 %)')).toBeTruthy())
    await waitFor(() => expect(dev().frames).toBeGreaterThan(1))
    const after = reads, frames = dev().frames
    for (const name of ['Top', 'Front', 'Iso', 'Home']) fireEvent.click(screen.getByRole('button', { name }))
    await waitFor(() => expect(dev().frames).toBeGreaterThan(frames + 1))
    expect(reads).toBe(after)
  } finally {
    if (d) Object.defineProperty(HTMLElement.prototype, 'offsetWidth', d)
  }
})

test('a via over its limit flashes only while it is in view', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(dev().flashing).toBe(true))
  const app = screen.getByRole('application', { name: '3D view' })
  // zoom far in at the top-left corner, away from via 2 at (8, 8)
  for (let i = 0; i < 12; i++) fireEvent.wheel(app, { deltaY: -400, clientX: 0, clientY: 0 })
  await waitFor(() => expect(dev().flashing).toBe(false))
  fireEvent.click(screen.getByRole('button', { name: 'Iso' })) // the whole scene again
  await waitFor(() => expect(dev().flashing).toBe(true))
})

test('decap loops are labelled with their mounting inductance, on screen and in the saved image', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  const label = await screen.findByText('C1: 320 pH (not used in PDN)')
  expect(label.getAttribute('data-loop-label')).toBe('C1')
  fireEvent.click(screen.getByRole('button', { name: 'Save PNG' }))
  await waitFor(() => expect(savePng).toHaveBeenCalledTimes(1))
  expect(ctx2d.texts).toContain('C1: 320 pH (not used in PDN)')
  act(() => { store.getState().setView3d({ show: { ...store.getState().view3d.show, loops: false } }) })
  await waitFor(() => expect(screen.queryByText(/C1: 320 pH/)).toBeNull())
})

test('the legend caption says "rail and return on one scale" only while a return is coloured', async () => {
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(screen.getByTestId('legend').textContent).toContain('rail and return on one scale'))
  act(() => { store.getState().setView3d({ show: { ...store.getState().view3d.show, return: false } }) })
  await waitFor(() => expect(screen.getByTestId('legend').textContent).not.toContain('return'))
})

test('the Z slider rebuilds once per gesture: several steps, one store change', async () => {
  await open()
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBe(1))
  const z = within(screen.getByRole('toolbar', { name: '3D view' })).getByRole('slider', { name: 'Z exaggeration' }) as HTMLInputElement
  const seen: (number | null)[] = []
  const off = store.subscribe((s, p) => { if (s.view3d.zScale !== p.view3d.zScale) seen.push(s.view3d.zScale) })
  for (const v of ['10', '11', '12', '13', '14']) fireEvent.change(z, { target: { value: v } })
  fireEvent.pointerUp(z)
  await waitFor(() => expect(store.getState().view3d.zScale).toBe(14))
  await new Promise(r => setTimeout(r, 250))
  off()
  expect(seen).toEqual([14])
  await waitFor(() => expect(dev().builds).toBe(2))
})

// ---- result status: the validation and return rows ---------------------------------------------------------------------

const withStatus = (st: Partial<import('../engine/types').DcStatus>) => {
  client.on('view3d.scene', (p: Parameters<typeof fakeScene>[0]) => {
    const w = fakeScene(p)
    return w.dc_status ? { ...w, dc_status: { ...w.dc_status, ...st } } : w
  })
}
const status = () => screen.findByRole('note', { name: 'Result status' })

test('status: NOT CONVERGED and UNVALIDATED from dc_status, for the rail and the GND return row', async () => {
  const unval = [{ severity: 'unvalidated', code: 'X', message: 'outside the validated range' }]
  withStatus({ converged: false, warnings: unval as never, return: { converged: false, warnings: [] } })
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  const n = await status()
  const rows = [...n.children].map(r => r.textContent)
  expect(rows[0]).toMatch(/^DC VDD.*NOT CONVERGED.*UNVALIDATED/)
  expect(rows[1]).toMatch(/^GND return.*NOT CONVERGED/)
})

test('status: the return error text when the GND return was not solved', async () => {
  withStatus({ return: null, return_error: 'U1 has no GND pad: the return goes through a connector' })
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  expect((await status()).textContent).toContain('GND return not solved: U1 has no GND pad')
})

test('status: all rails names the included rails and the stale ones left out', async () => {
  const r2: Rail = { ...rail, net: 'VCC' }
  setup([rail, r2])
  client.on('dc.gnd_combined', (p: { job_ids: string[] }) => ({
    included: p.job_ids.map(j => (j === 'j1' ? 'VDD' : 'VCC')), skipped: [], load_rise_v: {}, grid: null, j_a_per_mm: [], rise_mv: [], ref_part: null, findings: [],
  }))
  await open()
  await act(async () => { await store.getState().runDc() })
  act(() => { store.getState().setActiveRail(1) })
  await act(async () => { await store.getState().runDc() })
  act(() => { store.getState().setActiveRail(0) })
  act(() => { store.getState().updateRail(1, { voltage: 2.5 }) }) // VCC stale
  mount()
  await ready()
  act(() => { store.getState().setView3d({ returnMode: 'all' }) })
  await waitFor(() => expect(store.getState().view3d.combined).not.toBeNull())
  await waitFor(() => expect(screen.getByRole('note', { name: 'Result status' }).textContent)
    .toContain('GND return of all rails: VDD · left out: VCC (stale: re-run)'))
})

test('status and via legend: all rails without combined via currents say the vias show this rail\'s own return', async () => {
  client.on('dc.gnd_combined', () => ({
    included: ['VDD'], skipped: [], load_rise_v: {}, grid: null, j_a_per_mm: [], rise_mv: [], ref_part: null, findings: [],
  }))
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  act(() => { store.getState().setView3d({ returnMode: 'all' }) })
  await waitFor(() => expect(store.getState().view3d.combined).not.toBeNull())
  await waitFor(() => expect(screen.getByRole('note', { name: 'Result status' }).textContent).toContain("vias: this rail's own return"))
  expect(screen.getByRole('note', { name: 'Via current legend' }).textContent).toContain("GND vias: this rail's own")
})

test('StrictMode (mount, unmount, mount): the second renderer gets a fresh canvas, not the one whose context was given back', async () => {
  const { StrictMode } = await import('react')
  await open()
  render(<StrictMode><StoreProvider store={store}><View3dTab /></StoreProvider></StrictMode>)
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  expect(gl.renderers.length).toBe(2)
  expect(gl.renderers[0].calls).toContain('forceContextLoss')
  expect(gl.renderers[1].canvas).not.toBe(gl.renderers[0].canvas)
  expect(gl.renderers[0].canvas.isConnected).toBe(false)
  expect(document.querySelectorAll('canvas[data-layer="view3d"]').length).toBe(1)
})

// ---- picking (Task 12) -----------------------------------------------------------------------------------------------

/** Board via 1 at (8, 8): the scene's `via 2` (R29 index by position). */
const withBoardVias = () => client.on('board.geometry', (p: { layer: string }) => ({
  layer: p.layer, nets: {}, tracks: [], pads: [], arcs: [], zones: [],
  vias: [{ net: 'GND', at: [2, 3], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] }, { net: 'VDD', at: [8, 8], d: 0.5, drill: 0.2, layers: ['F.Cu', 'In2.Cu'] }],
}))
/** Screen point of the middle of `via 2`'s first barrel. */
const via2 = () => {
  const seg = store.getState().view3d.scene!.vias.find(v => v.name === 'via 2')!.segments[0]
  const [x, y] = dev().screenOf(8, 8, (seg.z0_mm + seg.z1_mm) / 2)
  return { clientX: x, clientY: y }
}
const view = () => screen.getByRole('application', { name: '3D view' })
const nextFrame = () => act(() => new Promise<void>(r => requestAnimationFrame(() => r())))

test('double-click a via: it becomes the shared selection (the board via only, as a 2D pick) the Board tab shows', async () => {
  withBoardVias()
  await open()
  await act(async () => { await store.getState().runDc() })
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  const at = via2()
  fireEvent.pointerDown(view(), { button: 0, pointerId: 1, ...at })
  fireEvent.pointerUp(view(), { button: 0, pointerId: 1, ...at })
  fireEvent.doubleClick(view(), at)
  expect(store.getState().selection).toMatchObject({ vias: ['1'], nets: [], pick3d: { kind: 'via', name: 'via 2' } })
  // double-click on nothing clears it
  fireEvent.doubleClick(view(), { clientX: 2, clientY: 2 })
  expect(store.getState().selection).toMatchObject({ vias: [], nets: [], parts: [] })
})

test('a drag (orbit) that ends in a double-click selects nothing; a double-click on the camera toolbar neither', async () => {
  await open()
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  const at = via2()
  fireEvent.pointerDown(view(), { button: 0, pointerId: 1, ...at })
  fireEvent.pointerMove(view(), { pointerId: 1, clientX: at.clientX + 30, clientY: at.clientY })
  fireEvent.pointerUp(view(), { pointerId: 1, clientX: at.clientX + 30, clientY: at.clientY })
  fireEvent.doubleClick(view(), at)
  expect(store.getState().selection.pick3d ?? null).toBeNull()
  fireEvent.doubleClick(screen.getByRole('button', { name: 'Top' }))
  expect(store.getState().selection.pick3d ?? null).toBeNull()
})

test('hover: a tooltip with the value under the cursor, and no frame drawn for it', async () => {
  await open()
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  await waitFor(() => expect(dev().idle()).toBe(true))
  const frames = dev().frames, renders = gl.renderers[0].renders
  fireEvent.pointerMove(view(), via2())
  await nextFrame()
  const tip = await screen.findByRole('tooltip')
  expect(tip.textContent).toContain('via 2')
  expect(tip.textContent).toContain('not solved') // before a DC run
  fireEvent.pointerMove(view(), { clientX: 2, clientY: 2 })
  await nextFrame()
  await waitFor(() => expect(screen.queryByRole('tooltip')).toBeNull())
  expect([dev().frames, gl.renderers[0].renders]).toEqual([frames, renders]) // hover draws nothing
  // solved: the current against the limit
  await act(async () => { await store.getState().runDc() })
  await waitFor(() => expect(store.getState().view3d.forJob).toBeTruthy())
  await waitFor(() => expect(dev().builds).toBeGreaterThan(1))
  fireEvent.pointerMove(view(), via2())
  await nextFrame()
  await waitFor(() => expect(screen.getByRole('tooltip').textContent).toContain('limit 1.40 A (143 %)'))
  fireEvent.pointerLeave(view())
  await waitFor(() => expect(screen.queryByRole('tooltip')).toBeNull())
})

test('hover: a camera move without a pointer move re-runs the hover (the tooltip follows what is now under the cursor)', async () => {
  await open()
  mount()
  await ready()
  await waitFor(() => expect(dev().builds).toBeGreaterThan(0))
  await waitFor(() => expect(dev().idle()).toBe(true))
  fireEvent.pointerMove(view(), via2())
  await nextFrame()
  await screen.findByRole('tooltip')
  // a view preset moves the camera; the pointer stays. Whatever is under the cursor now is what the tip shows (not the via)
  fireEvent.click(screen.getByRole('button', { name: 'Top' }))
  await waitFor(() => expect(screen.queryByText('via 2')).toBeNull())
})
