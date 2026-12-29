import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { DecapGroup, Rail } from '../engine/types'
import { RightPanel } from './RightPanel'
import { histogramBins } from './Distribution'

// ---- stubs -----------------------------------------------------------------------------------------------------------

const W = 240
const saved: { [k: string]: PropertyDescriptor | undefined } = {}
beforeAll(() => {
  saved.cw = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
  saved.ctx = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => W })
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => null }) // jsdom has no canvas backend
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})
afterAll(() => {
  if (saved.cw) Object.defineProperty(HTMLElement.prototype, 'clientWidth', saved.cw)
  if (saved.ctx) Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', saved.ctx)
  vi.unstubAllGlobals()
})
afterEach(() => { Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 1 }) })

// ---- fixture ---------------------------------------------------------------------------------------------------------

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const NETS = ['GND', 'VDD', 'VDD2', 'SIG']
const rail: Rail = {
  net: 'VDD', ref_net: 'GND', voltage: 0.85, ripple_pct: 3, budget_pct: 3, load_step_a: 3, fmax_hz: 100e6, temp_c: 20,
  source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }], port: { ref: 'U1' },
}
const geom = (layer: string) => ({
  layer, nets: layer === 'In2.Cu' ? { VDD: [{ outer: sq(0, 0, 10, 10), holes: [] }] } : layer === 'F.Cu' ? { VDD: [{ outer: sq(0, 0, 2, 2), holes: [] }] } : {},
  tracks: [], arcs: [],
  vias: [
    { net: 'VDD', at: [10, 10], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] },
    { net: 'VDD', at: [50, 50], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] },
  ],
  pads: layer === 'F.Cu' ? [
    { ref: 'U1', number: 'A1', net: 'VDD', poly: sq(0, 0, 1, 1) }, { ref: 'U1', number: 'A2', net: 'VDD', poly: sq(1, 0, 2, 1) },
    { ref: 'U1', number: 'B1', net: 'GND', poly: sq(0, 1, 1, 2) },
  ] : [],
  zones: layer === 'In2.Cu' ? [{ net: 'VDD', rings: [sq(0, 0, 10, 10)] }] : [],
})
const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
function b64(a: ArrayLike<number>) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
// 10 x 10 cells of 1 mm. In2.Cu: cell i = i mV for i < 80, NaN for 80..99 (80 copper cells, 0..79 mV). F.Cu: constant 7 mV.
const DROP = Array.from({ length: 100 }, (_, i) => (i < 80 ? i : NaN))
const J = Array.from({ length: 100 }, (_, i) => (i < 80 ? i * 0.01 : NaN))
const dcWire = (over: Record<string, unknown> = {}) => ({
  converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.0795, band_v: [0.0322, 0.0395], budget_v: 0.0595, passed: false,
  load_drops: { U1: 0.0355 }, pad_drops: {},
  grid: { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 10, ny: 10, layers: ['F.Cu', 'In2.Cu'] },
  drop_mv: [b64(new Array(100).fill(7)), b64(DROP)], j_a_per_mm: [b64(new Array(100).fill(0.07)), b64(J)],
  warnings: [], via_current_max_a: 2.1,
  vias: [
    { name: 'via 0', at_mm: [10.0004, 10], net: 'VDD', from_layer: 'F.Cu', to_layer: 'In1.Cu', current_a: 1.2, connected: true, limit_a: 1.8 },
    { name: 'via 0', at_mm: [10.0004, 10], net: 'VDD', from_layer: 'In1.Cu', to_layer: 'In2.Cu', current_a: -2.1, connected: true, limit_a: 1.8 },
    { name: 'via 1', at_mm: [50, 50], net: 'VDD', from_layer: 'F.Cu', to_layer: 'B.Cu', current_a: 0.3, connected: true, limit_a: 1.8 },
  ],
  findings: [], ...over,
})
const GROUP: DecapGroup = {
  name: 'C10 group 22uF 0603', n: 4, c: 22e-6, esr: 0.003, esl: 5e-10, derate: 0.45, source: 'default',
  confirmed: false, unconfirmed_fields: ['esr', 'derate'], refs: ['C10', 'C11', 'C12', 'C13'], esl_body: null, mounts: [],
}
const OKGROUP: DecapGroup = { ...GROUP, name: 'C20 group 100nF', source: 'user', confirmed: true, unconfirmed_fields: [] }
const pdnWire = (decaps: DecapGroup[] = [GROUP, OKGROUP], over: Record<string, unknown> = {}) => ({
  f: [1e6], z: [0.005], z_lo: [0.004], z_hi: [0.006], z_target: 0.0085, f_max: 100e6,
  markers: { M1: null, M2: [100e6, 0.005], M3: null }, unconfirmed: ['C10 group 22uF 0603'], warnings: [], decaps, share: {}, z_elem: {}, findings: [], ...over,
})

let client: FakeClient
let store: AppStore

