import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import { EngineError } from '../engine/rpc'
import type { Platform } from '../platform/platform'
import type { DecapGroup, Finding, MountRecord, Rail } from '../engine/types'
import { MARGIN, logScale } from '../plots/axes'
import { PdnView } from './PdnView'

// ---- stubs: 800 x 400 plot area, a recording 2D context (jsdom has no canvas backend) -------------------------------

const calls: { name: string; args: unknown[] }[] = []
function fakeCtx() {
  const state: Record<string, unknown> = {}
  return new Proxy(state, {
    get(t, p: string) {
      if (p in t) return t[p]
      if (p === 'measureText') return () => ({ width: 40 })
      if (p === 'createImageData') return (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h })
      return (...args: unknown[]) => { calls.push({ name: p, args }) }
    },
    set(t, p: string, v) { t[p] = v; return true },
  })
}
const saved: Record<string, PropertyDescriptor | undefined> = {}
beforeAll(() => {
  for (const k of ['clientWidth', 'clientHeight']) saved[k] = Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 400 })
  saved.ctx = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => fakeCtx() })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})
afterAll(() => {
  for (const k of ['clientWidth', 'clientHeight']) if (saved[k]) Object.defineProperty(HTMLElement.prototype, k, saved[k]!)
  if (saved.ctx) Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', saved.ctx)
  vi.unstubAllGlobals()
})
beforeEach(() => { calls.length = 0 })

// ---- fixture ---------------------------------------------------------------------------------------------------------

const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
const rail: Rail = {
  net: 'VDD', ref_net: 'GND', voltage: 0.85, ripple_pct: 3, budget_pct: 3, load_step_a: 3, fmax_hz: 100e6, temp_c: 20,
  source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }], port: { ref: 'U1' },
}
const GROUP: DecapGroup = {
  name: 'C10 group 22uF 0603', n: 4, c: 22e-6, esr: 0.003, esl: 5e-10, derate: 0.45, source: 'default',
  confirmed: false, unconfirmed_fields: ['esr', 'derate'], refs: ['C10', 'C11', 'C12', 'C13'], esl_body: null, mounts: [],
}
const OKGROUP: DecapGroup = { ...GROUP, name: 'C20 group 100nF', c: 1e-7, source: 'user', confirmed: true, unconfirmed_fields: [] }
const F = [1e5, 1e6, 1e7, 1e8, 1e9]
const finding = (over: Partial<Finding>): Finding => ({
  id: 'PDN-001', severity: 'fail', rule: 'PDN-TARGET', title: 't', why: 'w', fix: 'f', net: 'VDD', layer: null, at_mm: null,
  f_hz: null, value: null, limit: null, parts: [], vias: [], items: [], ...over,
})
const pdnWire = (over: Record<string, unknown> = {}) => ({
  f: F, z: [0.02, 0.004, 0.006, 0.009, 0.5], z_lo: [0.018, 0.0035, 0.005, 0.008, 0.4], z_hi: [0.022, 0.0045, 0.007, 0.01, 0.6],
  z_target: 0.0085, f_max: 100e6,
  markers: { M1: [1e5, 0.02], M2: [1e8, 0.009], M3: [1e9, 0.5] },
  unconfirmed: ['C10 group 22uF 0603'], warnings: [], decaps: [GROUP, OKGROUP],
  share: { VRM: [0.1, 0.2, 0.3, 0.4, 0.5], 'C10 group 22uF 0603': [0.9, 0.8, 0.1, 0.2, 0.3], 'C20 group 100nF': [0.1, 0.5, 0.6, 0.2, 0.1], 'Plane C': [0.0, 0.1, 0.9, 0.5, 0.2] },
  z_elem: { VRM: [0.1, 0.05, 0.02, 0.01, 0.02], 'C10 group 22uF 0603': [0.5, 0.05, 0.01, 0.1, 1], 'C20 group 100nF': [1, 0.1, 0.02, 0.03, 0.1] },
  findings: [], ...over,
})
const b64 = (a: number[]) => {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
const planeWire = (f_hz: number) => ({
  f_hz, x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 4, ny: 3, z_ohm: b64([1, 2, 3, 4, 5, 6, 7, 8, NaN, 10, 11, 12]), port_mm: [2, 1.5], z_port_ohm: 0.0081,
})

let client: FakeClient
let store: AppStore
async function setup(over: Record<string, unknown> = {}, opts: { run?: boolean; rail?: Rail } = {}) {
  client = new FakeClient()
  client.on('project.open', {
    path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', rails: [opts.rail ?? rail], overrides: {},
    board: { board_id: 'b1', layers: ['F.Cu'], nets: ['VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] },
  })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] }))
  client.on('nets.classify', () => [])
  client.on('pdn.run', pdnWire(over))
  client.on('pdn.planemap', (p: { f_hz: number }) => planeWire(p.f_hz))
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
  if (opts.run !== false) await act(async () => { await store.getState().runPdn() })
}
const mount = () => render(<StoreProvider store={store}><PdnView /></StoreProvider>)
const plot = () => screen.getByLabelText('Z(f) plot')
/** Page x of frequency f in the 800 x 400 stub. */
const xOfF = (f: number) => logScale(1e5, 1e9, MARGIN.l, 800 - MARGIN.r).toPx(f)
const hover = (f: number) => fireEvent.mouseMove(plot(), { clientX: xOfF(f), clientY: 100 })
const region = (name: string) => screen.getByRole('region', { name })

