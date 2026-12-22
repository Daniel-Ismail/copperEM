import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../../store/fakeClient'
import { createAppStore, type AppStore } from '../../store/store'
import { StoreProvider } from '../../store/context'
import type { Platform } from '../../platform/platform'
import type { DecapGroup, EffectivenessRow, PdnPort, Rail } from '../../engine/types'
import { DecapEffectiveness } from './DecapEffectiveness'

const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
const rail: Rail = {
  net: 'VDD', ref_net: 'GND', voltage: 0.85, ripple_pct: 3, budget_pct: 3, load_step_a: 3, fmax_hz: 100e6, temp_c: 20,
  source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }], port: { ref: 'U1' },
}
const group = (name: string, c: number, refs: string[]): DecapGroup => ({
  name, n: refs.length, c, esr: 0.003, esl: 5e-10, derate: 0.45, source: 'default', confirmed: true, unconfirmed_fields: [], refs, esl_body: null, mounts: [],
})
const ROWS: EffectivenessRow[] = [
  { ref: 'C10', dist_mm: 4, l_eff_h: 120e-12, share: 0.82, dz_removed_ohm: 0.0021 },
  { ref: 'C40', dist_mm: 1.5, l_eff_h: 60e-12, share: 1.63, dz_removed_ohm: null },
  { ref: 'C20', dist_mm: 9, l_eff_h: 300e-12, share: 0.3, dz_removed_ohm: -0.0004 },
]
const port = (ref: string, over: Partial<PdnPort> = {}): PdnPort => ({
  name: ref, kind: 'decap', ref, at_mm: [1, 1], layer: 'F.Cu', n_vias: 2, connection: 'vias', ...over,
})
const PATH: Partial<PdnPort> = {
  n_vias: 0, connection: 'path', path_mm: 20, path_r_ohm: 0.0221, path_l_h: 9.4e-9, entries: ['V3'], shared_with: ['C116', 'C117'],
}
const PORTS: PdnPort[] = [port('C10'), port('C40', { connection: 'on_plate', n_vias: 0 }), port('C20', PATH)]
const PATH_TEXT = 'through 20.0 mm of copper (22.1 mΩ, 9.4 nH), shared with C116, C117'
const F = [1e5, 1e6, 1e7, 1e8, 1e9]
const wire = (over: Record<string, unknown> = {}) => ({
  f: F, z: [0.02, 0.004, 0.006, 0.009, 0.5], z_lo: F.map(() => 0.01), z_hi: F.map(() => 0.6), z_target: 0.0085, f_max: 100e6,
  markers: { M1: [1e6, 0.004], M2: [1e8, 0.009], M3: null }, unconfirmed: [], warnings: [],
  decaps: [group('22uF 0603', 22e-6, ['C10']), group('100nF', 1e-7, ['C20', 'C40'])],
  share: {}, z_elem: { VRM: F.map(() => 0.1) }, findings: [],
  model: '2d', ports: PORTS, effectiveness: ROWS, quality: null, legacy_z: null, other_loads: {}, plane_validated: null, fullwave: null, ...over,
})
let store: AppStore
async function setup(over: Record<string, unknown> = {}) {
  const client = new FakeClient()
  client.on('project.open', {
    path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', rails: [rail], overrides: {},
    board: { board_id: 'b1', layers: ['F.Cu'], nets: ['VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] },
  })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] }))
  client.on('nets.classify', () => [])
  client.on('pdn.planemap', () => { throw new Error('no map') })
  client.onPdn(wire(over))
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
  await act(async () => { await store.getState().runPdn() })
}
const mount = () => render(<StoreProvider store={store}><DecapEffectiveness r={store.getState().pdn.result!} /></StoreProvider>)
const table = () => screen.getByRole('table', { name: 'Decap effectiveness' })
const body = () => within(table()).getAllByRole('row').slice(1)
const col = (i: number) => body().map((r) => r.children[i].textContent)
const header = (name: RegExp) => within(table()).getByRole('columnheader', { name })

afterEach(() => { vi.useRealTimers() })

test('columns, one row per decap port, value from the bank, null dz is a dash, share is A/A with no percent', async () => {
  await setup(); mount()
  expect(within(table()).getAllByRole('columnheader').map((h) => h.textContent?.replace(/[▲▼]/g, '').trim()))
    .toEqual(['Ref', 'Value', 'Distance (mm)', 'L_eff to load (pH)', 'Share (A/A)', 'ΔZ max if removed (mΩ)', 'Connection'])
  // final review I1: the change of the band's worst |Z|, not |Z| at M1
  expect(header(/ΔZ max/).title).toBe('Change of the worst |Z| in band (up to f_max) with the part removed; positive: the part helps')
  expect(body()).toHaveLength(3)
  expect(col(0)).toEqual(['C40', 'C10', 'C20']) // default: L_eff ascending
  expect(col(1)).toEqual(['100 nF', '22.0 µF', '100 nF'])
  expect(col(4)).toEqual(['1.63', '0.82', '0.30'])
  expect(col(5)).toEqual(['—', '+2.10', '-0.400'])
  expect(table().textContent).not.toContain('%')
  expect(screen.getByRole('table', { name: 'Decap effectiveness' }).closest('[data-decap-eff]')!.textContent).toContain('A/A at U1')
})

