import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { Rail, Track } from '../engine/types'
import { LeftPanel } from './LeftPanel'
import { isGroundPlane } from './LayersPanel'

// ---- stubs -----------------------------------------------------------------------------------------------------------

const hitStub = vi.hoisted(() => ({ netBox: vi.fn((_n: string): unknown => null) }))
vi.mock('../board/hit', async (orig) => ({ ...(await orig<typeof import('../board/hit')>()), hitIndexFor: () => hitStub }))

let listHeight = 600
class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(el: Element) { this.cb([{ target: el, contentRect: { width: 280, height: listHeight } } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver) }
  unobserve() {}
  disconnect() {}
}
beforeAll(() => { vi.stubGlobal('ResizeObserver', FakeResizeObserver) })
afterAll(() => { vi.unstubAllGlobals() })

// ---- fixture ---------------------------------------------------------------------------------------------------------

const SPECIAL = ['/CPU/+0V85', 'Net-(U1-Pad3)', 'My Net é µ']
const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const THICK = [0.035, 0.0175, 0.0175, 0.035]
const rail: Rail = { net: 'VDD', ref_net: 'GND', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const ringsOf = (r: [number, number][]) => [{ outer: r, holes: [] }]
const geom = (layer: string) => ({
  layer, nets: ({
    'F.Cu': { DDR_DQ0: ringsOf(sq(0, 0, 1, 1)), SIG: ringsOf(sq(0, 0, 1, 1)), VDD: ringsOf(sq(0, 0, 2, 2)) },
    'In1.Cu': { GND: ringsOf(sq(0, 0, 100, 40)), VDD: ringsOf(sq(0, 0, 5, 5)) },
    'In2.Cu': { VDD: ringsOf(sq(0, 0, 100, 40)) },
    'B.Cu': { DDR_DQ1: ringsOf(sq(0, 0, 1, 1)) },
  } as Record<string, Record<string, ReturnType<typeof ringsOf>>>)[layer] ?? {}, vias: [], pads: [], arcs: [],
  tracks: layer === 'F.Cu' ? [{ net: 'DDR_DQ0', start: [0, 0], end: [1, 1], width: 0.1 }, { net: 'SIG', start: [0, 0], end: [1, 1], width: 0.1 }]
    : layer === 'B.Cu' ? [{ net: 'DDR_DQ1', start: [0, 0], end: [1, 1], width: 0.1 }] : [],
  zones: layer === 'In2.Cu' ? [{ net: 'VDD', rings: [sq(0, 0, 100, 40)] }]
    : layer === 'In1.Cu' ? [{ net: 'GND', rings: [sq(0, 0, 100, 40)] }, { net: 'VDD', rings: [sq(0, 0, 5, 5)] }] : [],
})
const classOf = (n: string) => (n === 'VDD' ? 'power' : n.startsWith('DDR') ? 'high_speed' : 'low_speed')
const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}

let client: FakeClient
let store: AppStore