async function setup(r: Rail = rail) {
  client = new FakeClient()
  const board = {
    board_id: 'b1', layers: LAYERS, nets: NETS, warnings: [], outline_mm: sq(0, 0, 100, 40),
    stackup: LAYERS.map((name) => ({ name, thickness_mm: 0.035 })),
    footprints: [
      { ref: 'U1', value: 'SoC', lib_id: 'x:BGA', layer: 'F.Cu', at_mm: [5, 5], angle_deg: 0, bbox_mm: [0, 0, 10, 10] },
      { ref: 'U3', value: 'Buck', lib_id: 'x:QFN', layer: 'B.Cu', at_mm: [50, 20], angle_deg: 0, bbox_mm: [45, 15, 55, 25] },
    ],
  }
  client.on('project.open', { path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', board, rails: [r], overrides: {} })
  client.on('board.geometry', (p: { layer: string }) => geom(p.layer))
  client.on('nets.classify', () => NETS.map((n) => ({
    net: n, cls: n.startsWith('VDD') || n === 'GND' ? 'power' : 'low_speed', rule: 6, reason: 'x', confirmed: false,
  })))
  client.on('dc.run', { job_id: 'j1' })
  client.on('dc.result', dcWire())
  client.onPdn(pdnWire())
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
}
const mount = () => render(<StoreProvider store={store}><RightPanel /></StoreProvider>)
const section = (name: string) => screen.getByRole('region', { name })
const runDc = () => act(async () => { await store.getState().runDc() })
const runPdn = () => act(async () => { await store.getState().runPdn() })
const rails = () => store.getState().project!.rails
const field = (key: string) => document.querySelector(`[data-field="${key}"]`) as HTMLElement
const runButtons = () => ['Run DC', 'Run PDN', 'Run all'].map((n) => screen.getByRole('button', { name: n }) as HTMLButtonElement)

// ---- the brief's tests ---------------------------------------------------------------------------------------------

test('Z_target derives from V, ripple and load step', async () => {
  await setup()
  mount()
  expect(within(section('Analysis setup')).getByText('8.50 mΩ')).toBeTruthy()
  // live: no blur needed
  fireEvent.change(screen.getByLabelText('Ripple %'), { target: { value: '6' } })
  expect(within(section('Analysis setup')).getByText('17.0 mΩ')).toBeTruthy()
})

test('invalid input blocks Run', async () => {
  await setup()
  mount()
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: '-1' } })
  expect(within(field('voltage')).getByText('must be a positive number')).toBeTruthy()
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  fireEvent.blur(screen.getByLabelText('Voltage'))
  expect(rails()[0].voltage).toBe(0.85) // an invalid edit is never committed
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: '0.9' } })
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
  fireEvent.blur(screen.getByLabelText('Voltage'))
  expect(rails()[0].voltage).toBe(0.9)
})

test('temperature may be zero or negative but not text', async () => {
  await setup()
  mount()
  fireEvent.change(screen.getByLabelText('Temperature °C'), { target: { value: '-40' } })
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
  fireEvent.blur(screen.getByLabelText('Temperature °C'))
  expect(rails()[0].temp_c).toBe(-40)
  fireEvent.change(screen.getByLabelText('Temperature °C'), { target: { value: 'warm' } })
  expect(runButtons().every((b) => b.disabled)).toBe(true)
})

test('setup error shows under the named field', async () => {
  await setup()
  mount()
  act(() => { store.setState((s) => ({ dc: { ...s.dc, error: 'source U9 not found (close: U3)' } })) })
  const msg = screen.getByText('source U9 not found (close: U3)')
  expect(msg.closest('[data-field]')?.getAttribute('data-field')).toBe('source')
})

test('setup errors map to their fields; a message naming no field shows above the Run buttons', async () => {
  await setup()
  mount()
  const cases: [string, string][] = [
    ["net 'VDX' not found on the board; did you mean VDD?", 'net'],
    ['U1 not found on the board; did you mean U3?', 'sinks'],
    ["U3 has no pad on net 'VDD' (its nets: GND)", 'source'],
    ["return source U3 has no pad on net 'GND' (its nets: VDD)", 'returnSource'],
    ['sink U1 needs a current >= 0 A', 'sinks'],
    ['every sink current is 0 A: give each load its current (a zero drop would mean nothing)', 'sinks'],
    ['port U1 has no pad on net VDD', 'port'],
    ["net 'GND' not found on the board", 'refNet'],
  ]
  for (const [text, key] of cases) {
    act(() => { store.setState((s) => ({ dc: { ...s.dc, error: text } })) })
    expect(screen.getByText(text).closest('[data-field]')?.getAttribute('data-field'), text).toBe(key)
  }
  const other = 'via at (1.000, 2.000) mm joins source U3 and sink U1: the barrel would short two terminals'
  act(() => { store.setState((s) => ({ dc: { ...s.dc, error: other } })) })
  const el = screen.getByText(other)
  expect(el.closest('[data-field]')).toBeNull()
  expect(el.closest('[data-run-error]')).not.toBeNull()
})

test('the return source is optional, and does not outlive the source it was given for', async () => {
  await setup()
  mount()
  const type = (name: string, value: string) => { const e = screen.getByLabelText(name); fireEvent.change(e, { target: { value } }); fireEvent.blur(e) }
  const now = () => store.getState().project!.rails[0]
  type('Return source ref', ' U9 ')
  expect(now().return_source).toEqual({ ref: 'U9' })
  type('Return source ref', '')
  expect(now().return_source).toBeUndefined()
  type('Return source ref', 'U9'); type('Source ref', 'L1')
  expect(now()).toMatchObject({ source: { ref: 'L1' } })
  expect(now().return_source).toBeUndefined()
})

