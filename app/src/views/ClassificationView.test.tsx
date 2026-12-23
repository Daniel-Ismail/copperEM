import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { ClassifiedNet, NetClass, PdnResult, Rail } from '../engine/types'
import { ClassificationView } from './ClassificationView'
import { fakeFullwaveResult, fakeWithCheck } from '../engine/fakeTransport'

class FakeResizeObserver {
  constructor(private cb: ResizeObserverCallback) {}
  observe(el: Element) { this.cb([{ target: el, contentRect: { width: 900, height: 480 } } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver) }
  unobserve() {}
  disconnect() {}
}
beforeAll(() => { vi.stubGlobal('ResizeObserver', FakeResizeObserver) })
afterAll(() => { vi.unstubAllGlobals() })

const platform: Platform = { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} }
const rail: Rail = { net: '+0V85_CORE', ref_net: 'GND', voltage: 0.85, budget_pct: 3, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const SPECIAL = ['/CPU/+0V85', 'Net-(U1-Pad3)', 'My Net é µ']
const NETS = ['+0V85_CORE', 'GND', 'SW_BUCK1', 'DDR_DQ0', 'DDR_DQ1', 'DDR_DQS_P', 'DDR_DQS_N', 'GPIO_LED', 'RF_ANT', ...SPECIAL]
const BASE: Record<string, [NetClass, number, string]> = {
  '+0V85_CORE': ['power', 2, 'name looks like a supply rail'], GND: ['power', 2, 'owns 4000 mm^2 of zone fill (plane)'],
  SW_BUCK1: ['switching', 1, 'pin U3.1 (SW) of regulator X'], RF_ANT: ['rf', 3, 'name starts with RF_'],
  DDR_DQ0: ['high_speed', 4, "name matches high-speed pattern 'DDR'"], DDR_DQ1: ['high_speed', 4, "name matches high-speed pattern 'DDR'"],
  DDR_DQS_P: ['high_speed', 4, "name matches high-speed pattern '_P'"], DDR_DQS_N: ['low_speed', 6, 'no rule matched'],
}
let client: FakeClient
let store: AppStore
/** Nets the engine reports as already confirmed (rule 0). */
let confirmed: Set<string>

async function setup(nets = NETS, confirmedNets: string[] = []) {
  confirmed = new Set(confirmedNets)
  client = new FakeClient()
  const board = { board_id: 'b1', layers: ['F.Cu', 'B.Cu'], nets, warnings: [], outline_mm: [], stackup: [], footprints: [] }
  client.on('project.open', { path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] }))
  client.on('nets.classify', (p: { overrides?: Record<string, NetClass> }): ClassifiedNet[] => nets.map((n) => {
    const o = p.overrides?.[n]
    if (o) return { net: n, cls: o, rule: 0, reason: 'set by user', confirmed: true }
    const [cls, rule, reason] = BASE[n] ?? ['low_speed', 6, 'no rule matched']
    return { net: n, cls, rule, reason, confirmed: confirmed.has(n) }
  }))
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
}
/** jsdom has no layout: give the net list a width so the Worst cell can choose its full form (unknown width means compact). */
const wide = (px = 1600) => vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(px)
afterEach(() => { vi.restoreAllMocks() })
const mount = () => render(<StoreProvider store={store}><ClassificationView /></StoreProvider>)
const row = (name: string) => document.querySelector(`[data-row="${CSS.escape(name)}"]`) as HTMLElement
const statusOf = (name: string) => within(row(name)).getByTestId('status')

const pdn = (over: Partial<PdnResult> = {}): PdnResult => ({
  f: [1e5, 1e6, 1e7, 1e8, 1e9], z: [0.002, 0.004, 0.0119, 0.006, 0.05], z_lo: [], z_hi: [], z_target: 0.0085, f_max: 1e8,
  markers: { M1: null, M2: [1e8, 0.006], M3: null }, unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [], mounts: [], mount_validated: [true, ''], ...over,
})
const dcResult = (over: Record<string, unknown> = {}) => ({ converged: true, delta: 0, h_mm: 0.5, max_drop_v: 0.0355, band_v: 0.0255, budget_v: 0.0255, passed: true, warnings: [], findings: [], ...over })
const solve = (dc: Record<string, unknown> = {}, p: Partial<PdnResult> = {}, stale = false) =>
  act(() => { store.setState({ dc: { stale, result: dcResult(dc) as never }, pdn: { stale, result: pdn(p) } }) })