// ---- tests -----------------------------------------------------------------------------------------------------------

test('hover sets the cursor frequency to the nearest sample', async () => {
  await setup(); mount()
  hover(1.2e6)
  expect(store.getState().cursorF).toBe(1e6)
  hover(8e6)
  expect(store.getState().cursorF).toBe(1e7)
})

test('mouse leave keeps the last cursor', async () => {
  await setup(); mount()
  hover(1e6)
  fireEvent.mouseLeave(plot())
  expect(store.getState().cursorF).toBe(1e6)
})

test('Left and Right step the cursor one sample when the plot has focus', async () => {
  await setup(); mount()
  hover(1e6)
  plot().focus()
  fireEvent.keyDown(plot(), { key: 'ArrowRight' })
  expect(store.getState().cursorF).toBe(1e7)
  fireEvent.keyDown(plot(), { key: 'ArrowLeft' })
  fireEvent.keyDown(plot(), { key: 'ArrowLeft' })
  expect(store.getState().cursorF).toBe(1e5)
  fireEvent.keyDown(plot(), { key: 'ArrowLeft' }) // clamps at the first sample
  expect(store.getState().cursorF).toBe(1e5)
})

test('both toggles live in the plot header strip and the plot redraws without crashing', async () => {
  await setup(); mount()
  const strip = screen.getByRole('toolbar', { name: 'Plot options' })
  const band = within(strip).getByRole('checkbox', { name: 'Tolerance band' }) as HTMLInputElement
  const banks = within(strip).getByRole('checkbox', { name: 'Per-bank curves' }) as HTMLInputElement
  expect(band.checked && banks.checked).toBe(true)
  expect(screen.getByText('C20 group 100nF', { selector: '[data-legend] *' })).toBeTruthy() // legend of the per-bank curves
  fireEvent.click(banks)
  expect(banks.checked).toBe(false)
  expect(document.querySelector('[data-legend]')).toBeNull()
  fireEvent.click(band)
  expect(band.checked).toBe(false)
})