test('UNVALIDATED label whenever a warning is unvalidated', async () => {
  await setup()
  client.on('dc.result', dcWire({ warnings: [{ severity: 'unvalidated', text: 'default stackup' }, { severity: 'caution', text: 'copper islands ignored' }] }))
  mount()
  expect(within(section('Run quality')).queryByText('UNVALIDATED')).toBeNull()
  await runDc()
  const rq = within(section('Run quality'))
  expect(rq.getByText('UNVALIDATED')).toBeTruthy()
  expect(rq.getByText('default stackup')).toBeTruthy()
  expect(rq.getByText('copper islands ignored')).toBeTruthy()
  // cursor and selection carry the pill too
  act(() => { store.getState().setCursor({ x: 5.5, y: 5.5, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).getByText('UNVALIDATED')).toBeTruthy()
})

test('Run quality shows validated, mesh, convergence, band and the unvalidated pdn warnings', async () => {
  await setup()
  client.onPdn(pdnWire([OKGROUP], { warnings: [{ severity: 'unvalidated', text: 'VRM model is the default' }] }))
  mount()
  await runDc()
  let rq = within(section('Run quality'))
  expect(rq.getByText('Validated')).toBeTruthy()
  expect(rq.getByText('0.2 mm · Δ 0.10 %')).toBeTruthy()
  expect(rq.getByText('✓ converged')).toBeTruthy()
  expect(rq.getByText('32.2–39.5 mV')).toBeTruthy()
  await runPdn()
  rq = within(section('Run quality'))
  expect(rq.getByText('UNVALIDATED')).toBeTruthy()
  expect(rq.getByText('VRM model is the default')).toBeTruthy()
})

test('every solved number sits next to its convergence state', async () => {
  await setup()
  mount()
  act(() => store.getState().select('net', 'VDD'))
  await runDc()
  act(() => { store.getState().setCursor({ x: 5.5, y: 5.5, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).getByText('55.00 mV').parentElement!.textContent).toContain('✓ converged')
  const worst = within(section('Selection')).getByText('79.5 mV')
  expect(worst.closest('[data-solved]')!.textContent).toContain('✓ converged')
  // not converged
  client.on('dc.result', dcWire({ converged: false }))
  await runDc()
  expect(within(section('Cursor')).getByText('✗ not converged')).toBeTruthy()
  expect(within(section('Selection')).getByText('✗ not converged')).toBeTruthy()
  expect(within(section('Cursor')).queryByText('✓ converged')).toBeNull()
})

test('the cursor value is interpolated like the map colour, so the over-budget flag changes where the contour is (R39)', async () => {
  await setup()
  mount()
  await runDc()
  // In2.Cu column 9: 59 mV (row 5, centre y 5.5) and 69 mV (row 6, centre y 6.5); the 59.5 mV budget is crossed at y 5.55
  act(() => { store.getState().setCursor({ x: 9.5, y: 5.58, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).getByText('59.80 mV').style.color).toBe('var(--fail-text)')
  act(() => { store.getState().setCursor({ x: 9.5, y: 5.52, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).getByText('59.20 mV').style.color).toBe('var(--text)')
})

test('stale results carry the STALE pill; a result on other geometry is not shown as current', async () => {
  await setup()
  mount()
  await runDc()
  act(() => { store.getState().setCursor({ x: 5.5, y: 5.5, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).queryByText('STALE')).toBeNull()
  act(() => { store.getState().markBoardChanged() })
  expect(within(section('Cursor')).getByText('STALE')).toBeTruthy()
  expect(within(section('Run quality')).getByText('STALE')).toBeTruthy()
  act(() => { store.setState((s) => ({ geometry: { ...s.geometry } })) }) // new geometry object, as after an engine restart
  expect(within(section('Cursor')).getByText('Hover the board')).toBeTruthy()
  expect(within(section('Cursor')).queryByText('55.00 mV')).toBeNull()
  expect(within(section('Distribution over plane area')).queryByText(/of plane area above/)).toBeNull()
})

test('Confirm writes a confirmed decap override', async () => {
  await setup()
  mount()
  expect(within(section('Run quality')).queryByText('Pending confirmation')).toBeNull()
  await runPdn()
  expect(within(section('Run quality')).getByText('1 pending confirmation')).toBeTruthy() // never read as signed off
  const pending = screen.getByRole('group', { name: 'Pending confirmation' })
  expect(within(pending).getByText('C10 group 22uF 0603')).toBeTruthy()
  expect(within(pending).queryByText('C20 group 100nF')).toBeNull() // confirmed groups are not listed
  expect(within(pending).getByText(/esr 3\.00 mΩ/)).toBeTruthy()
  expect(within(pending).getByText(/derate 0\.45/)).toBeTruthy()
  fireEvent.click(within(pending).getByRole('button', { name: 'Confirm' }))
  // the engine confirms a model field only when the override gives it: both unconfirmed fields are written, with their values
  expect(rails()[0].decap).toEqual([{ name: 'C10 group 22uF 0603', source: 'user', confirmed: true, esr_ohm: 0.003, derate: 0.45 }])
  expect(store.getState().pdn.stale).toBe(true) // R16: the user re-runs
  expect(store.getState().project!.dirty).toBe(true)
})

test('Confirm merges into an existing override of the same group', async () => {
  await setup({ ...rail, decap: [{ name: 'C10 group 22uF 0603', c_f: 2e-5, source: 'datasheet' }, { name: 'other', c_f: 1e-6 }] })
  mount()
  await runPdn()
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
  expect(rails()[0].decap).toEqual([
    { name: 'C10 group 22uF 0603', c_f: 2e-5, source: 'user', confirmed: true, esr_ohm: 0.003, derate: 0.45 },
    { name: 'other', c_f: 1e-6 },
  ])
})

test('histogram has 24 bins and reports share above budget', async () => {
  await setup()
  const { container } = mount()
  const dist = within(section('Distribution over plane area'))
  expect(dist.getByText('No result')).toBeTruthy() // placeholder, no layout jump
  await runDc()
  const canvas = container.querySelector('canvas[data-histogram]') as HTMLCanvasElement
  expect(canvas.getAttribute('data-bins')).toBe('24')
  expect(dist.getByText('median 39.5 mV · p95 75.0 mV')).toBeTruthy()
  // 80 copper cells 0..79 mV, budget 59.5 mV: 60..79 are above
  expect(dist.getByText('25 % of plane area above 59.5 mV')).toBeTruthy()
  // the active layer decides: F.Cu is a constant 7 mV
  act(() => { store.getState().setView({ activeLayer: 'F.Cu' }) })
  expect(dist.getByText('0 % of plane area above 59.5 mV')).toBeTruthy()
})

test('histogramBins counts finite cells into equal bins from min to max', () => {
  const v = Float32Array.from([0, 1, 2, 3, NaN, 4, 10])
  const { counts, min, max } = histogramBins(v, 24)
  expect(counts).toHaveLength(24)
  expect(counts.reduce((a, b) => a + b, 0)).toBe(6)
  expect([min, max]).toEqual([0, 10])
  expect(counts[23]).toBe(1) // the maximum lands in the last bin
  expect(counts[0]).toBe(1)
  expect(histogramBins(Float32Array.from([5, 5, 5]), 24).counts.reduce((a, b) => a + b, 0)).toBe(3) // flat data still bins
})

test('the histogram canvas is sized CSS x devicePixelRatio', async () => {
  Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 })
  await setup()
  const { container } = mount()
  await runDc()
  const canvas = container.querySelector('canvas[data-histogram]') as HTMLCanvasElement
  expect(canvas.width).toBe(2 * W)
  expect(canvas.height).toBe(2 * 56)
})

test('Run buttons call the store actions and are disabled while a run is in progress', async () => {
  await setup()
  mount()
  const gate: { open: () => void } = { open: () => {} }
  client.on('dc.result', () => new Promise((res) => { gate.open = () => res(dcWire()) }))
  fireEvent.click(screen.getByRole('button', { name: 'Run DC' }))
  await act(async () => { await Promise.resolve() })
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  await act(async () => { gate.open(); await new Promise((r) => setTimeout(r, 0)) })
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
  expect(client.count('dc.run')).toBe(1)
  fireEvent.click(screen.getByRole('button', { name: 'Run PDN' }))
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  expect(client.count('pdn.start')).toBe(1)
  client.on('dc.result', dcWire())
  fireEvent.click(screen.getByRole('button', { name: 'Run all' }))
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  expect(client.count('dc.run')).toBe(2)
  expect(client.count('pdn.start')).toBe(2)
})

// ---- the controller's rulings ---------------------------------------------------------------------------------------

test('via selection shows current against the IPC-2221 limit', async () => {
  await setup()
  mount()
  await runDc()
  act(() => store.getState().select('via', '0'))
  const sel = within(section('Selection'))
  expect(sel.getByText('via 0')).toBeTruthy()
  const ok = sel.getByText('1.20 A')
  expect(ok.closest('[data-seg]')!.getAttribute('data-over-limit')).toBe('false')
  const over = sel.getByText('2.10 A')
  expect(over.closest('[data-seg]')!.getAttribute('data-over-limit')).toBe('true')
  expect(over.closest('[data-seg]')!.textContent).toContain('limit 1.80 A')
  expect(over.closest('[data-seg]')!.textContent).toContain('In1.Cu → In2.Cu')
  expect(sel.queryByText('0.30 A')).toBeNull() // via 1 is another via
  expect(sel.getAllByText('✓ converged').length).toBeGreaterThan(0)
})

test('selection details by kind: net, part, zone', async () => {
  await setup()
  mount()
  await runDc()
  act(() => store.getState().select('net', 'VDD'))
  let sel = within(section('Selection'))
  expect(sel.getByText('VDD')).toBeTruthy()
  expect(sel.getByText('Power')).toBeTruthy()
  expect(sel.getByText('F.Cu, In2.Cu')).toBeTruthy()
  expect(sel.getByText('79.5 mV')).toBeTruthy()
  act(() => store.getState().select('part', 'U1'))
  sel = within(section('Selection'))
  expect(sel.getByText('U1 · SoC')).toBeTruthy()
  expect(sel.getByText('F.Cu')).toBeTruthy()
  expect(sel.getByText('3')).toBeTruthy() // pads
  expect(sel.getByText('GND, VDD')).toBeTruthy()
  expect(sel.getByText('9.00 A')).toBeTruthy()
  expect(sel.getByText('35.5 mV')).toBeTruthy()
  // the load current is the user's input, so it carries no convergence tag; the solved drop does
  expect(sel.getByText('9.00 A').closest('[data-solved]')).toBeNull()
  expect(sel.getByText('35.5 mV').closest('[data-solved]')!.textContent).toContain('✓ converged')
  act(() => store.getState().select('zone', 'In2.Cu#0'))
  sel = within(section('Selection'))
  expect(sel.getByText('100 mm²')).toBeTruthy()
  expect(sel.getByText('In2.Cu')).toBeTruthy()
})

test('selection and cursor have helpful empty states', async () => {
  await setup()
  mount()
  expect(within(section('Cursor')).getByText('Hover the board')).toBeTruthy()
  expect(within(section('Cursor')).getByText(/Click a trace, pour or part to select it/)).toBeTruthy()
  expect(within(section('Selection')).getByText('Nothing selected')).toBeTruthy()
  await runDc()
  act(() => { store.getState().setCursor({ x: 5.5, y: 5.5, layer: 'In2.Cu' }) })
  const c = within(section('Cursor'))
  expect(c.getByText('55.00 mV')).toBeTruthy()
  expect(c.getByText('6.47 % of rail · V 0.7950 V')).toBeTruthy()
  expect(c.getByText('J 0.55 A/mm · In2.Cu VDD')).toBeTruthy()
  act(() => { store.getState().setCursor({ x: 9.5, y: 9.5, layer: 'In2.Cu' }) }) // a NaN cell
  expect(within(section('Cursor')).getByText('Off copper')).toBeTruthy()
})

test('Net is a dropdown of power-class nets; sinks add and remove', async () => {
  await setup()
  mount()
  const net = screen.getByLabelText('Net') as HTMLSelectElement
  expect([...net.options].map((o) => o.value)).toEqual(['GND', 'VDD', 'VDD2'])
  fireEvent.change(net, { target: { value: 'VDD2' } })
  expect(rails()[0].net).toBe('VDD2')
  fireEvent.click(screen.getByRole('button', { name: 'Add sink' }))
  expect(rails()[0].sinks).toHaveLength(2)
  expect(screen.getByText('sink 2: required')).toBeTruthy() // the new sink has no ref yet
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  fireEvent.change(screen.getByLabelText('Sink 2 ref'), { target: { value: 'U5' } })
  fireEvent.change(screen.getByLabelText('Sink 2 current A'), { target: { value: '2.5' } })
  fireEvent.blur(screen.getByLabelText('Sink 2 current A'))
  expect(rails()[0].sinks).toEqual([{ ref: 'U1', current_a: 9 }, { ref: 'U5', current_a: 2.5 }])
  fireEvent.click(screen.getByRole('button', { name: 'Remove sink 1' }))
  expect(rails()[0].sinks).toEqual([{ ref: 'U5', current_a: 2.5 }])
})

test('the column scrolls internally and every section header is sticky', async () => {
  await setup()
  mount()
  const col = screen.getByRole('complementary', { name: 'Right panel' })
  expect(col.style.overflowY).toBe('auto')
  const heads = [...col.querySelectorAll<HTMLElement>('.ph')]
  expect(heads.map((h) => h.textContent?.replace(/\s+/g, ' ').trim().toLowerCase())).toEqual([
    'cursor', 'selection', 'distribution over plane area', 'loads', 'analysis setup', 'run quality',
  ])
  expect(heads.every((h) => h.style.position === 'sticky')).toBe(true)
})

// ---- fix round 1 ----------------------------------------------------------------------------------------------------

test('Run buttons are disabled while any run is in progress (re-run over an existing result)', async () => {
  await setup()
  mount()
  await runDc()
  expect(store.getState().dc.result).toBeDefined()
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
  const gate: { open: () => void } = { open: () => {} }
  client.on('dc.result', () => new Promise((res) => { gate.open = () => res(dcWire()) }))
  let pending: Promise<void> = Promise.resolve()
  act(() => { pending = store.getState().runDc() }) // started elsewhere (toolbar), result kept
  await act(async () => { await Promise.resolve() })
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  await act(async () => { gate.open(); await pending })
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
})

test('an invalid draft is discarded when another project is opened', async () => {
  await setup()
  mount()
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: '-1' } })
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  client.on('project.open', { path: '/p/y.project.toml', board_path: '/p/y.kicad_pcb', board: { board_id: 'b2', layers: LAYERS, nets: NETS, warnings: [], outline_mm: [], stackup: [], footprints: [] }, rails: [rail], overrides: {} })
  await act(async () => { await store.getState().openProject('/p/y.project.toml') })
  expect((screen.getByLabelText('Voltage') as HTMLInputElement).value).toBe('0.85')
  expect(runButtons().every((b) => !b.disabled)).toBe(true)
})

test('temperature accepts negative values and says "must be a number" for text', async () => {
  await setup()
  mount()
  fireEvent.change(screen.getByLabelText('Temperature °C'), { target: { value: '-40' } })
  expect(within(field('temp')).queryByRole('alert')).toBeNull()
  fireEvent.change(screen.getByLabelText('Temperature °C'), { target: { value: 'warm' } })
  expect(within(field('temp')).getByText('must be a number')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: 'x' } })
  expect(within(field('voltage')).getByText('must be a positive number')).toBeTruthy()
})

test('committing an unchanged value does not mark results stale', async () => {
  await setup()
  mount()
  await runDc()
  expect(store.getState().dc.stale).toBe(false)
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: '0.850' } })
  fireEvent.blur(screen.getByLabelText('Voltage'))
  expect(store.getState().dc.stale).toBe(false)
  expect(store.getState().project!.dirty).toBe(false)
  fireEvent.change(screen.getByLabelText('Voltage'), { target: { value: '0.9' } })
  fireEvent.blur(screen.getByLabelText('Voltage'))
  expect(store.getState().dc.stale).toBe(true)
})

