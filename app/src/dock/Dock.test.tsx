import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { Finding, Rail } from '../engine/types'
import { Dock } from './Dock'
import { FakeLink } from '../link/fakeLink'

// ---- fixture ---------------------------------------------------------------------------------------------------------

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const NETS = ['GND', '+0V85_CORE', 'SIG']
const rail: Rail = { net: '+0V85_CORE', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const board = { board_id: 'b1', layers: LAYERS, nets: NETS, warnings: [], outline_mm: sq(0, 0, 100, 40), stackup: [], footprints: [] }
const geom = (layer: string) => ({
  layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [],
  zones: layer === 'In2.Cu' ? [{ net: '+0V85_CORE', rings: [sq(0, 0, 100, 40)] }] : [],
})
const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
const finding = (over: Partial<Finding>): Finding => ({
  id: 'IR-001', severity: 'fail', rule: 'DC-DROP', title: 'IR drop at U1 exceeds budget',
  why: 'U1 draws 9 A through 0.5 oz copper.', fix: 'Add copper on In2.Cu between U3 and U1.',
  net: '+0V85_CORE', layer: 'In2.Cu', at_mm: [92.5, 33], f_hz: null, value: '35.5 mV', limit: '25.5 mV', parts: [], vias: [], items: [], ...over,
})
const DC_FINDINGS: Finding[] = [
  finding({}),
  finding({ id: 'VIA-001', severity: 'warn', rule: 'VIA-CURRENT', title: 'via 12 over its current limit', layer: 'F.Cu', at_mm: [71.5, 14.5], value: '2.37 A', limit: '1.80 A' }),
]
const PDN_FINDINGS: Finding[] = [
  finding({ id: 'PDN-001', rule: 'PDN-TARGET', title: '|Z| exceeds target from 841 kHz to 1.12 MHz', layer: null, at_mm: null, f_hz: 9.9e5, value: '13.9 mΩ', limit: '8.50 mΩ' }),
  finding({ id: 'MODEL-001', severity: 'warn', rule: 'MODEL-UNCONFIRMED', title: 'C10 group model unconfirmed', layer: null, at_mm: null, f_hz: null, value: 'esl', limit: 'confirmed' }),
  finding({ id: 'PDN-009', severity: 'info', rule: 'PDN-CAVITY', title: 'First plane cavity mode', layer: null, at_mm: null, f_hz: 6.1e8, value: '610 MHz', limit: '100 MHz' }),
]
// 2 x 1 cells of 50 mm on F.Cu and In2.Cu: x 0..50 and 50..100.
const dcWire = (drop: number[], j: number[], over: Record<string, unknown> = {}) => ({
  converged: true, delta: 0.001, h_mm: 50, max_drop_v: 0.0355, band_v: [0.03, 0.04], budget_v: 0.0255, passed: false,
  load_drops: {}, pad_drops: {}, grid: { x0_mm: 0, y0_mm: 0, h_mm: 50, nx: 2, ny: 1, layers: ['F.Cu', 'In2.Cu'] },
  drop_mv: [b64([1, 2]), b64(drop)], j_a_per_mm: [b64([0.1, 0.2]), b64(j)],
  warnings: [], via_current_max_a: 2.37, vias: [], findings: DC_FINDINGS, ...over,
})
const pdnWire = (over: Record<string, unknown> = {}) => ({
  f: [1e6], z: [0.0139], z_lo: [0.012], z_hi: [0.015], z_target: 0.0085, f_max: 100e6, markers: { M1: [9.9e5, 0.0139], M2: [1e8, 0.1], M3: null },
  unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: PDN_FINDINGS, ...over,
})

let client: FakeClient
let store: AppStore

beforeEach(async () => {
  client = new FakeClient()
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.geometry', (p: { layer: string }) => geom(p.layer))
  client.on('nets.classify', () => NETS.map((n) => ({ net: n, cls: 'power', rule: 6, reason: 'x', confirmed: true })))
  client.on('dc.run', (_p: unknown, n: number) => ({ job_id: `j${n}` }))
  client.on('dc.result', dcWire([12.34, 20], [0.42, 1.5]))
  client.onPdn(pdnWire())
  client.on('pdn.planemap', { f_hz: 9.9e5, x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1, z_ohm: b64([1]), port_mm: [0, 0], z_port_ohm: 1 })
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/demo.project.toml')
})

const mount = () => render(<StoreProvider store={store}><Dock /></StoreProvider>)
const row = (id: string) => screen.getByRole('table', { name: 'Findings' }).querySelector(`[data-finding="${id}"]`) as HTMLElement

// ---- the brief's tests -----------------------------------------------------------------------------------------------

test('clicking a DC finding focuses it on the board', async () => {
  await act(() => store.getState().runAll())
  act(() => { store.getState().setTab('classification') })
  mount()
  fireEvent.click(row('IR-001'))
  const st = store.getState()
  expect(st.selection.nets).toEqual(['+0V85_CORE'])
  expect(st.view.activeLayer).toBe('In2.Cu')
  expect(st.tab).toBe('board')
  // 20 mm of board around the point, and the point ringed with the finding's id
  expect(st.zoomRequest?.target).toEqual({ kind: 'box', box: { x0: 82.5, y0: 23, x1: 102.5, y1: 43 } })
  expect(st.selection.mark).toEqual({ x: 92.5, y: 33, label: 'IR-001' })
  act(() => { store.getState().select('net', 'SIG') }) // the ring goes with any other selection
  expect(store.getState().selection.mark ?? null).toBeNull()
})

test('clicking a PDN fail or a model warning shows its parts on the board', async () => {
  const fp = (ref: string, x: number, y: number, layer = 'F.Cu') => ({ ref, value: '', at_mm: [x, y], rot_deg: 0, layer, uuid: ref, bbox_mm: [x - 1, y - 1, x + 1, y + 1] })
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', rails: [rail], overrides: {},
    board: { ...board, footprints: [fp('U1', 50, 20), fp('C10', 80, 30, 'B.Cu'), fp('C11', 60, 20, 'B.Cu')] } })
  client.onPdn(pdnWire({ findings: PDN_FINDINGS.map((f) => (f.rule === 'PDN-CAVITY' ? f : { ...f, parts: ['C10', 'C11', 'NOT_ON_BOARD'] })) }))
  await act(() => store.getState().openProject('/p/demo.project.toml'))
  await act(() => store.getState().runAll())
  act(() => { store.getState().setTab('pdn'); store.getState().setView({ visible: { 'B.Cu': false } }) })
  mount()
  fireEvent.click(row('PDN-001')) // a frequency: it is at the load the impedance is judged at, with the capacitors named
  let st = store.getState()
  expect(st.tab).toBe('board')
  expect(st.selection.parts).toEqual(['U1', 'C10', 'C11'])
  expect(st.selection.nets).toEqual(['+0V85_CORE'])
  expect(st.selection.mark).toEqual({ x: 50, y: 20, label: 'PDN-001' })
  expect(st.view.visible['B.Cu']).toBe(true)
  expect(st.zoomRequest?.target).toEqual({ kind: 'box', box: { x0: 46, y0: 15, x1: 84, y1: 35 } })
  act(() => { store.getState().setTab('pdn') })
  fireEvent.click(row('MODEL-001')) // no position and no frequency: its capacitors
  st = store.getState()
  expect(st.tab).toBe('board')
  expect(st.selection.parts).toEqual(['C10', 'C11'])
  expect(st.selection.mark ?? null).toBeNull()
  act(() => { store.getState().setTab('pdn') })
  fireEvent.click(row('PDN-009')) // a plane resonance: the whole rail
  st = store.getState()
  expect(st.tab).toBe('board')
  expect(st.selection).toMatchObject({ nets: ['+0V85_CORE'], parts: [] })
  expect(st.zoomRequest?.target).toEqual({ kind: 'selection' })
})

