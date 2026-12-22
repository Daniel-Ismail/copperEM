import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import { EngineError } from '../engine/rpc'
import type { Platform } from '../platform/platform'
import type { DecapGroup, Finding, FullwaveResultWire, MountRecord, PdnPort, Rail } from '../engine/types'
import { MARGIN, logScale } from '../plots/axes'
import { LEGACY, mainLabel } from '../plots/curves'
import { FULLWAVE, SIGNOFF_FW } from '../plots/fullwave'
import { fakeFullwaveEstimate, fakeFullwaveResult, fakeWithCheck } from '../engine/fakeTransport'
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
async function setup(over: Record<string, unknown> = {}, opts: { run?: boolean; rail?: Rail; platform?: Platform; defaulted?: string[] } = {}) {
  client = new FakeClient()
  client.on('project.open', {
    path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', rails: [opts.rail ?? rail], overrides: {},
    board: { board_id: 'b1', layers: ['F.Cu'], nets: ['VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] },
    ...(opts.defaulted ? { plane_model_defaulted: opts.defaulted } : {}),
  })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] }))
  client.on('nets.classify', () => [])
  client.onPdn(pdnWire(over))
  client.on('pdn.planemap', (p: { f_hz: number }) => planeWire(p.f_hz))
  store = createAppStore(client.asClient(), opts.platform ?? platform)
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
  expect(within(region('Cursor')).getByText('UNVALIDATED')).toBeTruthy()
  expect(within(region('Cursor')).getByText('STALE')).toBeTruthy()
  // the plane map's value row is one compact pill (no wrapping), its title lists both
  const pill = within(region('Plane map at cursor')).getAllByText('STALE +1')
  expect(pill.some((e) => /STALE/.test(e.title) && /UNVALIDATED/.test(e.title))).toBe(true)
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
  expect(bars[0].textContent).toContain('0.80 A/A')
})

test('share is current per A of load at the sign-off port, never a percentage', async () => {
  await setup(plane()); mount()
  hover(1e5)
  const card = region('Share of current at cursor')
  // the unit and the port it refers to, even with the port selector on another port
  expect(card.textContent).toContain('A/A at U1')
  expect(card.textContent).toContain('per 1 A at the load, U1')
  const row = within(card).getAllByTestId('share-row').find((b) => b.getAttribute('data-name') === 'C10 group 22uF 0603')!
  expect(row.textContent).toContain('0.90 A/A')
  fireEvent.change(screen.getByRole('combobox', { name: 'Port' }), { target: { value: 'U5' } })
  expect(region('Share of current at cursor').textContent).toContain('at U1')
  expect(region('Share of current at cursor').textContent).not.toContain('%')
  // past 1 A/A is physical: parts ringing against each other
  act(() => { store.setState((s) => ({ pdn: { ...s.pdn, result: { ...s.pdn.result!, share: { ...s.pdn.result!.share, VRM: [1.63, 0.2, 0.3, 0.4, 0.5] } } } })) })
  expect(within(region('Share of current at cursor')).getAllByTestId('share-row').find((b) => b.getAttribute('data-name') === 'VRM')!.textContent).toContain('1.63 A/A')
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
  expect(client.count('pdn.start')).toBe(1)
  await act(async () => { await vi.waitFor(() => expect(store.getState().pdn.result).toBeDefined()) })
})

test('Run PDN is disabled while running', async () => {
  await setup({}, { run: false }); mount()
  act(() => { store.setState({ running: 'dc' }) })
  expect((screen.getByRole('button', { name: 'Run PDN' }) as HTMLButtonElement).disabled).toBe(true)
})