test('markers table lists M1, M2, M3, with interpretation text from the matching findings', async () => {
  await setup({
    findings: [
      finding({ rule: 'PDN-TARGET', f_hz: 1e5, title: '|Z| exceeds target from 100 kHz to 4.10 MHz', why: 'peaks at 20.0 mΩ at 100 kHz' }),
      finding({ rule: 'PDN-FMAX', f_hz: 1e8, title: '|Z| exceeds target at 100 MHz (top of the band)', why: 'At the upper edge of the band' }),
      finding({ rule: 'PDN-CAVITY', severity: 'warn', f_hz: 1e9, title: 'Plane cavity resonance at 1.00 GHz', why: 'The power/ground plane pair resonates' }),
    ],
  })
  mount()
  const t = screen.getByRole('table', { name: 'Markers' })
  expect(within(t).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Marker', 'Frequency', 'Interpretation'])
  const rows = within(t).getAllByRole('row').slice(1)
  expect(rows.map((r) => r.children[0].textContent)).toEqual(['M1', 'M2', 'M3'])
  expect(rows[0].children[1].textContent).toContain('100 kHz')
  expect(rows[0].children[1].textContent).toContain('20.0 mΩ') // the solved |Z| beside the frequency
  expect(rows[0].children[2].textContent).toContain('peaks at 20.0 mΩ at 100 kHz')
  expect(rows[1].children[2].textContent).toContain('At the upper edge of the band')
  expect(rows[2].children[2].textContent).toContain('The power/ground plane pair resonates')
})

test('markers table falls back to fixed interpretations without a matching finding', async () => {
  await setup(); mount()
  const rows = within(screen.getByRole('table', { name: 'Markers' })).getAllByRole('row').slice(1)
  expect(rows[0].children[2].textContent).toBe('worst point of the first band over target')
  expect(rows[1].children[2].textContent).toBe('|Z| at f_max')
  expect(rows[2].children[2].textContent).toBe('first plane cavity mode')
})

test('a null M1 shows not reached and a null M3 shows no plane', async () => {
  await setup({ markers: { M1: null, M2: [1e8, 0.009], M3: null } }); mount()
  const rows = within(screen.getByRole('table', { name: 'Markers' })).getAllByRole('row').slice(1)
  expect(rows[0].children[1].textContent).toBe('—')
  expect(rows[0].children[2].textContent).toContain('not reached')
  expect(rows[2].children[1].textContent).toBe('—')
  expect(rows[2].children[2].textContent).toContain('no plane')
})

test('markers table |Z| values carry the STALE tag and the UNVALIDATED tag', async () => {
  await setup({ warnings: [{ severity: 'unvalidated', text: 'VRM model is the default' }] }); mount()
  const t = screen.getByRole('table', { name: 'Markers' })
  expect(within(t).getAllByText('UNVALIDATED').length).toBeGreaterThan(0)
  expect(within(t).queryByText('STALE')).toBeNull()
  act(() => { store.getState().markBoardChanged() })
  expect(within(t).getAllByText('STALE').length).toBeGreaterThan(0)
})

test('unconfirmed decap row shows pending confirmation, confirmed rows do not', async () => {
  await setup(); mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Decap banks' }))
  const t = screen.getByRole('table', { name: 'Decap banks' })
  expect(within(t).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Decap bank', 'Qty', 'C', 'ESR', 'ESL', 'Body ESL', 'Mount L', 'Derate', 'Model source'])
  const rows = within(t).getAllByRole('row').slice(1)
  const row = (name: string) => rows.find((r) => r.textContent!.includes(name))!
  expect(row('C10 group').textContent).toContain('pending confirmation')
  expect(row('C10 group').children[1].textContent).toBe('4')
  expect(row('C10 group').children[2].textContent).toBe('22.0 µF')
  expect(row('C10 group').children[7].textContent).toBe('45 %')
  expect(row('C20 group').textContent).not.toContain('pending confirmation')
  expect(row('C20 group').textContent).toContain('user')
})

test('the VRM model shows pending confirmation when the result lists it', async () => {
  await setup({ unconfirmed: ['VRM model'], decaps: [OKGROUP] }); mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Decap banks' }))
  const vrm = within(screen.getByRole('table', { name: 'Decap banks' })).getAllByRole('row').find((r) => r.textContent!.includes('VRM'))!
  expect(vrm.textContent).toContain('pending confirmation')
})

test('cursor card shows f, |Z| and the margin to target, with provenance tags', async () => {
  await setup(); mount()
  expect(within(region('Cursor')).getByText(/Hover the plot/)).toBeTruthy()
  hover(1e6)
  const card = region('Cursor')
  expect(card.textContent).toContain('1.00 MHz')
  expect(card.textContent).toContain('4.00 mΩ')
  expect(card.textContent).toContain('4.50 mΩ under target')
  expect(within(card).queryByText('STALE')).toBeNull()
  expect(within(card).queryByText('UNVALIDATED')).toBeNull()
  hover(1e5)
  expect(region('Cursor').textContent).toContain('11.5 mΩ over target')
})

test('cursor card carries STALE and UNVALIDATED tags, as does the plane map caption', async () => {
  await setup({ warnings: [{ severity: 'unvalidated', text: 'VRM model is the default' }] }); mount()
  hover(1e6)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap).toBeDefined()) })
  act(() => { store.getState().markBoardChanged() })
  for (const name of ['Cursor', 'Plane map at cursor']) {
    expect(within(region(name)).getByText('UNVALIDATED')).toBeTruthy()
    expect(within(region(name)).getByText('STALE')).toBeTruthy()
  }
})