test('the Connection column: short text, the full text in the cell title', async () => {
  await setup(); mount()
  expect(col(0)).toEqual(['C40', 'C10', 'C20'])
  expect(col(6)).toEqual(['on plate', 'vias', 'path 20.0 mm'])
  expect(body().map((r) => (r.children[6] as HTMLElement).title)).toEqual(['on its pad', 'through vias', PATH_TEXT])
  fireEvent.click(header(/Connection/)) // vias, on plate, then paths by length
  expect(col(6)).toEqual(['vias', 'on plate', 'path 20.0 mm'])
})

test('a part with no port in the result has a dash for its connection', async () => {
  await setup({ ports: [] }); mount()
  expect(col(6)).toEqual(['—', '—', '—'])
})

test('sorts by L_eff', async () => {
  await setup(); mount()
  expect(header(/L_eff/).getAttribute('aria-sort')).toBe('ascending')
  expect(col(3)).toEqual(['60.0', '120', '300'])
  fireEvent.click(header(/L_eff/))
  expect(header(/L_eff/).getAttribute('aria-sort')).toBe('descending')
  expect(col(0)).toEqual(['C20', 'C10', 'C40'])
  fireEvent.click(header(/Distance/)) // a new column starts ascending
  expect(col(0)).toEqual(['C40', 'C10', 'C20'])
  fireEvent.click(header(/Share/))
  fireEvent.click(header(/Share/))
  expect(col(0)).toEqual(['C40', 'C10', 'C20'])
  fireEvent.click(header(/^Value/))
  expect(col(1)).toEqual(['100 nF', '100 nF', '22.0 µF'])
  fireEvent.click(header(/^Ref/))
  expect(col(0)).toEqual(['C10', 'C20', 'C40'])
})

test('row click selects part', async () => {
  await setup(); mount()
  fireEvent.click(body()[1]) // C10
  expect(store.getState().selection.parts).toEqual(['C10'])
  expect(body()[1].getAttribute('aria-selected')).toBe('true')
  expect(body()[0].getAttribute('aria-selected')).toBe('false')
  fireEvent.click(body()[0])
  expect(store.getState().selection.parts).toEqual(['C40'])
})

test('legacy result shows Needs the plane model', async () => {
  await setup({ model: undefined, effectiveness: [] }); mount()
  expect(screen.getByText('Needs the plane model')).toBeTruthy()
  expect(screen.queryByRole('table', { name: 'Decap effectiveness' })).toBeNull()
})

// ---- share follows the cursor --------------------------------------------------------------------------------------

const answer = (f_hz: number, k: number, note: string | null = null) =>
  ({ f_hz, effectiveness: ROWS.map((r) => ({ ...r, share: r.share * k })), note })
function deferred<T>() {
  let resolve!: (v: T) => void, reject!: (e: unknown) => void
  const promise = new Promise<T>((a, b) => { resolve = a; reject = b })
  return { promise, resolve, reject }
}
const cursor = (f: number) => act(() => { store.getState().setCursorF(f) })
const flush = async (ms = 130) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms) }) }

test('with no cursor the rows show their own share and say at M1', async () => {
  await setup(); mount()
  expect(screen.getByTestId('decap-eff-caption').textContent).toContain('at M1 1.00 MHz')
})

test('share follows cursor', async () => {
  await setup(); mount()
  vi.useFakeTimers()
  const calls: number[] = []
  const d = new Map<number, ReturnType<typeof deferred<ReturnType<typeof answer>>>>()
  store.setState({
    pdnEffectiveness: (f: number) => { calls.push(f); const x = deferred<ReturnType<typeof answer>>(); d.set(f, x); return x.promise },
  } as never)
  cursor(1e5); cursor(1e6); cursor(1e7) // a burst: one call, for the last cursor, after the debounce
  expect(calls).toEqual([])
  await flush(100)
  expect(calls).toEqual([])
  await flush(40)
  expect(calls).toEqual([1e7])
  cursor(1e8); await flush()
  expect(calls).toEqual([1e7, 1e8])
  // the older answer arrives after the newer one: it is dropped
  await act(async () => { d.get(1e8)!.resolve(answer(1e8, 2, 'nearest frequency 100 MHz')) })
  expect(col(4)).toEqual(['3.26', '1.64', '0.60'])
  await act(async () => { d.get(1e7)!.resolve(answer(1e7, 3)) })
  expect(col(4)).toEqual(['3.26', '1.64', '0.60'])
  expect(screen.getByTestId('decap-eff-caption').textContent).toContain('at 100 MHz')
  expect(screen.getByTestId('decap-eff-caption').textContent).toContain('nearest frequency 100 MHz')
  // only the Share column changes
  expect(col(3)).toEqual(['60.0', '120', '300'])
  expect(col(5)).toEqual(['—', '+2.10', '-0.400'])
})