async function setup(nets: string[], layers = LAYERS) {
  client = new FakeClient()
  const board = {
    board_id: 'b1', layers, nets, warnings: [], outline_mm: sq(0, 0, 100, 40),
    stackup: layers.map((name, i) => ({ name, thickness_mm: THICK[i] ?? 0.035 })), footprints: [],
  }
  client.on('project.open', { path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.geometry', (p: { layer: string }) => geom(p.layer))
  client.on('nets.classify', (p: { overrides?: Record<string, string> }) =>
    nets.map((n) => ({ net: n, cls: p.overrides?.[n] ?? classOf(n), rule: 6, reason: 'x', confirmed: false })))
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
}
const NETS = ['GND', 'VDD', 'DDR_DQ0', 'DDR_DQ1', 'DDR_DQS_P', 'DDR_DQS_N', 'SIG', ...SPECIAL]
const mount = () => render(<StoreProvider store={store}><LeftPanel /></StoreProvider>)
const sel = () => store.getState().selection
const rows = () => [...document.querySelectorAll('[data-row]')] as HTMLElement[]
const rowOf = (name: string) => rows().find((r) => r.getAttribute('data-row') === name)!

beforeEach(() => { listHeight = 600; hitStub.netBox.mockReset().mockReturnValue(null) })

// ---- the brief's tests ---------------------------------------------------------------------------------------------

test('renders a 5000-net list with at most 60 rows', async () => {
  await setup(Array.from({ length: 5000 }, (_, i) => `n${i}_x`))
  mount()
  expect(rows().length).toBeGreaterThan(20)
  expect(rows().length).toBeLessThanOrEqual(60)
  const list = document.querySelector('[data-net-list]') as HTMLElement
  fireEvent.scroll(list, { target: { scrollTop: 22 * 3000 } })
  expect(rows().length).toBeLessThanOrEqual(60)
  expect(rows().some((r) => r.getAttribute('data-row') === 'n3005_x')).toBe(true)
  expect(rows().some((r) => r.getAttribute('data-row') === 'n5_x')).toBe(false)
})

test('filter narrows the tree', async () => {
  await setup(NETS)
  mount()
  fireEvent.change(screen.getByPlaceholderText('Filter, e.g. DDR or USB'), { target: { value: 'dq' } })
  const names = rows().map((r) => r.getAttribute('data-row'))
  expect(names).toEqual(['DDR_DQ[0..1]', 'DDR_DQ0', 'DDR_DQ1', 'DDR_DQS±', 'DDR_DQS_P', 'DDR_DQS_N'])
  expect(names).not.toContain('SIG')
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
  expect(rows().map((r) => r.getAttribute('data-row'))).toContain('SIG')
})

test('bus row click selects all members, Shift adds', async () => {
  await setup(NETS)
  mount()
  fireEvent.click(within(rowOf('DDR_DQ[0..1]')).getByText('DDR_DQ[0..1]'))
  expect(sel().nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  fireEvent.click(within(rowOf('SIG')).getByText('SIG'), { shiftKey: true })
  expect(sel().nets).toEqual(['DDR_DQ0', 'DDR_DQ1', 'SIG'])
  fireEvent.click(within(rowOf('DDR_DQS±')).getByText('DDR_DQS±'), { shiftKey: true })
  expect(sel().nets).toEqual(['DDR_DQ0', 'DDR_DQ1', 'SIG', 'DDR_DQS_P', 'DDR_DQS_N'])
})

test('layer row click sets the active layer; eye hides it', async () => {
  await setup(NETS)
  mount()
  fireEvent.click(screen.getByText('L1 F.Cu · signal'))
  expect(store.getState().view.activeLayer).toBe('F.Cu')
  fireEvent.click(screen.getByRole('button', { name: 'Hide B.Cu' }))
  expect(store.getState().view.visible['B.Cu']).toBe(false)
  expect(store.getState().view.activeLayer).toBe('F.Cu')
  fireEvent.click(screen.getByRole('button', { name: 'Show B.Cu' }))
  expect(store.getState().view.visible['B.Cu']).toBe(true)
})

test('active layer shows the ACTIVE pill and thickness', async () => {
  await setup(NETS)
  mount()
  const row = screen.getByText('L3 In2.Cu · PWR').closest('[data-layer-row]') as HTMLElement
  expect(store.getState().view.activeLayer).toBe('In2.Cu')
  expect(within(row).getByText('ACTIVE')).toBeTruthy()
  expect(within(row).getByText('18 µm')).toBeTruthy() // 17.5 rounds to 18
  expect(screen.getAllByText('ACTIVE')).toHaveLength(1)
  expect(screen.getByText('35 µm', { selector: '[data-layer-row="F.Cu"] *' })).toBeTruthy()
})

test('dim checkbox drives view.dimUnselected', async () => {
  await setup(NETS)
  mount()
  const box = screen.getByRole('checkbox', { name: 'Dim everything not selected' }) as HTMLInputElement
  expect(box.checked).toBe(true)
  fireEvent.click(box)
  expect(store.getState().view.dimUnselected).toBe(false)
})

// ---- the controller's rulings --------------------------------------------------------------------------------------

test('layer roles: PWR for the rail plane, GND for the reference net, signal otherwise', async () => {
  await setup(NETS)
  mount()
  expect(screen.getByText('L1 F.Cu · signal')).toBeTruthy()
  expect(screen.getByText('L2 In1.Cu · GND')).toBeTruthy()
  expect(screen.getByText('L3 In2.Cu · PWR')).toBeTruthy()
  expect(screen.getByText('L4 B.Cu · signal')).toBeTruthy()
})

test('ground poured around the signals of a routing layer does not make it a ground plane', () => {
  const pour = sq(0, 0, 100, 40), rings = { GND: ringsOf(pour), SIG: ringsOf(sq(0, 50, 100, 52)) }
  const g = { layer: 'In4.Cu', nets: rings, vias: [], pads: [], arcs: [], tracks: [], zones: [{ net: 'GND', rings: [pour] }] }
  expect(isGroundPlane(g, 'GND')).toBe(true)
  const routed = { ...g, tracks: [{ net: 'SIG', start: [0, 51], end: [100, 51], width: 2, uuid: '' }] as Track[] }
  expect(isGroundPlane(routed, 'GND')).toBe(false)
  // its own stitching tracks do not count
  expect(isGroundPlane({ ...routed, tracks: [{ ...routed.tracks[0], net: 'GND' }] }, 'GND')).toBe(true)
  // the largest pour of the layer, but only a small part of its copper
  const small = { ...g, nets: { ...rings, GND: ringsOf(sq(0, 0, 10, 4)) }, zones: [{ net: 'GND', rings: [sq(0, 0, 10, 4)] }] }
  expect(isGroundPlane(small, 'GND')).toBe(false)
  expect(isGroundPlane(undefined, 'GND')).toBe(false)
})

test('display panel: silkscreen and trace colour', async () => {
  await setup(NETS)
  mount()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Silkscreen and refdes' }))
  expect(store.getState().view.silk).toBe(false)
  fireEvent.change(screen.getByLabelText('Trace colour'), { target: { value: 'class' } })
  expect(store.getState().view.traceColour).toBe('class')
  expect(screen.getByText('By layer (KiCad)')).toBeTruthy()
})

test('display panel: signal traces over the heatmap and the threshold contour', async () => {
  await setup(NETS)
  mount()
  const traces = screen.getByRole('checkbox', { name: 'Signal traces over heatmap' }) as HTMLInputElement
  const contour = screen.getByRole('checkbox', { name: 'Threshold contour' }) as HTMLInputElement
  expect(traces.checked).toBe(true)
  expect(contour.checked).toBe(true)
  fireEvent.click(traces)
  expect(store.getState().view.tracesOverHeat).toBe(false)
  fireEvent.click(contour)
  expect(store.getState().view.contour).toBe(false)
})

test('net hint shows the layer with the most copper', async () => {
  await setup(NETS)
  mount()
  expect(within(rowOf('VDD')).getByText('L3 · Power')).toBeTruthy() // pad on F.Cu, small pour on In1.Cu, large pour on In2.Cu (position 3)
  expect(within(rowOf('GND')).queryByText('L1 · Power')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Expand DDR_DQ[0..1]' }))
  expect(within(rowOf('DDR_DQ0')).getByText('L1 · High-speed')).toBeTruthy()
  expect(within(rowOf('DDR_DQ1')).getByText('L4 · High-speed')).toBeTruthy()
  expect(within(rowOf('SIG')).getByText('L1 · Low-speed')).toBeTruthy()
  expect(within(rowOf('DDR_DQ[0..1]')).getByText('2 nets')).toBeTruthy()
})

test('the checkbox highlights: checked when every member is selected; a bus toggles as a whole', async () => {
  await setup(NETS)
  mount()
  const bus = () => within(rowOf('DDR_DQ[0..1]')).getByRole('checkbox')
  expect(bus().getAttribute('aria-checked')).toBe('false')
  fireEvent.click(bus())
  expect(sel().nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  expect(bus().getAttribute('aria-checked')).toBe('true')
  fireEvent.click(within(rowOf('SIG')).getByRole('checkbox'))
  expect(sel().nets).toEqual(['DDR_DQ0', 'DDR_DQ1', 'SIG'])
  fireEvent.click(within(rowOf('DDR_DQ[0..1]')).getByRole('checkbox'))
  expect(sel().nets).toEqual(['SIG'])
  // a partly selected bus is not checked
  fireEvent.click(within(rowOf('DDR_DQ[0..1]')).getByRole('button', { name: 'Expand DDR_DQ[0..1]' }))
  fireEvent.click(within(rowOf('DDR_DQ0')).getByRole('checkbox'))
  expect(bus().getAttribute('aria-checked')).toBe('mixed')
})

test('a bus expands and collapses; members are indented under it', async () => {
  await setup(NETS)
  mount()
  expect(rows().map((r) => r.getAttribute('data-row'))).not.toContain('DDR_DQ0')
  fireEvent.click(screen.getByRole('button', { name: 'Expand DDR_DQ[0..1]' }))
  const names = rows().map((r) => r.getAttribute('data-row'))
  expect(names.indexOf('DDR_DQ0')).toBe(names.indexOf('DDR_DQ[0..1]') + 1)
  fireEvent.click(screen.getByRole('button', { name: 'Collapse DDR_DQ[0..1]' }))
  expect(rows().map((r) => r.getAttribute('data-row'))).not.toContain('DDR_DQ0')
})

test('double-click zooms to the net; no box does nothing', async () => {
  await setup(NETS)
  mount()
  fireEvent.doubleClick(within(rowOf('SIG')).getByText('SIG'))
  expect(store.getState().zoomRequest).toBeNull()
  const box = { x0: 1, y0: 2, x1: 3, y1: 4 }
  hitStub.netBox.mockImplementation((n: string) => (n === 'SIG' ? box : null))
  fireEvent.doubleClick(within(rowOf('SIG')).getByText('SIG'))
  expect(store.getState().zoomRequest).toEqual({ seq: 1, target: { kind: 'box', box } })
})

test('right-click menu: Highlight, Isolate, Zoom to, Override class…', async () => {
  await setup(NETS)
  mount()
  const box = { x0: 1, y0: 2, x1: 3, y1: 4 }
  hitStub.netBox.mockImplementation((n: string) => (n === 'SIG' ? box : null))
  const open = () => fireEvent.contextMenu(within(rowOf('SIG')).getByText('SIG'))
  open()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Highlight' }))
  expect(sel().nets).toEqual(['SIG'])
  open()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Isolate' }))
  expect(sel()).toMatchObject({ nets: ['SIG'], isolate: true })
  open()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Zoom to' }))
  expect(store.getState().zoomRequest?.target).toEqual({ kind: 'box', box })
  open()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Override class…' }))
  expect(screen.getAllByRole('menuitem').map((m) => m.textContent)).toEqual(['Power', 'Switching', 'High-speed', 'RF', 'Analog', 'Low-speed'])
  await act(async () => { fireEvent.click(screen.getByRole('menuitem', { name: 'Switching' })) })
  expect(store.getState().project!.overrides).toEqual({ SIG: 'switching' })
  expect(client.last('nets.classify').params.overrides).toEqual({ SIG: 'switching' })
  expect(screen.queryByRole('menu')).toBeNull()
})

test('special-character net names display intact and select by their exact id', async () => {
  await setup(NETS)
  mount()
  for (const n of SPECIAL) {
    const r = rowOf(n)
    expect(within(r).getByText(n)).toBeTruthy()
    fireEvent.click(within(r).getByText(n))
    expect(sel().nets).toEqual([n])
  }
  fireEvent.change(screen.getByPlaceholderText('Filter, e.g. DDR or USB'), { target: { value: '+0v85' } })
  expect(rows().map((r) => r.getAttribute('data-row'))).toEqual(['/CPU/+0V85'])
  expect(new Set(rows().map((r) => r.getAttribute('data-row'))).size).toBe(rows().length)
})

test('context menu Highlight replaces the selection', async () => {
  await setup(NETS)
  mount()
  fireEvent.click(within(rowOf('GND')).getByText('GND'))
  fireEvent.click(within(rowOf('VDD')).getByText('VDD'), { shiftKey: true })
  expect(sel().nets).toEqual(['GND', 'VDD'])
  fireEvent.contextMenu(within(rowOf('SIG')).getByText('SIG'))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Highlight' }))
  expect(sel().nets).toEqual(['SIG'])
  fireEvent.click(within(rowOf('GND')).getByRole('checkbox'))
  expect(sel().nets).toEqual(['SIG', 'GND']) // the checkbox still adds
  fireEvent.contextMenu(within(rowOf('VDD')).getByText('VDD'))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Isolate' }))
  expect(sel()).toMatchObject({ nets: ['VDD'], isolate: true })
})