test('a failed PDN run shows its error in the setup state', async () => {
  await setup({}, { run: false })
  client.failPdn(1001, 'source U9 not found')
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

test('share card explains values above 1 A/A when parts ring against each other', async () => {
  await setup(); mount()
  const card = region('Share of current at cursor')
  expect(within(card).getByText('can sum past 1 when parts ring against each other')).toBeTruthy()
  expect(within(card).getByText('|I part| per 1 A at the load, U1')).toBeTruthy()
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

// ---- Task 22: plane-model curves, port selector, run quality, Touchstone, plane map per cavity ------------------------

const PORTS: PdnPort[] = [
  { name: 'U1', kind: 'load', ref: 'U1', at_mm: [2, 1.5], layer: 'F.Cu', n_vias: 4, connection: 'vias' },
  { name: 'C10', kind: 'decap', ref: 'C10', at_mm: [0.5, 0.5], layer: 'F.Cu', n_vias: 1, connection: 'vias' },
  { name: 'U3', kind: 'vrm', ref: 'U3', at_mm: [3.5, 2.5], layer: 'F.Cu', n_vias: 6, connection: 'vias' },
  { name: 'U5', kind: 'load', ref: 'U5', at_mm: [1, 1], layer: 'F.Cu', n_vias: 2, connection: 'vias' },
  { name: 'C40', kind: 'decap', ref: 'C40', at_mm: [1, 1], layer: 'B.Cu', n_vias: 1, connection: 'vias' },
]
const QUALITY = { h_mm: 1, h2_mm: 0.5, delta: 0.012, peak_shift: 0.002, converged: true, modes: 40, guard_err: 0.001, solve_s: 1.2, unknowns: 900 }
/** A result on the plane model: the legacy curve beside it, one other load port (U5). */
const plane = (over: Record<string, unknown> = {}) => ({
  model: '2d', ports: PORTS, effectiveness: [], quality: QUALITY, legacy_z: [0.03, 0.005, 0.008, 0.02, 0.9],
  other_loads: { U5: [0.01, 0.007, 0.006, 0.02, 0.3] }, plane_validated: [true, 'cases within tolerance'], fullwave: null, ...over,
})
const FW: FullwaveResultWire = fakeFullwaveResult('quick', {
  f: [1e6, 1e7, 1e8, 1e9], f_lo_hz: 2e6, z_fw: [0.0045, 0.0065, 0.01, 0.6], cells: 4.1e6,
  signoff: { f: [1e6, 1e7, 1e8, 1e9], z: [0.0045, 0.0065, 0.01, 0.6], z_lo: [0.004, 0.006, 0.009, 0.5], z_hi: [0.005, 0.007, 0.011, 0.7], source: ['2d', 'fullwave', 'fullwave', 'fullwave'] },
})
/** An estimate of the PDN job on screen (`p1`) whose default preset has 4.1 M cells and reaches 30 MHz. */
const ESTIMATE = { ...fakeFullwaveEstimate('quick'), cells: 4.1e6, f_lo_hz: 3e7 }
const sameDash = (a: unknown, b: readonly number[]) => JSON.stringify(a) === JSON.stringify(b)
const legend = () => document.querySelector('[data-legend]') as HTMLElement
const legendEntry = (label: string) => within(legend()).getByText(label).closest('[data-entry]') as HTMLElement
/** The fillRect calls that shade [f0, f1] across the plot (the full-wave band). */
const bandFills = (f0: number, f1: number) => calls.filter((c) => c.name === 'fillRect'
  && Math.abs((c.args[0] as number) - xOfF(f0)) < 0.5 && Math.abs((c.args[0] as number) + (c.args[2] as number) - xOfF(f1)) < 0.5)

const FWFULL: FullwaveResultWire = { ...FW, mode: 'full', used: true }

test('a quick check draws no full-wave curve or legend entry, a full one does', async () => {
  await setup(plane()); mount()
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, result: FW, forPdnJob: s.pdn.jobId, stale: false } })) })
  expect(within(legend()).queryByText(FULLWAVE.label)).toBeNull()
  expect(bandFills(2e6, 1e9)).toHaveLength(0)
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, result: FWFULL } })) })
  expect(within(legend()).getByText(FULLWAVE.label)).toBeTruthy()
  expect(bandFills(2e6, 1e9)).toHaveLength(1)
})

test('run quality shows no full-wave row for a result of another job; stale says STALE', async () => {
  await setup(plane()); mount()
  const q = region('Run quality')
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, estimate: ESTIMATE, result: FW, forPdnJob: 'p-other' } })) })
  expect(within(q).queryByText('Full-wave', { exact: true })).toBeNull()
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, forPdnJob: s.pdn.jobId, stale: true } })) })
  expect(within(q).getByText('Full-wave', { exact: true }).parentElement!.textContent).toContain('STALE')
})