// ---- the brief's tests ---------------------------------------------------------------------------------------------

test('override changes the class and marks the project dirty', async () => {
  await setup()
  mount()
  expect(store.getState().project!.dirty).toBe(false)
  fireEvent.change(within(row('GPIO_LED')).getByLabelText('Class of GPIO_LED'), { target: { value: 'analog' } })
  await waitFor(() => expect(store.getState().classes.find((c) => c.net === 'GPIO_LED')!.cls).toBe('analog'))
  expect(client.last('nets.classify').params.overrides.GPIO_LED).toBe('analog')
  expect(store.getState().project!.dirty).toBe(true)
})

test('unconfirmed rows say Review class; Confirm clears it', async () => {
  await setup()
  mount()
  expect((statusOf('GPIO_LED')).textContent).toContain('Review class')
  fireEvent.click(within(row('GPIO_LED')).getByRole('button', { name: 'Confirm GPIO_LED' }))
  await waitFor(() => expect((statusOf('GPIO_LED')).textContent).toContain('Planned'))
  expect(within(row('GPIO_LED')).queryByRole('button', { name: /^Confirm/ })).toBeNull()
  expect(store.getState().project!.overrides.GPIO_LED).toBe('low_speed')
})

test('bus row with mixed member classes shows Mixed', async () => {
  await setup()
  mount()
  const bus = row('DDR_DQS±')
  const select = within(bus).getByLabelText('Class of DDR_DQS±') as HTMLSelectElement
  expect(select.selectedOptions[0].textContent).toBe('Mixed')
  const dq = within(row('DDR_DQ[0..1]')).getByLabelText('Class of DDR_DQ[0..1]') as HTMLSelectElement
  expect(dq.selectedOptions[0].textContent).toBe('High-speed')
})

test('Highlight selects the net and switches to the board tab', async () => {
  await setup()
  store.getState().setTab('classification')
  store.getState().select('net', 'GND')
  mount()
  fireEvent.click(within(row('SW_BUCK1')).getByRole('button', { name: 'Highlight SW_BUCK1' }))
  expect(store.getState().selection.nets).toEqual(['SW_BUCK1'])
  expect(store.getState().tab).toBe('board')
  store.getState().setTab('classification')
  fireEvent.click(within(row('DDR_DQ[0..1]')).getByRole('button', { name: 'Highlight DDR_DQ[0..1]' }))
  expect(store.getState().selection.nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  expect(store.getState().tab).toBe('board')
})

// ---- buses ------------------------------------------------------------------------------------------------------------

test('bus rows are collapsed by default and expand to their members', async () => {
  await setup()
  mount()
  expect(row('DDR_DQ0')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Expand DDR_DQ[0..1]' }))
  expect(row('DDR_DQ0')).not.toBeNull()
  expect(row('DDR_DQ1')).not.toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Collapse DDR_DQ[0..1]' }))
  expect(row('DDR_DQ0')).toBeNull()
})

test('changing a bus class overrides every member', async () => {
  await setup()
  mount()
  fireEvent.change(within(row('DDR_DQ[0..1]')).getByLabelText('Class of DDR_DQ[0..1]'), { target: { value: 'rf' } })
  await waitFor(() => expect(store.getState().classes.filter((c) => c.net.startsWith('DDR_DQ') && c.cls === 'rf').length).toBe(2))
  expect(store.getState().project!.overrides).toMatchObject({ DDR_DQ0: 'rf', DDR_DQ1: 'rf' })
})

test('a bus row takes the worst member status', async () => {
  await setup(NETS, ['DDR_DQ0'])
  mount()
  expect((statusOf('DDR_DQ[0..1]')).textContent).toContain('Review class') // DQ1 unconfirmed beats DQ0 Confirm IBIS
  fireEvent.click(screen.getByRole('button', { name: 'Expand DDR_DQ[0..1]' }))
  expect((statusOf('DDR_DQ0')).textContent).toContain('Confirm IBIS')
  expect((statusOf('DDR_DQ1')).textContent).toContain('Review class')
})

// ---- status (Ruling R27) ----------------------------------------------------------------------------------------------

test('non-rail nets: class decides Planned, Confirm IBIS and Not run once confirmed', async () => {
  await setup(NETS, NETS)
  mount()
  expect((statusOf('SW_BUCK1')).textContent).toContain('Planned')
  expect((statusOf('RF_ANT')).textContent).toContain('Planned')
  expect((statusOf('GND')).textContent).toContain('Not run')
  expect((statusOf('DDR_DQS±')).textContent).toContain('Confirm IBIS') // P is high-speed, N low-speed: Confirm IBIS outranks Planned
})

test('rail with no solved result is Not run', async () => {
  await setup(NETS, NETS)
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Not run')
})

test('rail with everything solved, confirmed and valid is Pass', async () => {
  await setup(NETS, NETS)
  await solve()
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Pass')
})

test('a Pass with warn findings reads "Pass · N warnings", as the report verdict (R65)', async () => {
  await setup(NETS, NETS)
  const warn = { id: 'VIA-001', severity: 'warn', rule: 'VIA-CURRENT', title: 't', why: 'w', fix: 'f', layer: 'F.Cu', at_mm: null, f_hz: null, net: null, value: '2 A', limit: '1.8 A' }
  await solve({ findings: [warn, { ...warn, rule: 'DC-BAND' }] })
  mount()
  const st = statusOf('+0V85_CORE')
  expect(st.textContent).toBe('Pass · 2 warnings')
  expect(st.getAttribute('title')).toMatch(/2 warn findings/)
})

test('a full-wave check applied sets the rail verdict; a stale one does not', async () => {
  await setup(NETS, NETS)
  await solve()
  // a full check of the PDN job on screen: from f_lo up the sign-off curve is the full-wave's, over the target at f_max
  const check = fakeFullwaveResult('full', { job_id: 'p1' })
  act(() => {
    store.setState((s) => ({
      pdn: { ...s.pdn, jobId: 'p1' }, fullwave: { ...s.fullwave, result: check, forPdnJob: 'p1', applied: fakeWithCheck(s.pdn.result!, check) },
    }))
  })
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Fail')
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, stale: true } })) })
  expect((statusOf('+0V85_CORE')).textContent).toContain('Pass')
})