test('on the Signal integrity tab a finding is shown there, with its trace picked', async () => {
  await act(() => store.getState().runAll())
  const f = { ...store.getState().dc.result!.findings.find((x) => x.id === 'IR-001')!, id: 'SI-001', rule: 'SI-PLANE', net: 'SIG' }
  const pickSi = vi.fn()
  act(() => store.setState((s) => ({ tab: 'si' as const, pickSi, siRun: { ...s.siRun, result: { findings: [f], checks: [] } as unknown as NonNullable<typeof s.siRun.result> } })))
  mount()
  fireEvent.click(screen.getByRole('tab', { name: /^Findings/ }))
  fireEvent.click(row('SI-001'))
  const st = store.getState()
  expect(st.tab).toBe('si')
  expect(pickSi).toHaveBeenCalledWith('SIG', { x: 92.5, y: 33, layer: 'In2.Cu' })
  expect(st.selection.mark).toEqual({ x: 92.5, y: 33, label: 'SI-001' })
  expect(st.zoomRequest?.target.kind).toBe('box')
})

test('the Z(f) plot button of a PDN finding moves the Z(f) cursor', async () => {
  await act(() => store.getState().runAll())
  mount()
  expect(screen.queryByRole('button', { name: 'Show IR-001 on the Z(f) plot' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Show PDN-001 on the Z(f) plot' }))
  expect(store.getState().tab).toBe('pdn')
  expect(store.getState().cursorF).toBe(9.9e5)
})

test('probe values update after a new DC run', async () => {
  await act(() => store.getState().runDc())
  act(() => { store.getState().addProbe('In2.Cu', 75, 20) })
  mount()
  fireEvent.click(screen.getByRole('tab', { name: /^Probes/ }))
  const table = screen.getByRole('table', { name: 'Probes' })
  expect(within(table).getByText('20.0')).toBeTruthy() // drop, mV
  expect(within(table).getByText('1.50')).toBeTruthy() // |J|, A/mm
  client.on('dc.result', dcWire([12.34, 31.5], [0.42, 2.25]))
  await act(() => store.getState().runDc())
  expect(within(table).getByText('31.5')).toBeTruthy()
  expect(within(table).getByText('2.25')).toBeTruthy()
  expect(within(table).queryByText('20.0')).toBeNull()
})

// ---- findings table ----------------------------------------------------------------------------------------------------

test('the Findings tab counts DC and PDN findings and maps severities to pills', async () => {
  mount()
  expect(screen.getByRole('tab', { name: 'Findings (0)' })).toBeTruthy()
  await act(() => store.getState().runAll())
  expect(screen.getByRole('tab', { name: 'Findings (5)' })).toBeTruthy()
  const table = screen.getByRole('table', { name: 'Findings' })
  for (const h of ['Sev', 'Rule', 'Finding', 'Location', 'Value', 'Limit']) expect(within(table).getByRole('columnheader', { name: h })).toBeTruthy()
  expect(within(row('IR-001')).getByText('FAIL')).toBeTruthy()
  expect(within(row('VIA-001')).getByText('WARN')).toBeTruthy()
  expect(within(row('PDN-009')).getByText('INFO')).toBeTruthy()
  // title with the why underneath; location from layer and at_mm, or the frequency
  expect(within(row('IR-001')).getByText('IR drop at U1 exceeds budget')).toBeTruthy()
  expect(within(row('IR-001')).getByText('U1 draws 9 A through 0.5 oz copper.')).toBeTruthy()
  expect(within(row('IR-001')).getByText('In2.Cu · (92.5, 33.0)')).toBeTruthy()
  expect(within(row('PDN-001')).getByText('990 kHz')).toBeTruthy()
  expect(within(row('IR-001')).getByText('35.5 mV')).toBeTruthy()
  expect(within(row('IR-001')).getByText('25.5 mV')).toBeTruthy()
})

test('the Fix disclosure expands the fix inline without focusing the finding', async () => {
  await act(() => store.getState().runAll())
  mount()
  const r = row('IR-001')
  expect(within(r).queryByText('Add copper on In2.Cu between U3 and U1.')).toBeNull()
  const fix = within(r).getByRole('button', { name: 'Fix' })
  expect(fix.getAttribute('aria-expanded')).toBe('false')
  fireEvent.click(fix)
  expect(fix.getAttribute('aria-expanded')).toBe('true')
  expect(within(r).getByText('Add copper on In2.Cu between U3 and U1.')).toBeTruthy()
  expect(store.getState().selection.nets).toEqual([]) // the disclosure does not select
})

test('a finding with nothing on the board and no frequency is not clickable', async () => {
  client.onPdn(pdnWire({ findings: PDN_FINDINGS.map((f) => (f.id === 'MODEL-001' ? { ...f, net: null, parts: ['NOT_ON_BOARD'] } : f)) }))
  await act(() => store.getState().runAll())
  act(() => { store.getState().setTab('classification') })
  mount()
  const r = row('MODEL-001')
  expect(within(r).queryByRole('button', { name: /^Show/ })).toBeNull()
  fireEvent.click(r)
  expect(store.getState().tab).toBe('classification')
  expect(store.getState().selection.nets).toEqual([])
  expect(within(row('IR-001')).getByRole('button', { name: 'Show IR-001 on the board' })).toBeTruthy()
  expect(within(row('PDN-001')).getByRole('button', { name: 'Show PDN-001 on the Z(f) plot' })).toBeTruthy()
})

test('a DC finding on a hidden layer makes that layer visible', async () => {
  await act(() => store.getState().runAll())
  act(() => { store.getState().setView({ visible: { ...store.getState().view.visible, 'F.Cu': false } }) })
  mount()
  fireEvent.click(within(row('VIA-001')).getByRole('button', { name: 'Show VIA-001 on the board' }))
  expect(store.getState().view.activeLayer).toBe('F.Cu')
  expect(store.getState().view.visible['F.Cu']).toBe(true)
})

test('finding values carry their provenance: STALE, NOT CONVERGED, UNVALIDATED, pending confirmation', async () => {
  client.on('dc.result', dcWire([12.34, 20], [0.42, 1.5], { converged: false, warnings: [{ text: 'cell cap', severity: 'unvalidated' }] }))
  client.onPdn(pdnWire({ unconfirmed: ['VRM model'] }))
  await act(() => store.getState().runAll())
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) }) // results are stale now
  mount()
  const dcValue = within(row('IR-001')).getByText('35.5 mV').closest('td')!
  for (const t of ['STALE', 'NOT CONVERGED', 'UNVALIDATED']) expect(within(dcValue).getByText(t)).toBeTruthy()
  const pdnValue = within(row('PDN-001')).getByText('13.9 mΩ').closest('td')!
  expect(within(pdnValue).getByText('STALE')).toBeTruthy()
  expect(within(pdnValue).getByText('pending confirmation')).toBeTruthy()
  // tags never shrink (R34)
  expect(within(dcValue).getByText('NOT CONVERGED').style.flexShrink).toBe('0')
})