test('renders legacy dashed and full-wave band', async () => {
  await setup(plane()); mount()
  // the legacy model's |Z| on the same f: a dashed A/B curve with its legend entry
  expect(legendEntry(LEGACY.label)).toBeTruthy()
  expect(LEGACY.label).toBe('Legacy (lumped + rectangle)')
  expect(calls.some((c) => c.name === 'setLineDash' && sameDash(c.args[0], LEGACY.dash))).toBe(true)
  expect(within(legend()).queryByText(FULLWAVE.label)).toBeNull() // no full-wave result yet
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, result: FWFULL, forPdnJob: s.pdn.jobId, stale: false } })) })
  // a current full-wave result: the band [f_lo, top] shaded and the curve over it only (its 1 MHz sample is below f_lo)
  expect(FULLWAVE.label).toBe('Full-wave (openEMS)')
  expect(bandFills(2e6, 1e9)).toHaveLength(1)
  expect(calls.some((c) => c.name === 'moveTo' && c.args[0] === xOfF(1e6))).toBe(false)
  expect(calls.some((c) => c.name === 'moveTo' && c.args[0] === xOfF(1e7))).toBe(true)
  expect(within(legendEntry(FULLWAVE.label)).queryByText('STALE')).toBeNull()
  // stale (the board or rail changed): the curve and its band are hidden, the legend says STALE
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, stale: true } })) })
  expect(calls.length).toBeGreaterThan(0)
  expect(bandFills(2e6, 1e9)).toHaveLength(0)
  expect(calls.some((c) => c.name === 'moveTo' && c.args[0] === xOfF(1e7))).toBe(false)
  expect(within(legendEntry(FULLWAVE.label)).getByText('STALE')).toBeTruthy()
  // a result of another PDN job is not this curve's
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, stale: false, forPdnJob: 'p-other' } })) })
  expect(within(legend()).queryByText(FULLWAVE.label)).toBeNull()
})

test('a legacy-model result (no model) has no legacy curve and no plane-model run quality', async () => {
  await setup(); mount()
  expect(within(legend()).queryByText(LEGACY.label)).toBeNull()
  expect(calls.some((c) => c.name === 'setLineDash' && sameDash(c.args[0], LEGACY.dash))).toBe(false)
  const q = region('Run quality')
  expect(within(q).getByText('Model').parentElement!.textContent).toContain('Legacy (lumped + rectangle)')
  for (const k of ['h', 'h/2', 'Convergence', 'Guard error', 'Unknowns']) expect(within(q).queryByText(k, { exact: true })).toBeNull()
  expect((screen.getByRole('combobox', { name: 'Port' }) as HTMLSelectElement).options).toHaveLength(1)
})

test('port selector switches curve', async () => {
  await setup(plane()); mount()
  const sel = within(screen.getByRole('toolbar', { name: 'Plot options' })).getByRole('combobox', { name: 'Port' }) as HTMLSelectElement
  // the load ports: the sign-off port first, marked
  expect([...sel.options].map((o) => o.textContent)).toEqual(['U1 · sign-off', 'U5'])
  expect(sel.value).toBe('U1')
  hover(1e6)
  expect(region('Cursor').textContent).toContain('4.00 mΩ')
  calls.length = 0
  fireEvent.change(sel, { target: { value: 'U5' } })
  expect(store.getState().pdnPort).toBe('U5')
  expect(sel.value).toBe('U5')
  // U5's |Z| is the curve, the cursor readout and the cursor card
  expect(region('Cursor').textContent).toContain('7.00 mΩ')
  expect(region('Cursor').textContent).toContain('U5')
  const texts = calls.filter((c) => c.name === 'fillText').map((c) => String(c.args[0]))
  expect(texts.some((t) => t.includes('7.00 mΩ'))).toBe(true)
  // markers, band and the legacy curve belong to the sign-off port
  expect(texts).not.toContain('M1')
  expect(calls.some((c) => c.name === 'setLineDash' && sameDash(c.args[0], LEGACY.dash))).toBe(false)
  expect(within(legend()).getByText(/^U5/)).toBeTruthy()
  fireEvent.change(sel, { target: { value: 'U1' } })
  expect(store.getState().pdnPort).toBeNull()
  expect(region('Cursor').textContent).toContain('4.00 mΩ')
})

