import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { vi } from 'vitest'
import { decodeDcResult } from '../engine/decode'
import { fakeDcResult } from '../engine/fakeTransport'
import type { TreeCheck } from '../engine/types'
import { StoreProvider } from '../store/context'
import { FakeClient } from '../store/fakeClient'
import { createAppStore } from '../store/store'
import type { Platform } from '../platform/platform'
import { KicadPanel } from './KicadPanel'

const platform: Platform = { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} }
const board = { board_id: 'live-a', layers: ['F.Cu'], nets: [], warnings: [], outline_mm: [], stackup: [], footprints: [] } as any
const rails = [
  { net: '+5V', ref_net: 'GND', voltage: 5, source: { ref: 'L1' }, sinks: [{ ref: 'U3', current_a: 1 }] },
  { net: '+3V3', ref_net: 'GND', voltage: 3.3, source: { ref: 'U2' }, sinks: [{ ref: 'U4', current_a: 0.5 }] },
]
const tree = {
  supply: { ref: 'J1', net: 'VIN', voltage: 12 }, ground: 'GND', links: [], ignored: ['U9'],
  converters: [
    { ref: 'U1', kind: 'buck', in_net: 'VIN', out_net: '+5V', voltage: 5, out_ref: 'L1', eff_min: 0.85, eff_max: 0.93, confirmed: true },
    { ref: 'U2', kind: 'ldo', in_net: '+5V', out_net: '+3V3', voltage: 3.3, confirmed: false },
  ],
}
const okCheck: TreeCheck = { error: null, missing: [], idle: [], open: [], fingerprints: {}, changed: [] }
function show(state: Record<string, unknown>, check: Partial<TreeCheck> = {}) {
  const store = createAppStore(new FakeClient().asClient(), platform)
  store.setState({ kicadPanel: true, checkTree: async () => ({ ...okCheck, ...check }), ...state } as any)
  store.setState({ link: { state: 'linked', board: { name: 'a.kicad_pcb', path: '/a.kicad_pcb' }, unsupported: [] } })
  render(<StoreProvider store={store}><KicadPanel onRestart={() => {}} /></StoreProvider>)
  return store
}
const project = (t?: unknown) => ({ boardPath: '/a.kicad_pcb', board, rails, overrides: {}, dirty: false, ...(t ? { tree: t } : {}) })
const runButton = () => screen.getByRole('button', { name: 'Run on this layout' }) as HTMLButtonElement
const load = (ref: string, total_v: number) => ({ ref, total_v, copper_v: total_v - 0.01, links_v: 0, ground_v: 0.01, offset_v: 0, above_v: 0, thin_copper_v: total_v, delta: 0, calculated: false, at_min: [] })
const treeRail = (ref: string, total_v: number, passed: boolean) => ({ feeder: 'U1', set_v: 5, reference: 'U1', budget_v: 0.1, passed, loads: [load(ref, total_v)], problems: [], ignored: [] })
const geometry = {}
const solved = (over: Record<string, unknown> = {}) => {
  const r5 = treeRail('U3', 0.03, true), r3 = treeRail('U4', 0.12, false)
  const dc = (jobId: string, t: unknown) => ({ stale: false, jobId, forGeometry: geometry, live: { sha256: 'x', snapshotPath: '', stale: false }, result: { ...decodeDcResult(fakeDcResult() as any), findings: [], tree: t } })
  return {
    project: project(tree), geometry, kicadWhole: true, dc: dc('d5', r5), railResults: [null, { dc: dc('d3', r3), pdn: { stale: false } }],
    treeRun: { stale: false, jobId: 't1', result: { tree, temp_c: 45, supply_a: 1, links: [], converters: [], warnings: [{ text: 'U2 is not confirmed', severity: 'unvalidated' }],
      rails: { '+5V': r5, '+3V3': r3 }, dc_job_ids: { '+5V': 'd5', '+3V3': 'd3' }, layers: [{ layer: 'F.Cu', max_share: 1.42 }],
      findings: [{ id: 'TREE-CU-001', rule: 'COPPER-CURRENT', severity: 'warn', title: 'Narrow copper', why: '', fix: 'Widen it', value: '3 A', limit: '2 A', net: 'VIN', layer: 'F.Cu', at_mm: [1, 1], parts: [], vias: [], items: [] }] } },
    ...over,
  }
}