test('plane map card shows a same-size placeholder before any cursor, then draws nx*ny pixels', async () => {
  await setup(); mount()
  const card = region('Plane map at cursor')
  const box = within(card).getByTestId('planemap-box')
  expect(within(card).getByText(/Hover the plot/)).toBeTruthy()
  expect(card.querySelector('canvas')).toBeNull()
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap?.f_hz).toBe(1e7)) })
  expect(card.querySelector('canvas')).toBeTruthy()
  expect(within(card).getByTestId('planemap-box')).toBe(box) // same element, same size slot
  const put = calls.filter((c) => c.name === 'putImageData').at(-1)!
  expect((put.args[0] as ImageData).data.length).toBe(4 * 3 * 4)
  expect(card.textContent).toContain('rectangular approximation')
  expect(card.textContent).toContain('10.0 MHz')
  expect(card.textContent).toContain('8.10 mΩ')
  expect(card.querySelector('[data-port]')).toBeTruthy()
})

test('plane map card shows the engine message for a 1001 error such as no plane pair', async () => {
  await setup(); mount()
  client.fail('pdn.planemap', 1001, 'no plane pair for VDD/GND')
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(screen.getByText(/no plane pair for VDD\/GND/)).toBeTruthy()) })
  expect(region('Plane map at cursor').querySelector('canvas')).toBeNull()
  expect(EngineError).toBeDefined()
})

test('share bars at the cursor are sorted descending', async () => {
  await setup(); mount()
  hover(1e6)
  const bars = within(region('Share of current at cursor')).getAllByTestId('share-row')
  expect(bars.map((b) => b.getAttribute('data-name'))).toEqual(['C10 group 22uF 0603', 'C20 group 100nF', 'VRM', 'Plane C'].sort((a, b) => {
    const s: Record<string, number> = { VRM: 0.2, 'C10 group 22uF 0603': 0.8, 'C20 group 100nF': 0.5, 'Plane C': 0.1 }
    return s[b] - s[a]
  }))
  expect(bars[0].textContent).toContain('80')
})

test('target derivation: rail, ripple budget, load step, Z target and the valid-to frequency', async () => {
  await setup(); mount()
  const card = region('Target derivation')
  expect(card.textContent).toContain('0.850 V')
  expect(card.textContent).toContain('3 % = 25.5 mV')
  expect(card.textContent).toContain('3.00 A')
  expect(card.textContent).toContain('8.50 mΩ')
  expect(card.textContent).toContain('100 MHz')
  expect(card.textContent).toContain('rail f_max')
})

test('without a PDN result the view offers Run PDN, disabled while a run is in progress', async () => {
  await setup({}, { run: false }); mount()
  expect(screen.queryByLabelText('Z(f) plot')).toBeNull()
  const btn = screen.getByRole('button', { name: 'Run PDN' }) as HTMLButtonElement
  expect(btn.disabled).toBe(false)
  await act(async () => { fireEvent.click(btn) })
  expect(client.count('pdn.run')).toBe(1)
  await act(async () => { await vi.waitFor(() => expect(store.getState().pdn.result).toBeDefined()) })
})

test('Run PDN is disabled while running', async () => {
  await setup({}, { run: false }); mount()
  act(() => { store.setState({ running: 'dc' }) })
  expect((screen.getByRole('button', { name: 'Run PDN' }) as HTMLButtonElement).disabled).toBe(true)
})

test('a failed PDN run shows its error in the setup state', async () => {
  await setup({}, { run: false })
  client.fail('pdn.run', 1001, 'source U9 not found')
  mount()
  await act(async () => { await store.getState().runPdn() })
  expect(screen.getByText(/source U9 not found/)).toBeTruthy()
})

test('VRM row shows pending confirmation when unconfirmed includes VRM model', async () => {
  await setup({ unconfirmed: ['VRM model'], decaps: [OKGROUP] }); mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Decap banks' }))
  const rows = within(screen.getByRole('table', { name: 'Decap banks' })).getAllByRole('row')
  expect(rows.find((r) => r.textContent!.includes('VRM'))!.textContent).toContain('pending confirmation')
  expect(rows.find((r) => r.textContent!.includes('C20 group'))!.textContent).not.toContain('pending confirmation')
})