// ---- dock tabs ---------------------------------------------------------------------------------------------------------

test('clicking a tab of the collapsed dock opens it on that tab', () => {
  mount()
  fireEvent.click(screen.getByRole('button', { name: 'Collapse the dock' }))
  expect(store.getState().layout.dockOpen).toBe(false)
  expect(screen.queryByRole('table', { name: 'Findings' })).toBeNull() // the collapsed dock shows only its tabs
  fireEvent.click(screen.getByRole('tab', { name: 'Solver log' }))
  expect(store.getState().layout.dockOpen).toBe(true)
  expect(screen.getByRole('log', { name: 'Solver log' })).toBeTruthy()
})

test('placing a probe brings the Probes tab forward', () => {
  mount()
  expect(screen.getByRole('tab', { name: 'Findings (0)' }).getAttribute('aria-selected')).toBe('true')
  act(() => { store.getState().addProbe('In2.Cu', 10, 10) })
  expect(screen.getByRole('tab', { name: 'Probes (1)' }).getAttribute('aria-selected')).toBe('true')
})

// ---- probes table ------------------------------------------------------------------------------------------------------

test('probes table: layer, position, off copper, no map, delete and clear', async () => {
  await act(() => store.getState().runDc())
  act(() => {
    store.getState().addProbe('In2.Cu', 25.25, 10.5)
    store.getState().addProbe('B.Cu', 30, 10)
  })
  mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Probes (2)' }))
  const table = screen.getByRole('table', { name: 'Probes' })
  for (const h of ['#', 'Layer', 'X', 'Y', 'Drop (mV)', '|J| (A/mm)']) expect(within(table).getByRole('columnheader', { name: h })).toBeTruthy()
  const rows = within(table).getAllByRole('row').slice(1)
  expect(within(rows[0]).getByText('P1')).toBeTruthy()
  expect(within(rows[0]).getByText('In2.Cu')).toBeTruthy()
  expect(within(rows[0]).getByText('25.25')).toBeTruthy()
  expect(within(rows[0]).getByText('10.50')).toBeTruthy()
  expect(within(rows[0]).getByText('12.4')).toBeTruthy() // interpolated like the map colour (R39): 12.34 + 0.005 x (20 - 12.34)
  expect(within(rows[1]).getAllByText('no map')).toHaveLength(2) // B.Cu has no map in this result
  fireEvent.click(within(rows[0]).getByRole('button', { name: 'Delete probe P1' }))
  expect(store.getState().probes).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Clear probes' }))
  expect(store.getState().probes).toEqual([])
})