test('the port selector tooltip says how the shown load port reaches the planes', async () => {
  const path: Partial<PdnPort> = { connection: 'path', n_vias: 0, path_mm: 20, path_r_ohm: 0.0221, path_l_h: 9.4e-9, entries: ['V3'], shared_with: ['C116', 'C117'] }
  const ports = PORTS.map((p) => (p.ref === 'U5' ? { ...p, ...path } : p))
  await setup(plane({ ports })); mount()
  const sel = () => screen.getByRole('combobox', { name: 'Port' }) as HTMLSelectElement
  expect(sel().title).toBe('through vias') // U1, the sign-off port
  fireEvent.change(sel(), { target: { value: 'U5' } })
  expect(sel().title).toBe('through 20.0 mm of copper (22.1 mΩ, 9.4 nH), shared with C116, C117')
  act(() => { store.setState((s) => ({ pdn: { ...s.pdn, result: { ...s.pdn.result!, ports: ports.map((p) => (p.ref === 'U5' ? { ...p, connection: 'on_plate' as const } : p)) } } })) })
  expect(sel().title).toBe('on its pad')
})

test('run quality shows h and converged', async () => {
  await setup(plane()); mount()
  const q = region('Run quality')
  const row = (k: string) => within(q).getByText(k, { exact: true }).parentElement!.textContent!
  expect(row('Model')).toContain('2D plane model')
  expect(row('h')).toContain('1 mm')
  expect(row('h/2')).toContain('0.5 mm')
  expect(row('Δ |Z|')).toContain('1.20 %')
  expect(row('Δ |Z|')).toContain('peak 0.20 %')
  expect(row('Convergence')).toContain('✓ converged')
  expect(row('Guard error')).toContain('0.10 %')
  expect(row('Guard error')).toContain('40 modes')
  expect(row('Unknowns')).toContain('900')
  expect(row('Solve time')).toContain('1.20 s')
  expect(within(q).queryByText('Full-wave', { exact: true })).toBeNull()
  // the full-wave mesh (the estimate's cells) and f_lo (the result's) once there are any
  act(() => {
    store.setState((s) => ({ fullwave: { ...s.fullwave, estimate: ESTIMATE, result: FW, forPdnJob: s.pdn.jobId } }))
  })
  expect(row('Full-wave')).toContain('4.10 M cells')
  expect(row('Full-wave')).toContain('f_lo 2.00 MHz')
})

test('a plane model that did not converge says so in run quality', async () => {
  await setup(plane({ quality: { ...QUALITY, converged: false, h2_mm: null, modes: 0, guard_err: 0 } })); mount()
  const q = region('Run quality')
  const row = (k: string) => within(q).getByText(k, { exact: true }).parentElement!.textContent!
  expect(row('Convergence')).toContain('✗ not converged')
  expect(row('h/2')).toContain('—')
  expect(row('Guard error')).toContain('direct solves')
})

test('touchstone export calls pdn.touchstone', async () => {
  const asked: string[] = []
  const p: Platform = { ...platform, saveFileDialog: async (kind) => { asked.push(kind); return '/o/vdd' } }
  await setup(plane(), { platform: p })
  client.on('pdn.touchstone', (q: { path: string }) => ({ path: `${q.path}.s5p`, ports: PORTS }))
  mount()
  const btn = screen.getByRole('button', { name: 'Export Touchstone…' })
  await act(async () => { fireEvent.click(btn) })
  await act(async () => { await vi.waitFor(() => expect(client.count('pdn.touchstone')).toBe(1)) })
  expect(asked).toEqual(['touchstone'])
  expect(client.last('pdn.touchstone').params).toEqual({ job_id: store.getState().pdn.jobId, path: '/o/vdd' })
  expect(store.getState().log.some((l) => l.text.includes('/o/vdd.s5p'))).toBe(true)
  // the engine's refusal (here: a direct-swept run that did not keep every frequency) is shown, never swallowed
  const refusal = "job 'p1': its Z_board was swept with direct solves and only 12 of its 529 frequencies are held (128 MB per mesh): " +
    'the others would be plane solves, so no Touchstone file is written. Running it again does not help: it keeps the same frequencies'
  client.fail('pdn.touchstone', -32602, refusal)
  await act(async () => { fireEvent.click(btn) })
  await act(async () => { await vi.waitFor(() => expect(store.getState().notice).not.toBeNull()) })
  expect(store.getState().notice).toEqual({ title: 'Export Touchstone', text: refusal })
  expect(store.getState().log.at(-1)).toMatchObject({ level: 'error' })
  // a cancelled save dialog asks the engine nothing
  const n = client.count('pdn.touchstone')
  p.saveFileDialog = async () => null
  await act(async () => { fireEvent.click(btn) })
  expect(client.count('pdn.touchstone')).toBe(n)
})