test('a failed share call logs once, keeps the last good values and says so', async () => {
  await setup(); mount()
  vi.useFakeTimers()
  let n = 0
  store.setState({
    pdnEffectiveness: async (f: number) => { if (++n === 1) return answer(f, 2); throw new Error('boom') },
  } as never)
  cursor(1e7); await flush()
  expect(col(4)).toEqual(['3.26', '1.64', '0.60'])
  const lines = () => store.getState().log.filter((l) => l.text.includes('boom')).length
  cursor(1e8); await flush()
  cursor(1e9); await flush()
  expect(col(4)).toEqual(['3.26', '1.64', '0.60'])
  expect(lines()).toBe(1)
  const cap = screen.getByTestId('decap-eff-caption')
  expect(cap.textContent).toContain('at 10.0 MHz')
  expect(cap.textContent).toContain('update failed')
})

test('a stale result carries the STALE tag', async () => {
  await setup(); mount()
  expect(within(screen.getByTestId('decap-eff-caption')).queryByText('STALE')).toBeNull()
  act(() => { store.getState().markBoardChanged() })
  expect(within(screen.getByTestId('decap-eff-caption')).getByText('STALE')).toBeTruthy()
})

test('header units keep their case: mΩ, pH, mm, A/A are not uppercased', async () => {
  await setup(); mount()
  const heads = within(table()).getAllByRole('columnheader')
  const units = heads.map((h) => h.querySelector('[data-unit]')).filter((u): u is Element => u !== null)
  expect(units.map((u) => u.textContent)).toEqual(['(mm)', '(pH)', '(A/A)', '(mΩ)'])
  for (const u of units) expect((u as HTMLElement).style.textTransform).toBe('none')
  const text = within(table()).getAllByRole('columnheader').map((h) => h.textContent).join('|')
  for (const t of ['mΩ', 'pH', 'mm', 'A/A']) expect(text).toContain(t)
})

test('every cell carries a title tooltip with its full text; a missing ΔZ says why', async () => {
  await setup(); mount()
  for (const r of body()) for (const td of Array.from(r.children)) {
    if (r.getAttribute('data-ref') === 'C40' && td === r.children[5]) continue
    if (td === r.children[6]) continue // the Connection cell's title is the long text
    expect((td as HTMLElement).title).toBe(td.textContent)
  }
  const missing = body().find((r) => r.getAttribute('data-ref') === 'C40')!.children[5] as HTMLElement
  expect(missing.textContent).toBe('—')
  expect(missing.title).toBe('Not computed: the run kept no Z_board up to f_max')
})

test('a part with no conductive path to the load (l_eff_h null) shows a dash with a title and sorts last both ways', async () => {
  const rows: EffectivenessRow[] = [...ROWS, { ref: 'C44', dist_mm: 2, l_eff_h: null, share: 0, dz_removed_ohm: 0 }]
  await setup({ effectiveness: rows }); mount()
  expect(col(0)).toEqual(['C40', 'C10', 'C20', 'C44']) // default: L_eff ascending, the missing loop last
  const cell = body().find((r) => r.getAttribute('data-ref') === 'C44')!.children[3] as HTMLElement
  expect(cell.textContent).toBe('—')
  expect(cell.title).toBe('no conductive path to the load in the plane model')
  fireEvent.click(header(/L_eff/))
  expect(header(/L_eff/).getAttribute('aria-sort')).toBe('descending')
  expect(col(0)).toEqual(['C20', 'C10', 'C40', 'C44']) // still last
  expect(col(3)).toEqual(['300', '120', '60.0', '—'])
  fireEvent.click(header(/Distance/)) // other columns sort it as any row
  expect(col(0)).toEqual(['C40', 'C44', 'C10', 'C20'])
})

test('clearing the cursor returns to the rows own share and drops an in-flight answer', async () => {
  await setup(); mount()
  vi.useFakeTimers()
  const d = new Map<number, ReturnType<typeof deferred<ReturnType<typeof answer>>>>()
  store.setState({
    pdnEffectiveness: (f: number) => { const x = deferred<ReturnType<typeof answer>>(); d.set(f, x); return x.promise },
  } as never)
  cursor(1e7); await flush()
  await act(async () => { d.get(1e7)!.resolve(answer(1e7, 2)) })
  expect(col(4)).toEqual(['3.26', '1.64', '0.60'])
  act(() => { store.setState({ cursorF: undefined }) })
  expect(col(4)).toEqual(['1.63', '0.82', '0.30'])
  expect(screen.getByTestId('decap-eff-caption').textContent).toContain('at M1 1.00 MHz')
  // an answer still in flight when the cursor cleared is dropped
  cursor(1e8); await flush()
  act(() => { store.setState({ cursorF: undefined }) })
  await act(async () => { d.get(1e8)!.resolve(answer(1e8, 5)) })
  expect(col(4)).toEqual(['1.63', '0.82', '0.30'])
  expect(screen.getByTestId('decap-eff-caption').textContent).toContain('at M1')
})