test('probe values carry the provenance tags', async () => {
  await act(() => store.getState().runDc())
  act(() => { store.getState().addProbe('In2.Cu', 75, 20); store.getState().updateRail(0, { voltage: 0.9 }) })
  mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Probes (1)' }))
  const table = screen.getByRole('table', { name: 'Probes' })
  expect(within(table).getAllByText('STALE').length).toBeGreaterThan(0)
})

// ---- solver log -------------------------------------------------------------------------------------------------------

test('solver log: time-stamped engine lines and progress, warnings coloured by severity', async () => {
  client.on('dc.result', (p: { job_id: string }) => {
    client.emitProgress({ job_id: p.job_id, step: 2, steps: 3, h: 0.1e-3 }) // metres on the wire
    return dcWire([1, 2], [1, 2], { warnings: [{ text: 'copper islands ignored', severity: 'caution' }, { text: 'mesh not converged', severity: 'unvalidated' }] })
  })
  await act(() => store.getState().runDc())
  mount()
  fireEvent.click(screen.getByRole('tab', { name: 'Solver log' }))
  const log = screen.getByRole('log', { name: 'Solver log' })
  expect(within(log).getByText(/DC step 2\/3 · h 0\.10 mm/)).toBeTruthy()
  expect(within(log).getByText(/DC solve converged in \d+ ms/)).toBeTruthy()
  const stamp = log.querySelector('[data-time]') as HTMLElement
  expect(stamp.textContent).toMatch(/^\d\d:\d\d:\d\d$/)
  const caution = within(log).getByText(/copper islands ignored/).closest('[data-level]') as HTMLElement
  const unvalidated = within(log).getByText(/mesh not converged/).closest('[data-level]') as HTMLElement
  expect(caution.dataset.severity).toBe('caution')
  expect(unvalidated.dataset.severity).toBe('unvalidated')
  expect(caution.style.color).not.toBe(unvalidated.style.color)
})