test('VRM row is confirmed when unconfirmed is an empty list', async () => {
  await setup({ unconfirmed: [], decaps: [OKGROUP] }); mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Decap banks' }))
  const rows = within(screen.getByRole('table', { name: 'Decap banks' })).getAllByRole('row')
  expect(rows.find((r) => r.textContent!.includes('VRM'))!.textContent).not.toContain('pending confirmation')
})

test('cursor card and markers show pending confirmation when a model is unconfirmed', async () => {
  await setup(); mount()
  hover(1e6)
  expect(within(region('Cursor')).getByText('pending confirmation')).toBeTruthy()
  const t = screen.getByRole('table', { name: 'Markers' })
  expect(within(t).getAllByText('pending confirmation')).toHaveLength(3)
})

test('cursor card and markers carry no pending confirmation when every model is confirmed', async () => {
  await setup({ unconfirmed: [], decaps: [OKGROUP] }); mount()
  hover(1e6)
  expect(within(region('Cursor')).queryByText('pending confirmation')).toBeNull()
  expect(within(screen.getByRole('table', { name: 'Markers' })).queryByText('pending confirmation')).toBeNull()
})

test('share card explains values above 100 % near anti-resonance', async () => {
  await setup(); mount()
  expect(within(region('Share of current at cursor')).getByText('|I element| / |I port|; above 100 % near anti-resonance, where current circulates between elements')).toBeTruthy()
})

test('Z target row shows its formula', async () => {
  await setup(); mount()
  const card = region('Target derivation')
  expect(card.textContent).toContain('8.50 mΩ')
  expect(within(card).getByText('V · ripple / ΔI')).toBeTruthy()
})

test('target derivation shows the rail as solved, with STALE, after the rail is edited (I11)', async () => {
  await setup(); mount()
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) })
  const card = region('Target derivation')
  expect(card.textContent).toContain('0.850 V')
  expect(card.textContent).not.toContain('0.900 V')
  expect(card.textContent).toContain('3 % = 25.5 mV')
  for (const k of ['Rail', 'Ripple budget', 'Load step', 'Z target', 'Valid to']) {
    const row = within(card).getByText(k).parentElement!
    expect(within(row).getByText('STALE')).toBeTruthy()
  }
})

test('target derivation rows carry UNVALIDATED from the result (I11)', async () => {
  await setup({ warnings: [{ severity: 'unvalidated', text: 'VRM model is the default' }] }); mount()
  const row = within(region('Target derivation')).getByText('Z target').parentElement!
  expect(within(row).getByText('UNVALIDATED')).toBeTruthy()
})

test('plane map lo/hi scale labels carry the provenance tags (I11)', async () => {
  await setup(); mount()
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap?.f_hz).toBe(1e7)) })
  act(() => { store.getState().markBoardChanged() })
  const lo = screen.getByTestId('planemap-lo'), hi = screen.getByTestId('planemap-hi')
  expect(lo.textContent).toContain('STALE')
  expect(hi.textContent).toContain('STALE')
  expect(lo.textContent).toMatch(/Ω/)
})

// ---- Task 14: split ESL in the decap table (R7) ---------------------------------------------------------------------

const mountRec = (ref: string, over: Partial<MountRecord> = {}): MountRecord => ({
  ref, group: 'C10 group 22uF 0603', mount_h: 3.2e-10, surface_h: 1.4e-10, via_h: 1.8e-10, dominant: 'via count', formula: 'f',
  path_mm: null, error: null, used_in_pdn: true, ...over,
})
const SPLIT: DecapGroup = {
  ...GROUP, esl: 5.2e-10, esl_body: 2e-10, mounts: [3.2e-10, 3.2e-10, 3.2e-10, 3e-10], unconfirmed_fields: ['esl_body', 'mount'],
}
const onRail: Rail = { ...rail, computed_mount_l: true }
const bankRow = (name = 'C10 group') => {
  fireEvent.click(screen.getByRole('tab', { name: 'Decap banks' }))
  return within(screen.getByRole('table', { name: 'Decap banks' })).getAllByRole('row').find((r) => r.textContent!.includes(name))!
}
const cell = (row: HTMLElement, col: number) => row.children[col] as HTMLElement