// ---- Final fix wave, I8: the Rail selector ------------------------------------------------------------------------------

test('the Rail selector lists the rails, switches the setup and the results, adds and removes rails (I8)', async () => {
  await setup()
  mount()
  const sel = () => screen.getByLabelText('Rail') as HTMLSelectElement
  expect([...sel().options].map((o) => o.textContent)).toEqual(['1 · VDD', 'Add rail…'])
  expect((screen.getByRole('button', { name: 'Remove rail' }) as HTMLButtonElement).disabled).toBe(true) // the last rail stays
  await runDc()
  fireEvent.change(sel(), { target: { value: 'add' } })
  expect(rails()).toHaveLength(2); expect(store.getState().activeRail).toBe(1)
  expect(rails()[1].net).toBe('VDD2') // a power net no rail uses; GND is the return net
  expect([...sel().options].map((o) => o.textContent)).toEqual(['1 · VDD', '2 · VDD2', 'Add rail…'])
  expect(sel().value).toBe('1')
  expect((screen.getByLabelText('Net') as HTMLSelectElement).value).toBe('VDD2')
  expect((screen.getByLabelText('Voltage') as HTMLInputElement).value).toBe('0')
  expect(runButtons().every((b) => b.disabled)).toBe(true) // the new rail is not set up yet
  expect(store.getState().dc.result).toBeUndefined() // rail 1's result is not shown for rail 2
  expect(within(section('Run quality')).queryByText(/converged/)).toBeNull()
  fireEvent.change(sel(), { target: { value: '0' } })
  expect((screen.getByLabelText('Voltage') as HTMLInputElement).value).toBe('0.85')
  expect(store.getState().dc.result).toBeDefined()
  fireEvent.change(sel(), { target: { value: '1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Remove rail' }))
  expect(rails().map((r) => r.net)).toEqual(['VDD']); expect(sel().value).toBe('0')
  expect(store.getState().dc.result).toBeDefined()
})