test('several rails on one ground: one solved alone says what it misses, and leads to the tree', () => {
  const store = show({ project: project(), geometry, dc: { stale: false, forGeometry: geometry, result: { ...decodeDcResult(fakeDcResult() as any), findings: [] } } })
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  const note = screen.getByRole('region', { name: 'Shared ground' })
  expect(note.textContent).toContain('1 more rail returns through GND. Its current is not in this result')
  fireEvent.click(within(note).getByRole('button', { name: 'Check all rails together' }))
  expect(store.getState().kicadWhole).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Set up power tree' }))
  expect(store.getState().treeOpen).toBe(true)
  expect(runButton().disabled).toBe(true)
})

test('the setup says what is left to confirm, and what is missing blocks Run', async () => {
  const runInKicad = vi.fn(async () => {})
  show({ project: project(tree), kicadWhole: true, runInKicad }, { open: [{}] as any })
  expect(screen.getByRole('list', { name: 'Parts of the power tree' }).textContent).toContain('U2')
  expect((await screen.findByRole('status', { name: 'Open points' })).textContent).toMatch(/1 part to confirm, 1 part on this ground without a current/)
  fireEvent.click(runButton())
  expect(runInKicad).toHaveBeenCalledTimes(1)
})

test('a missing value is named and Run waits for it', async () => {
  show({ project: project(tree), kicadWhole: true }, { missing: ['U1: efficiency'] })
  await screen.findByText(/Still to be entered: U1: efficiency/)
  expect(runButton().disabled).toBe(true)
})

test('the result lists the failing rail first, what holds the sign-off, and opens a rail', async () => {
  const store = show(solved())
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  expect(screen.getByText('1 of 2 rails over budget')).toBeTruthy()
  expect(screen.getByText('Not signed off: solved live from KiCad (board not saved); 1 ignored part, whose current is missing; 1 open point.')).toBeTruthy()
  expect(screen.getByText('1 place over the IPC-2221 current limit: see the findings.')).toBeTruthy()
  const rows = within(screen.getByRole('region', { name: 'Rails' })).getAllByRole('button')
  expect(rows.map((r) => r.textContent)).toEqual([expect.stringMatching(/^\+3V3 · U4.*120 mV of 100 mV/), expect.stringMatching(/^\+5V · U3.*30\.0 mV of 100 mV/)])
  expect(screen.getByRole('option', { name: 'Current limit · F.Cu · 142 %' })).toBeTruthy()
  expect(screen.getByText('Narrow copper')).toBeTruthy()
  fireEvent.click(rows[0])
  expect([store.getState().kicadWhole, store.getState().activeRail]).toEqual([false, 1])
})

test('rails within budget on a live board are never green', () => {
  const s = solved() as any
  s.treeRun.result.rails['+3V3'].passed = true
  s.treeRun.result.warnings = []; s.treeRun.result.findings = []; s.treeRun.result.tree = { ...tree, ignored: [] }
  show(s)
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  expect(screen.getByText('All 2 rails within budget').style.color).toBe('var(--warn)')
  expect(screen.getByText('Not signed off: solved live from KiCad (board not saved).')).toBeTruthy()
})

test('a stale tree result never reads as a verdict', async () => {
  const store = show(solved())
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  act(() => { store.setState({ treeRun: { ...store.getState().treeRun, stale: true } }) })
  await waitFor(() => expect(screen.getByText('Out of date')).toBeTruthy())
  expect(screen.queryByText(/over budget|within budget/)).toBeNull()
  expect((screen.getByLabelText('Layer of the map') as HTMLSelectElement).disabled).toBe(true)
})