test('failing rail shows Fail', async () => {
  await setup(NETS, NETS)
  await solve({ passed: false })
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Fail')
})

test('a PDN target violation shows Fail', async () => {
  await setup(NETS, NETS)
  await solve({}, { markers: { M1: [5e7, 0.02], M2: [1e8, 0.006], M3: null } })
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Fail')
})

test('rail with unconfirmed models is Not signed off, never Pass', async () => {
  await setup(NETS, NETS)
  await solve({}, { unconfirmed: ["VRM model"] })
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Not signed off')
  expect((statusOf('+0V85_CORE')).textContent).not.toContain('Pass')
  expect(statusOf('+0V85_CORE').getAttribute('title')).toMatch(/pending confirmation/i)
})

test.each([
  ['stale results', () => solve({}, {}, true), /stale/i],
  ['an unvalidated warning', () => solve({ warnings: [{ text: 'x', severity: 'unvalidated' }] }), /unvalidated/i],
  ['a DC run that did not converge', () => solve({ converged: false }), /converge/i],
  ['no PDN result', () => act(() => { store.setState({ dc: { stale: false, result: dcResult() as never } }) }), /PDN/],
] as const)('rail with %s is Not signed off with a reason', async (_n, arrange, why) => {
  await setup(NETS, NETS)
  await arrange()
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Not signed off')
  expect(statusOf('+0V85_CORE').getAttribute('title')).toMatch(why)
})

test('rail whose class is unconfirmed is Not signed off', async () => {
  await setup()
  await solve()
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Not signed off')
  expect(statusOf('+0V85_CORE').getAttribute('title')).toMatch(/class/i)
})

// ---- spec and worst result ---------------------------------------------------------------------------------------------

test('the rail net shows its spec and worst results with provenance; other nets show a dash', async () => {
  await setup(NETS, NETS)
  await solve({ converged: false }, { unconfirmed: ["VRM model"] }, true)
  wide()
  mount()
  const r = row('+0V85_CORE')
  expect((r).textContent).toContain('±25.5 mV')
  expect((r).textContent).toContain('Z ≤ 8.50 mΩ')
  expect((r).textContent).toContain('35.5 mV')
  expect((r).textContent).toContain('11.9 mΩ (1.4×)') // worst |Z| up to f_max: 11.9 mΩ at 10 MHz, not the 50 mΩ at 1 GHz
  expect(within(r).getByTitle(/1\.4× the 8\.50 mΩ target/)).toBeTruthy()
  expect(within(r).getAllByText('STALE').length).toBeGreaterThan(0)
  expect(within(r).getByText('NOT CONVERGED')).toBeTruthy()
  expect(within(r).getByText(/pending confirmation/)).toBeTruthy()
  expect(within(row('SW_BUCK1')).getAllByText('—').length).toBe(2)
})