const cavityWire = (cavity: string, nx: number, ny: number, vals: number[], ports_mm: { name: string; at_mm: [number, number] }[]) => ({
  cavity, x0_mm: 0, y0_mm: 0, h_mm: 1, nx, ny, z_ohm: b64(vals), port_mm: [2, 1.5] as [number, number], z_port_ohm: 50, ports_mm,
})

test('planemap cavity selector', async () => {
  await setup(plane())
  client.on('pdn.planemap', (p: { f_hz: number }) => {
    const a = cavityWire('In1.Cu/In2.Cu', 4, 3, [1, 2, 3, 4, 5, 6, 7, 8, NaN, 10, 11, 12],
      [{ name: 'U1', at_mm: [2, 1.5] }, { name: 'C10', at_mm: [0.5, 0.5] }, { name: 'U3', at_mm: [3.5, 2.5] }])
    const b = cavityWire('In3.Cu/B.Cu', 5, 2, [1, 1, 2, 2, 3, 3, 4, 4, 5, 5], [{ name: 'C40', at_mm: [1, 1] }])
    const { cavity: _c, ports_mm: _p, ...top } = a
    return { f_hz: p.f_hz, ...top, maps: [a, b] }
  })
  mount()
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap?.f_hz).toBe(1e7)) })
  const card = region('Plane map at cursor')
  const sel = within(card).getByRole('combobox', { name: 'Cavity' }) as HTMLSelectElement
  expect([...sel.options].map((o) => o.textContent)).toEqual(['In1.Cu/In2.Cu', 'In3.Cu/B.Cu'])
  const marks = () => [...card.querySelectorAll('[data-port]')].map((e) => [e.getAttribute('data-port'), e.getAttribute('data-kind')]).sort()
  // each marker's kind from the result's ports, by name: decap hollow circle, load filled square, VRM triangle
  expect(marks()).toEqual([['C10', 'decap'], ['U1', 'load'], ['U3', 'vrm']])
  expect(card.querySelector('[data-port="C10"] circle')!.getAttribute('fill')).toBe('none')
  expect(card.querySelector('[data-port="U1"] rect')!.getAttribute('fill')).not.toBe('none')
  expect(card.querySelector('[data-port="U3"] polygon')).toBeTruthy()
  let put = calls.filter((c) => c.name === 'putImageData').at(-1)!
  expect((put.args[0] as ImageData).data.length).toBe(4 * 4 * 3)
  // the colour scale spans the cells only: |Z| at the pads (50 Ω, through the via branches) is shown apart, so labelled
  expect(screen.getByTestId('planemap-hi').textContent).toContain('12.0 Ω')
  expect(card.textContent).toContain('at the pads')
  expect(card.textContent).toContain('50.0 Ω')
  expect(card.textContent).not.toContain('rectangular approximation')
  fireEvent.change(sel, { target: { value: 'In3.Cu/B.Cu' } })
  put = calls.filter((c) => c.name === 'putImageData').at(-1)!
  expect((put.args[0] as ImageData).data.length).toBe(4 * 5 * 2)
  expect(marks()).toEqual([['C40', 'decap']])
  expect(screen.getByTestId('planemap-hi').textContent).toContain('5.00 Ω')
})