test('a part on the flat default reads "fallback" with its reason as the tooltip; pending fields are marked per field', async () => {
  const mounts = [mountRec('C10'), mountRec('C11'), mountRec('C12'),
    mountRec('C13', { mount_h: null, surface_h: null, via_h: null, error: 'not locally connected: nearest via 11.0 mm away (limit 10 mm)', used_in_pdn: false })]
  await setup({ decaps: [SPLIT], mounts, mount_validated: [true, 'ok'] }, { rail: onRail }); mount()
  const r = bankRow()
  expect((within(cell(r, 5)).getByRole('textbox') as HTMLInputElement).value).toBe('200')
  expect(cell(r, 5).textContent).toContain('pH')
  const m = cell(r, 6)
  expect(m.textContent).toBe('320 pH · 1 fallback') // the range covers the computed mounts only, not C13's 300 pH fallback
  expect(m.title).toContain('C13: not locally connected: nearest via 11.0 mm away (limit 10 mm)')
  expect(cell(r, 5).dataset.pending).toBe('true') // esl_body
  expect(m.dataset.pending).toBe('true') // mount
  expect(cell(r, 3).dataset.pending).toBe('false') // esr is confirmed here
})

test('computed mounts with no fallback read "computed"; a failed validation says so in the tooltip', async () => {
  await setup({ decaps: [{ ...SPLIT, mounts: [3e-10, 3.2e-10, 3.2e-10, 3.2e-10] }], mounts: [mountRec('C10', { mount_h: 3e-10 }), ...['C11', 'C12', 'C13'].map((x) => mountRec(x))], mount_validated: [false, 'case via-in-pad 31 % off'] }, { rail: onRail }); mount()
  const m = cell(bankRow(), 6)
  expect(m.textContent).toBe('300–320 pH computed')
  expect(m.title).toContain('validation cases fail: case via-in-pad 31 % off')
})

test('a total ESL override wins and shows as such; the computed mount is shown as not used', async () => {
  const total: DecapGroup = { ...GROUP, esl: 6e-10, esl_body: null, mounts: [], unconfirmed_fields: [], confirmed: true, source: 'user' }
  const r0: Rail = { ...onRail, decap: [{ name: 'C10 group 22uF 0603', esl_h: 6e-10, source: 'user' }] }
  await setup({ decaps: [total], mounts: ['C10', 'C11', 'C12', 'C13'].map((x) => mountRec(x, { used_in_pdn: false })), mount_validated: [true, 'ok'] }, { rail: r0 }); mount()
  const r = bankRow()
  expect(cell(r, 4).textContent).toBe('600 pH override')
  expect(cell(r, 5).textContent).toBe('—')
  expect(cell(r, 6).textContent).toBe('not used')
  expect(cell(r, 6).title).toContain('C10 320 pH')
})

test('with the switch off Body ESL and Mount L are not split', async () => {
  await setup(); mount()
  const r = bankRow()
  expect(cell(r, 5).textContent).toBe('—'); expect(cell(r, 6).textContent).toBe('—')
  expect(cell(r, 6).title).toMatch(/Use computed mounting L is off/)
})

test('the body ESL is entered and confirmed in the table as a user override (esl_body_h), marking the result stale', async () => {
  await setup({ decaps: [SPLIT], mounts: ['C10', 'C11', 'C12', 'C13'].map((x) => mountRec(x)), mount_validated: [true, 'ok'] }, { rail: { ...onRail, decap: [{ name: 'C10 group 22uF 0603', c_f: 2e-5 }] } }); mount()
  fireEvent.click(within(cell(bankRow(), 5)).getByRole('button', { name: 'Confirm body ESL of C10 group 22uF 0603' }))
  expect(store.getState().project!.rails[0].decap).toEqual([{ name: 'C10 group 22uF 0603', c_f: 2e-5, esl_body_h: 2e-10, source: 'user', confirmed: true }])
  expect(store.getState().pdn.stale).toBe(true)
  const input = within(cell(bankRow(), 5)).getByLabelText('Body ESL pH of C10 group 22uF 0603') as HTMLInputElement
  fireEvent.change(input, { target: { value: '450' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(store.getState().project!.rails[0].decap![0]).toMatchObject({ esl_body_h: 4.5e-10, source: 'user', confirmed: true })
  fireEvent.change(input, { target: { value: 'x' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(input.getAttribute('aria-invalid')).toBe('true')
  expect(store.getState().project!.rails[0].decap![0]).toMatchObject({ esl_body_h: 4.5e-10 })
})