test('R34: the Spec and Worst result columns fit their values and tags; a tag shared by DC and PDN shows once, before the values', async () => {
  await setup(NETS, NETS)
  await solve({}, { unconfirmed: ['VRM model'] }, true) // both stale, a model pending
  wide()
  mount()
  const r = row('+0V85_CORE')
  expect(within(r).getAllByText('STALE')).toHaveLength(1)
  const worst = within(r).getByText('STALE').parentElement!
  expect(worst.firstElementChild!.textContent).toBe('STALE') // before the numbers it qualifies
  // provenance never shrinks; only the numbers do, and they ellipsise
  for (const el of [...worst.children] as HTMLElement[]) {
    if (/^(STALE|NOT CONVERGED|UNVALIDATED|pending confirmation| · )$/.test(el.textContent ?? '')) expect(el.style.flexShrink).toBe('0')
    else { expect(el.style.textOverflow).toBe('ellipsis'); expect(el.style.overflow).toBe('hidden') }
  }
  // columns: name absorbs the rest; Status and the row actions are fixed at the right edge
  const cols = r.style.gridTemplateColumns.match(/minmax\([^)]*\)|\S+/g)!
  expect(cols[0]).toMatch(/^minmax\(/)
  expect(cols[4]).toMatch(/^\d+px$/)
  expect(cols[5]).toMatch(/^\d+px$/)
  const header = screen.getAllByRole('columnheader')[0].parentElement!
  expect(header.style.gridTemplateColumns).toBe(r.style.gridTemplateColumns)
})

test('tags collapse into one compact pill listing every tag when they do not fit', async () => {
  await setup(NETS, NETS)
  const unv = { severity: 'unvalidated' as const, text: 'unvalidated' }
  await solve({ warnings: [unv] }, { unconfirmed: ['VRM model'] }, true) // STALE, UNVALIDATED (shared) and pending confirmation
  mount() // jsdom: the list width is unknown, so the compact form is used
  const r = row('+0V85_CORE')
  const pill = within(r).getByText('STALE +2')
  expect(pill.getAttribute('aria-label')).toBe('STALE, UNVALIDATED, pending confirmation')
  expect(pill.getAttribute('title')).toBe('STALE, UNVALIDATED, pending confirmation')
  expect(pill.style.flexShrink).toBe('0')
  expect(within(r).queryByText('UNVALIDATED')).toBeNull()
  expect(within(r).queryByText('pending confirmation')).toBeNull()
  expect(r.textContent).toContain('11.9 mΩ') // the numbers stay
  cleanup()
  wide() // room for everything: the full form
  mount()
  expect(within(row('+0V85_CORE')).queryByText('STALE +2')).toBeNull()
  expect(within(row('+0V85_CORE')).getByText('UNVALIDATED')).toBeTruthy()
  expect(within(row('+0V85_CORE')).getByText('pending confirmation')).toBeTruthy()
})

// ---- rules and sources --------------------------------------------------------------------------------------------------

test('rules table counts matches per rule and the sources panel counts nets by source', async () => {
  await setup()
  mount()
  const rules = screen.getByRole('table', { name: 'Classification rules' })
  const cells = (rule: string) => [...rules.querySelectorAll('tbody tr')].map((tr) => [...tr.children].map((c) => c.textContent)).filter((r) => r[0] === rule)
  expect(cells('2')).toEqual([['2', 'name looks like a supply rail or owns plane fill', 'Power', '2', 'Net names']])
  expect(cells('1')[0].slice(2)).toEqual(['Switching', '1', 'KiCad pins'])
  const src = screen.getByRole('group', { name: 'Classification sources' })
  expect((within(src).getByText('Net names').nextSibling as HTMLElement).textContent).toContain('6')
  expect((within(src).getByText('KiCad pins').nextSibling as HTMLElement).textContent).toContain('1')
  expect((within(src).getByText('IBIS').nextSibling as HTMLElement).textContent).toContain('M2')
  expect((within(src).getByText('Datasheets').nextSibling as HTMLElement).textContent).toContain('M2')
})

// ---- special names, filter, size ----------------------------------------------------------------------------------------