test('a plane-model cavity with no ports draws no markers and says so', async () => {
  await setup(plane())
  client.on('pdn.planemap', (p: { f_hz: number }) => {
    const a = cavityWire('In1.Cu/In2.Cu', 4, 3, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], [{ name: 'U1', at_mm: [2, 1.5] }])
    const b = cavityWire('In3.Cu/B.Cu', 5, 2, [1, 1, 2, 2, 3, 3, 4, 4, 5, 5], [])
    const { cavity: _c, ports_mm: _p, ...top } = a
    return { f_hz: p.f_hz, ...top, maps: [a, b] }
  })
  mount()
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap?.f_hz).toBe(1e7)) })
  const card = region('Plane map at cursor')
  expect(card.querySelectorAll('[data-port]')).toHaveLength(1)
  expect(within(card).queryByText('no port in this cavity')).toBeNull()
  fireEvent.change(within(card).getByRole('combobox', { name: 'Cavity' }), { target: { value: 'In3.Cu/B.Cu' } })
  expect(card.querySelectorAll('[data-port]')).toHaveLength(0)
  expect(within(card).getByText('no port in this cavity')).toBeTruthy()
})

test('the Z at the pads row cannot wrap and does not claim to be above the scale', async () => {
  await setup(plane({ plane_validated: [false, 'x'] }))
  client.on('pdn.planemap', (p: { f_hz: number }) => {
    const a = cavityWire('In1.Cu/In2.Cu', 4, 3, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], [{ name: 'U1', at_mm: [2, 1.5] }])
    const { cavity: _c, ports_mm: _p, ...top } = a
    return { f_hz: p.f_hz, ...top, maps: [a] }
  })
  mount()
  hover(1e7)
  await act(async () => { await vi.waitFor(() => expect(store.getState().planemap).toBeTruthy()) })
  const row = within(region('Plane map at cursor')).getByText(/Z at the pads/).parentElement!
  expect(row.hasAttribute('data-nowrap')).toBe(true)
  expect(row.style.flexWrap).not.toBe('wrap')
  expect(row.getAttribute('title')).toContain('Includes the via and pad branches, so it is not on the colour scale')
  expect(row.getAttribute('title')).not.toContain('above any plane cell')
})

test('the plane-model note shows until dismissed, and Dismiss records it with the project', async () => {
  await setup(plane(), { defaulted: ['VDD'] }); mount()
  const note = screen.getByRole('note', { name: 'Plane model note' })
  expect(note.textContent).toContain('PDN numbers now come from the plane model; the legacy curve is shown for comparison')
  expect(note.textContent).toContain('VDD')
  fireEvent.click(within(note).getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryByRole('note', { name: 'Plane model note' })).toBeNull()
  expect(store.getState().planeModelDefaulted).toEqual([])
  expect(store.getState().view3d.extra.plane_note_shown).toBe(true)
  expect(store.getState().project!.dirty).toBe(true)
})