test('probe values show LIVE for a live result and STALE once the live board is stale', async () => {
  await act(() => store.getState().runDc())
  act(() => { store.getState().addProbe('In2.Cu', 75, 20) })
  mount()
  fireEvent.click(screen.getByRole('tab', { name: /^Probes/ }))
  const table = screen.getByRole('table', { name: 'Probes' })
  const live = (stale: boolean) => act(() => { store.setState((s) => ({ dc: { ...s.dc, live: { sha256: 'a'.repeat(64), snapshotPath: '/s/x.zst', stale } } })) })
  live(false)
  expect(within(table).getAllByText('LIVE').length).toBe(2)
  live(true)
  expect(within(table).getAllByText('STALE').length).toBe(2)
  expect(within(table).queryByText('LIVE')).toBeNull()
})

// ---- Task 14: findings to KiCad ----------------------------------------------------------------------------------------
describe('KiCad actions in the dock', () => {
  const SOCK = 'ipc:///tmp/kicad/api.sock'
  let link: FakeLink
  const zoneFind = (over: Partial<Finding> = {}) => finding({
    id: 'FILL-001', severity: 'warn', rule: 'ZONE-FILL', title: 'Zone fill of GND on In1.Cu is stale', layer: 'In1.Cu', at_mm: [5, 6], value: '', limit: '', items: [], ...over,
  })
  const withKicad = async (findings: Finding[], connect = true, warnings: unknown[] = []) => {
    link = new FakeLink()
    link.on('link.select', { selected: 2 }); link.on('link.refill', { ms: 1 }); link.on('link.netclasses', { classes: {} }); link.on('link.stackup', { layers: [] })
    link.on('link.snapshot', { path: '/s/x.zst', sha256: 'a'.repeat(64), bytes: 1, ms: 1 })
    client.on('dc.result', dcWire([12.34, 20], [0.42, 1.5], { findings, warnings }))
    client.on('board.compare_stackup', { same: true, differences: [] })
    client.on('board.close', { closed: true })
    const p: Platform = { ...platform, kicad: {
      startLink: async () => link, stopLink: async () => {}, onHandoff: () => () => {},
      pluginStatus: async () => ({ installed: [], targets: [] }), installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }),
      snapshotDir: async () => '/s',
    } }
    store = createAppStore(client.asClient(), p)
    await store.getState().openProject('/p/demo.project.toml')
    if (connect) {
      link.on('link.connect', () => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb', project_dir: '/p' } }))
      await store.getState().linkConnect(SOCK)
    }
    await act(() => store.getState().runDc())
  }
  const sentSelects = () => link.sent.filter((m) => m.method === 'link.select').map((m) => m.params)

  test('select in KiCad sends the finding items', async () => {
    await withKicad([finding({ items: ['fp-1', 'via-2'] })])
    mount()
    const btn = within(row('IR-001')).getByRole('button', { name: 'Select IR-001 in KiCad' })
    expect((btn as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(btn)
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    expect(sentSelects().at(-1)).toEqual({ uuids: ['fp-1', 'via-2'], zoom: true })
    expect(store.getState().zoomRequest).toBeNull() // the click on the button does not also focus the finding
  })

  test('select in KiCad disabled when not linked', async () => {
    await withKicad([finding({ items: ['fp-1'] })], false)
    mount()
    const btn = within(row('IR-001')).getByRole('button', { name: 'Select IR-001 in KiCad' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    fireEvent.click(btn)
    expect(sentSelects()).toEqual([])
  })

  test('no Select in KiCad button on a finding without items', async () => {
    await withKicad([finding({ items: [] })])
    mount()
    expect(within(row('IR-001')).queryByRole('button', { name: 'Select IR-001 in KiCad' })).toBeNull()
  })

  test('a ZONE-FILL finding offers refill, and the button shows busy while it runs', async () => {
    await withKicad([zoneFind()])
    let done!: () => void
    link.on('link.refill', () => new Promise((res) => { done = () => res({ ms: 1 }) }) as any)
    mount()
    expect(within(row('FILL-001')).getAllByRole('button', { name: 'Refill zones in KiCad' }).length).toBe(1)
    const btn = within(row('FILL-001')).getByRole('button', { name: 'Refill zones in KiCad' }) as HTMLButtonElement
    fireEvent.click(btn)
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    expect(btn.disabled).toBe(true)
    expect(btn.textContent).toBe('Refilling…')
    await act(async () => { done(); await new Promise((r) => setTimeout(r, 0)) })
    expect(btn.disabled).toBe(false)
  })

  test('refill is next to ZONE-STALE and ZONE-UNFILLED warnings in the solver log', async () => {
    await withKicad([], true, [
      { text: 'zone fill of GND is stale', severity: 'unvalidated', code: 'ZONE-STALE', net: 'GND' },
      { text: 'zone of VDD has no fill', severity: 'unvalidated', code: 'ZONE-UNFILLED' },
      { text: 'mesh not converged', severity: 'unvalidated' },
    ])
    mount()
    fireEvent.click(screen.getByRole('tab', { name: 'Solver log' }))
    const log = screen.getByRole('log', { name: 'Solver log' })
    expect(within(log).getAllByRole('button', { name: 'Refill zones in KiCad' }).length).toBe(2)
  })
})