test('special-character net names display intact and work as keys', async () => {
  await setup()
  mount()
  for (const n of SPECIAL) expect((row(n)).textContent).toContain(n)
  fireEvent.click(within(row('/CPU/+0V85')).getByRole('button', { name: 'Highlight /CPU/+0V85' }))
  expect(store.getState().selection.nets).toEqual(['/CPU/+0V85'])
  fireEvent.change(within(row('My Net é µ')).getByLabelText('Class of My Net é µ'), { target: { value: 'rf' } })
  await waitFor(() => expect(store.getState().project!.overrides['My Net é µ']).toBe('rf'))
})

test('the filter narrows the table', async () => {
  await setup()
  mount()
  fireEvent.change(screen.getByLabelText('Filter nets and buses'), { target: { value: 'gpio' } })
  expect(row('GPIO_LED')).not.toBeNull()
  expect(row('GND')).toBeNull()
})

test('renders a 5000-net table with at most 60 rows', async () => {
  await setup(Array.from({ length: 5000 }, (_, i) => `n${i}_x`))
  mount()
  const n = document.querySelectorAll('[data-row]').length
  expect(n).toBeGreaterThan(15)
  expect(n).toBeLessThanOrEqual(60)
})

// ---- fix round 1 ----------------------------------------------------------------------------------------------------------

test('the rail row offers Confirm and reaches Pass after it', async () => {
  await setup(NETS, NETS.filter((n) => n !== '+0V85_CORE'))
  await solve()
  mount()
  expect((statusOf('+0V85_CORE')).textContent).toContain('Not signed off')
  fireEvent.click(within(row('+0V85_CORE')).getByRole('button', { name: 'Confirm +0V85_CORE' }))
  await waitFor(() => expect((statusOf('+0V85_CORE')).textContent).toContain('Pass'))
})

test('a failing bus with an unconfirmed member still offers Confirm', async () => {
  await setup(NETS, ['DDR_DQ0'])
  mount()
  expect(within(row('DDR_DQ[0..1]')).getByRole('button', { name: 'Confirm DDR_DQ[0..1]' })).toBeTruthy()
})

test('bus class change makes one call for all members', async () => {
  await setup()
  mount()
  const before = client.count('nets.classify')
  fireEvent.change(within(row('DDR_DQ[0..1]')).getByLabelText('Class of DDR_DQ[0..1]'), { target: { value: 'rf' } })
  await waitFor(() => expect(store.getState().classes.filter((c) => c.net.startsWith('DDR_DQ') && c.cls === 'rf').length).toBe(2))
  expect(client.count('nets.classify') - before).toBe(1)
})

test('Confirm all shown confirms every unconfirmed visible net in one call', async () => {
  await setup(NETS, ['DDR_DQ0'])
  mount()
  fireEvent.change(screen.getByLabelText('Filter nets and buses'), { target: { value: 'ddr_dq' } })
  const before = client.count('nets.classify')
  fireEvent.click(screen.getByRole('button', { name: 'Confirm all shown' }))
  await waitFor(() => expect(client.count('nets.classify') - before).toBe(1))
  const o = client.last('nets.classify').params.overrides
  expect(Object.keys(o).sort()).toEqual(['DDR_DQ1', 'DDR_DQS_N', 'DDR_DQS_P'])
  await waitFor(() => expect(store.getState().classes.find((c) => c.net === 'DDR_DQ1')!.confirmed).toBe(true))
  expect(store.getState().classes.find((c) => c.net === 'GND')!.confirmed).toBe(false)
})

test('Confirm all shown is disabled when nothing needs confirmation', async () => {
  await setup(NETS, NETS)
  mount()
  expect((screen.getByRole('button', { name: 'Confirm all shown' }) as HTMLButtonElement).disabled).toBe(true)
})

test('worst result shows pending confirmation for an unconfirmed decap group', async () => {
  await setup(NETS, NETS)
  await solve({}, { decaps: [{ confirmed: false }] as never })
  mount()
  expect(within(row('+0V85_CORE')).getByText(/pending confirmation/)).toBeTruthy()
})

test('classification worst result shows no pending confirmation when unconfirmed is empty and decaps are confirmed', async () => {
  await setup(NETS, NETS)
  await solve({}, { unconfirmed: [], decaps: [{ confirmed: true }] as never })
  mount()
  expect(within(row('+0V85_CORE')).queryByText(/pending confirmation/)).toBeNull()
})