test('the dock has a fourth tab, Full-wave check, with the check in it', async () => {
  await setup(plane())
  client.on('pdn.fullwave.locate', { found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' })
  mount()
  const tabs = screen.getAllByRole('tab').map((t) => t.textContent)
  expect(tabs.slice(-4)).toEqual(['Markers', 'Decap banks', 'Decap effectiveness', 'Full-wave check'])
  await act(async () => { fireEvent.click(screen.getByRole('tab', { name: 'Full-wave check' })) })
  expect(screen.getByRole('region', { name: 'Full-wave setup' })).toBeTruthy()
  expect(screen.getByRole('region', { name: 'Full-wave result' })).toBeTruthy()
  expect(screen.getByLabelText('openEMS status').textContent).toContain('v0.37.0')
})

// ---- fix round 1: a full-wave check applied to the sign-off (spec §7.3, R23.5) -----------------------------------------

/** The polylines the plot stroked or filled: each moveTo and the lineTo calls after it. */
function polylines(): [number, number][][] {
  const out: [number, number][][] = []
  for (const c of calls) {
    if (c.name === 'moveTo') out.push([[c.args[0] as number, c.args[1] as number]])
    else if (c.name === 'lineTo' && out.length) out[out.length - 1].push([c.args[0] as number, c.args[1] as number])
  }
  return out
}
/**
 * The |Z| of the polylines on the result's frequencies F, read through the y axis (log |Z|) that `known` (|Z| on F, a curve
 * the plot draws) fixes: every polyline through F's x positions as |Z| per point.
 */
function curvesOnF(known: number[]): number[][] {
  const xs = F.map(xOfF)
  const onF = polylines().filter((p) => p.length === F.length && p.every(([x], i) => Math.abs(x - xs[i]) < 1e-6))
  const lz = known.map(Math.log)
  const ref = onF.find((p) => Math.abs((p[1][1] - p[0][1]) * (lz[4] - lz[0]) - (p[4][1] - p[0][1]) * (lz[1] - lz[0])) < 1e-6)
  if (!ref) return []
  const k = (ref[1][1] - ref[0][1]) / (lz[1] - lz[0]), a = ref[0][1] - k * lz[0]
  return onF.map((p) => p.map(([, y]) => Number(Math.exp((y - a) / k).toPrecision(3))))
}
const Z2D = [0.02, 0.004, 0.006, 0.009, 0.5]

test('a full check applied: the sign-off curve is drawn beside the 2D and full-wave curves, the markers on it', async () => {
  await setup(plane()); mount()
  const base = store.getState().pdn.result!
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, result: FWFULL, forPdnJob: s.pdn.jobId, stale: false, applied: fakeWithCheck(base, FWFULL) } })) })
  // three curves, each its own legend entry: the 2D model, the full-wave and the sign-off curve (the worse of the two)
  expect(legendEntry(mainLabel('U1', '2d'))).toBeTruthy()
  expect(legendEntry(FULLWAVE.label)).toBeTruthy()
  expect(SIGNOFF_FW.label).toBe('Sign-off: worse of 2D and full-wave')
  expect(legendEntry(SIGNOFF_FW.label)).toBeTruthy()
  // the 2D curve and the sign-off curve are both drawn on the result's frequencies: from f_lo (2 MHz) up the sign-off is
  // the full-wave's where it is worse (10 MHz, 100 MHz, 1 GHz)
  const drawn = curvesOnF(Z2D)
  expect(drawn).toContainEqual(Z2D)
  expect(drawn).toContainEqual([0.02, 0.004, 0.0065, 0.01, 0.6])
  // the markers are the sign-off curve's: M2 at f_max is the full-wave's 10.0 mΩ
  fireEvent.click(screen.getByRole('tab', { name: 'Markers' }))
  const m2 = within(screen.getByRole('table', { name: 'Markers' })).getByText('M2').closest('tr')!
  expect(m2.textContent).toContain('10.0 mΩ')
  hover(1e8)
  expect(region('Cursor').textContent).toContain('10.0 mΩ')
  // stale: not applied, back to the 2D curve and markers; the sign-off entry goes
  calls.length = 0
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, stale: true } })) })
  expect(within(legend()).queryByText(SIGNOFF_FW.label)).toBeNull()
  expect(curvesOnF(Z2D)).not.toContainEqual([0.02, 0.004, 0.0065, 0.01, 0.6])
  expect(within(screen.getByRole('table', { name: 'Markers' })).getByText('M2').closest('tr')!.textContent).toContain('9.00 mΩ')
})

test('a quick check applied draws no sign-off curve of its own: the 2D curve signs off', async () => {
  await setup(plane()); mount()
  const base = store.getState().pdn.result!
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, result: FW, forPdnJob: s.pdn.jobId, stale: false, applied: fakeWithCheck(base, FW) } })) })
  expect(within(legend()).queryByText(SIGNOFF_FW.label)).toBeNull()
  expect(legendEntry(mainLabel('U1', '2d'))).toBeTruthy()
})

test('run quality before a result shows the selected preset\'s cells and f_lo', async () => {
  await setup(plane()); mount()
  const q = region('Run quality')
  const row = (k: string) => within(q).getByText(k, { exact: true }).parentElement!.textContent!
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, estimate: fakeFullwaveEstimate('quick', 2700, { job_id: s.pdn.jobId }) } })) })
  expect(row('Full-wave')).toContain('2.61 M cells') // Standard, the default
  expect(row('Full-wave')).toContain('f_lo 11.8 MHz')
  act(() => { store.getState().pickFullwavePreset('fine') })
  expect(row('Full-wave')).toContain('8.90 M cells')
  expect(row('Full-wave')).toContain('f_lo 26.1 MHz')
})