test('the Rail selector and Remove rail are disabled while a run is in progress (I8)', async () => {
  await setup()
  mount()
  act(() => { store.getState().addRail() })
  const gate: { open: () => void } = { open: () => {} }
  client.on('dc.result', () => new Promise((res) => { gate.open = () => res(dcWire()) }))
  let pending: Promise<void> = Promise.resolve()
  act(() => { pending = store.getState().runDc() })
  await act(async () => { await Promise.resolve() })
  expect((screen.getByLabelText('Rail') as HTMLSelectElement).disabled).toBe(true)
  expect((screen.getByRole('button', { name: 'Remove rail' }) as HTMLButtonElement).disabled).toBe(true)
  await act(async () => { gate.open(); await pending })
  expect((screen.getByLabelText('Rail') as HTMLSelectElement).disabled).toBe(false)
})

test('a rail without a net says so in the Net field instead of showing another net (I8)', async () => {
  await setup()
  mount()
  act(() => { store.getState().addRail(); store.getState().addRail() }) // VDD2, then no power net left
  expect(rails()[2].net).toBe('')
  const net = screen.getByLabelText('Net') as HTMLSelectElement
  expect(net.value).toBe('')
  expect(net.selectedOptions[0].textContent).toBe('Choose a power net')
  expect(runButtons().every((b) => b.disabled)).toBe(true)
  fireEvent.change(net, { target: { value: 'VDD' } })
  expect(rails()[2].net).toBe('VDD')
})

// ---- Task 14: rail switches, the one-time note, the return in run quality and the load table ----------------------

const RETURN = {
  net: 'GND', converged: true, delta: 0.0004, h_mm: 0.25, grid: { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 10, ny: 10, layers: ['In1.Cu'] },
  j_a_per_mm: [b64(new Array(100).fill(0.01))], load_rise_v: { U1: 0.0062 }, pad_rise_v: {}, vias: [], warnings: [],
}

test('the two switches write the rail settings, say what they change, and mark the rail results stale', async () => {
  await setup()
  mount()
  await runDc(); await runPdn()
  const setup_ = within(section('Analysis setup'))
  const gnd = setup_.getByRole('checkbox', { name: 'Include GND return in budget' }) as HTMLInputElement
  const mountL = setup_.getByRole('checkbox', { name: 'Use computed mounting L' }) as HTMLInputElement
  expect(gnd.checked).toBe(false); expect(mountL.checked).toBe(false) // an old project: both off
  expect(setup_.getByText(/budget = rail drop \+ GND rise from this rail's own return/i)).toBeTruthy()
  expect(setup_.getByText(/ESL = body ESL \+ mounting L computed from/i)).toBeTruthy()
  fireEvent.click(gnd)
  expect(rails()[0].gnd_in_budget).toBe(true)
  expect(store.getState().dc.stale).toBe(true); expect(store.getState().pdn.stale).toBe(true)
  fireEvent.click(mountL)
  expect(rails()[0].computed_mount_l).toBe(true)
  fireEvent.click(gnd)
  expect(rails()[0].gnd_in_budget).toBe(false)
  expect(store.getState().project!.dirty).toBe(true)
})

test('an old project shows the switches note once: no numbers until Compare, then both pairs; Dismiss hides it for good', async () => {
  await setup()
  mount()
  const note = () => screen.queryByRole('note', { name: 'Rail switches note' })
  expect(note()).toBeTruthy()
  expect(note()!.textContent).toContain('VDD')
  expect(note()!.textContent).not.toMatch(/mV|mΩ/) // nothing shown that was not computed
  client.on('dc.result', dcWire({ load_drops: { U1: 0.03, U5: 0.041 }, return: RETURN, budget_mode: 'rail+return', load_total_v: { U1: 0.058, U5: 0.05 } }))
  client.on('pdn.run', (p: { rail: Rail }) => pdnWire([OKGROUP], { f: [1e6, 1e7], z: [0.01, p.rail.computed_mount_l ? 0.096 : 0.082], z_lo: [0, 0], z_hi: [0, 0] }))
  await act(async () => { fireEvent.click(within(note()!).getByRole('button', { name: 'Compare VDD' })) })
  expect(note()!.textContent).toContain('VDD: worst drop U5 41.0 mV (rail only) vs U1 58.0 mV (with GND return)')
  expect(note()!.textContent).toContain('Z peak 82.0 mΩ (flat 0.3 nH) vs 96.0 mΩ (computed mounts)')
  // the comparison changed neither the rail nor its results
  expect(rails()[0].gnd_in_budget).toBeUndefined()
  expect(store.getState().dc.result).toBeUndefined()
  fireEvent.click(within(note()!).getByRole('button', { name: 'Dismiss' }))
  expect(note()).toBeNull()
  expect(store.getState().view3d.extra.notes_dismissed).toEqual(['VDD'])
})

test('the note switches a rail on from its buttons', async () => {
  await setup()
  mount()
  const note = screen.getByRole('note', { name: 'Rail switches note' })
  fireEvent.click(within(note).getByRole('button', { name: 'Include GND return in budget for VDD' }))
  expect(rails()[0].gnd_in_budget).toBe(true)
  fireEvent.click(within(note).getByRole('button', { name: 'Use computed mounting L for VDD' }))
  expect(rails()[0].computed_mount_l).toBe(true)
  expect(screen.queryByRole('note', { name: 'Rail switches note' })).toBeNull() // nothing left to say
})

test('a project with both switches on shows no note', async () => {
  await setup({ ...rail, gnd_in_budget: true, computed_mount_l: true })
  mount()
  expect(screen.queryByRole('note', { name: 'Rail switches note' })).toBeNull()
})

test('Run quality has a Return (GND) convergence line only with a return block', async () => {
  await setup()
  mount()
  await runDc()
  expect(within(section('Run quality')).queryByText('Return (GND)')).toBeNull()
  client.on('dc.result', dcWire({ return: { ...RETURN, converged: false } }))
  await runDc()
  const line = within(section('Run quality')).getByText('Return (GND)').parentElement!
  expect(line.textContent).toContain('0.25 mm · Δ 0.04 %')
  expect(line.textContent).toContain('✗ not converged')
})

test('Run quality says why the GND return was not solved', async () => {
  await setup()
  client.on('dc.result', dcWire({ return: null, return_error: "no pad of U5 on 'GND'" }))
  mount()
  await runDc()
  expect(within(section('Run quality')).getByText("GND return not solved: no pad of U5 on 'GND'")).toBeTruthy()
})

test('the load table adds GND rise and Total columns when the result has them', async () => {
  await setup()
  mount()
  const table = () => within(section('Loads')).getByRole('table', { name: 'Loads' })
  const heads = () => within(table()).getAllByRole('columnheader').map((h) => h.textContent)
  expect(within(section('Loads')).getByText('no DC result')).toBeTruthy()
  await runDc()
  expect(heads()).toEqual(['Load', 'I', 'Rail drop'])
  expect(within(table()).getByText('35.5 mV')).toBeTruthy()
  client.on('dc.result', dcWire({ return: RETURN }))
  await runDc()
  expect(heads()).toEqual(['Load', 'I', 'Rail drop', 'GND rise']) // informational: the budget is the rail drop's
  expect(within(section('Loads')).getByText(/rail drop only/)).toBeTruthy()
  client.on('dc.result', dcWire({ return: RETURN, budget_mode: 'rail+return', load_total_v: { U1: 0.0617 }, passed: false }))
  await runDc()
  expect(heads()).toEqual(['Load', 'I', 'Rail drop', 'GND rise', 'Total'])
  const total = within(table()).getByText('61.7 mV')
  expect(total.style.color).toBe('var(--fail-text)') // over the 59.5 mV budget
  expect(within(section('Loads')).getByText(/rail drop \+ GND rise/)).toBeTruthy()
})

test('the GND rise column and a selected load\'s GND rise carry the return\'s own provenance (final review I4)', async () => {
  await setup()
  const ret = { ...RETURN, converged: false, warnings: [{ text: 'GND return: default stackup', severity: 'unvalidated' }] }
  client.on('dc.result', dcWire({ return: ret }))
  mount()
  await runDc()
  const line = within(section('Loads')).getByLabelText('GND rise provenance')
  expect(line.textContent).toContain('own return')
  expect(line.textContent).toContain('✗ not converged')
  expect(line.textContent).toContain('UNVALIDATED')
  act(() => store.getState().select('part', 'U1'))
  const sel = within(section('Selection'))
  expect(sel.getByText('GND rise').parentElement!.textContent).toContain('✗ not converged')
  expect(sel.getByText('Worst drop').parentElement!.textContent).toContain('✓ converged')
})

test('with the GND return in the budget the cursor and the histogram say they show the rail drop alone (R9)', async () => {
  await setup()
  client.on('dc.result', dcWire({ return: RETURN, budget_mode: 'rail+return', load_total_v: { U1: 0.0617 } }))
  mount()
  await runDc()
  act(() => { store.getState().setCursor({ x: 5.5, y: 5.5, layer: 'In2.Cu' }) })
  expect(within(section('Cursor')).getByText(/rail drop only/)).toBeTruthy()
  expect(within(section('Distribution over plane area')).getByText('rail drop alone · the budget adds GND rise')).toBeTruthy()
})

test('a selected load shows its GND rise and the total with the return in the budget', async () => {
  await setup()
  client.on('dc.result', dcWire({ return: RETURN, budget_mode: 'rail+return', load_total_v: { U1: 0.0617 } }))
  mount()
  await runDc()
  act(() => store.getState().select('part', 'U1'))
  const sel = within(section('Selection'))
  expect(sel.getByText('GND rise').parentElement!.textContent).toContain('6.20 mV')
  expect(sel.getByText('Total').parentElement!.textContent).toContain('61.7 mV')
})

test('Confirm writes the body ESL as esl_body_h; a pending computed mount says why and is not confirmed by hand', async () => {
  await setup({ ...rail, computed_mount_l: true })
  const split: DecapGroup = { ...GROUP, esl_body: 2e-10, mounts: [3e-10, 3e-10, 3e-10, 3e-10], unconfirmed_fields: ['esr', 'esl_body', 'mount'] }
  client.onPdn(pdnWire([split], {
    mounts: [{ ref: 'C13', group: GROUP.name, mount_h: null, surface_h: null, via_h: null, dominant: null, formula: null, path_mm: null, error: 'not locally connected', used_in_pdn: false }],
    mount_validated: [true, 'ok'],
  }))
  mount()
  await runPdn()
  const pending = screen.getByRole('group', { name: 'Pending confirmation' })
  expect(within(pending).getByText(/body esl 200 pH/)).toBeTruthy()
  expect(within(pending).getByText(/mount L: C13 on the flat 0\.3 nH fallback/)).toBeTruthy()
  fireEvent.click(within(pending).getByRole('button', { name: 'Confirm' }))
  expect(rails()[0].decap).toEqual([{ name: GROUP.name, source: 'user', confirmed: true, esr_ohm: 0.003, esl_body_h: 2e-10 }])
})

test('a group whose only pending field is the computed mount has no Confirm and writes nothing', async () => {
  await setup({ ...rail, computed_mount_l: true })
  const onlyMount: DecapGroup = { ...GROUP, esl_body: 2e-10, mounts: [3e-10, 3e-10, 3e-10, 3e-10], unconfirmed_fields: ['mount'] }
  client.onPdn(pdnWire([onlyMount], { mount_validated: [false, 'case 2 off by 30 %'] }))
  mount()
  await runPdn()
  const pending = screen.getByRole('group', { name: 'Pending confirmation' })
  expect(within(pending).getByText(/mount L: its validation cases fail/)).toBeTruthy()
  expect(within(pending).queryByRole('button', { name: 'Confirm' })).toBeNull()
  expect(rails()[0].decap ?? []).toEqual([])
})

test('run quality shows LIVE for a live result and STALE once the live board is stale', async () => {
  await setup()
  mount()
  await runDc()
  const live = (stale: boolean) => act(() => { store.setState((s) => ({ dc: { ...s.dc, live: { sha256: 'a'.repeat(64), snapshotPath: '/s/x.zst', stale } } })) })
  live(false)
  expect(within(section('Run quality')).getByText('LIVE')).toBeTruthy()
  live(true)
  expect(within(section('Run quality')).getByText('STALE')).toBeTruthy()
  expect(within(section('Run quality')).queryByText('LIVE')).toBeNull()
})
