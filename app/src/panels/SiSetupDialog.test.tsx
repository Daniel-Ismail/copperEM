import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test } from 'vitest'
import { Dock } from '../dock/Dock'
import { EngineError } from '../engine/rpc'
import type { SiResult, SiSpec } from '../engine/types'
import type { Platform } from '../platform/platform'
import { StoreProvider } from '../store/context'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { SiPanel } from './SiPanel'
import { SiSetupDialog } from './SiSetupDialog'

const NETS = ['USB_P', 'USB_N', 'GND']
const SI: SiSpec = { targets: [{ label: 'USB', kind: 'diff', ohm: 90, tol_pct: 10, pairs: [['USB_P', 'USB_N']], confirmed: true }], groups: [], accepted: [] }
const RESULT = {
  signed: false, layers: ['F.Cu'], fields: [], references: ['GND'], accepted: [], unused_accepted: [], warnings: [], layer_delay_ps_mm: { 'F.Cu': 5.9 },
  checks: [{ kind: 'impedance', label: 'USB', nets: ['USB_P', 'USB_N'], status: 'held', passed: true, held: ['the reference plane is broken in 1 place'], warnings: [], z_min: 88, z_max: 92, z_mean: 90.4, out: [],
    rho: null, rho_limit: null, skew_ps: 0.4, skew_passed: null, delay_ps: 60, length_mm: 10, spread: null, unit: '', rows: [] }],
  findings: [{ id: 'SI-001', severity: 'warn', rule: 'SI-PLANE', title: 'No reference plane under USB_P', why: 'w', fix: 'f', net: 'USB_P', layer: 'F.Cu', at_mm: [5, 1], f_hz: null, value: '1 mm', limit: '0 mm', parts: [], vias: [], items: [] }],
  nets: [{ net: 'USB_P', signal: ['USB_P', 'USB_N'], pieces: [[0, 0, 10, 0, 0.15, 0, 52, 90.4, 60, 0, 0, 2]] }],
  paths: [{ nets: ['USB_P', 'USB_N'], ends: [], unreached: [], breaks: [{ net: 'USB_P', layer: 'F.Cu', at_mm: [5, 1], length_mm: 1 }] }],
  sections: [{ signals: [[0, 0, 150, 35], [300, 0, 450, 35]], refs: [[-900, 135, 1350, 135]], slabs: [[35, 135, 4.2]], coats: [[35, 25, 3.3, true]], z0: [52, 52], eps_eff: [3, 3], c_pf_m: [[110, -4], [-4, 110]], l_nh_m: [[300, 20], [20, 300]], delta: 0.001, converged: true }],
} as unknown as SiResult
let client: FakeClient, store: AppStore

async function open(si?: SiSpec) {
  client = new FakeClient()
  const board = { board_id: 'b1', layers: ['F.Cu'], nets: NETS, warnings: [], outline_mm: [], stackup: [], footprints: [] }
  client.on('project.open', { path: '/p/x.toml', board_path: '/p/x.kicad_pcb', board, rails: [], overrides: {}, ...(si ? { si } : {}) })
  client.on('board.geometry', { layer: 'F.Cu', nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] })
  client.on('nets.classify', [])
  client.on('si.suggest', { targets: [{ label: 'Pairs', kind: 'diff', ohm: null, pairs: [['USB_P', 'USB_N']], reason: 'their names' }], groups: [], series: [], pairs: [['USB_P', 'USB_N']], signals: ['USB_P', 'USB_N'], references: ['GND'], netclasses: {} })
  client.on('si.run', { job_id: 's1' })
  client.on('si.result', RESULT)
  client.on('project.save', { path: '/p/x.toml', sha256: '' })
  store = createAppStore(client.asClient(), { watchFile: async () => () => {} } as unknown as Platform)
  await store.getState().openProject('/p/x.toml')
  store.getState().setTab('si')
  render(<StoreProvider store={store}><SiSetupDialog /><SiPanel /><Dock /></StoreProvider>)
}
const calls = (m: string) => client.calls.filter((c: any) => c.m === m || c.method === m || c[0] === m)
beforeEach(() => { store = undefined as never })
afterEach(cleanup)

test('the window asks for the values, runs with them, and they are saved with the project', async () => {
  await open()
  act(() => store.getState().setSiOpen(true))
  const run = await screen.findByRole('button', { name: 'Save and run' })
  await waitFor(() => expect(screen.getByLabelText('Pairs tolerance %')).toBeTruthy())
  expect(run.hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('Pairs impedance Ω'), { target: { value: '90' } })
  fireEvent.change(screen.getByLabelText('Pairs tolerance %'), { target: { value: '10' } })
  expect(screen.getByRole('status', { name: 'Signal integrity setup status' }).textContent).toMatch(/not signed off: 1 entry to confirm/)
  fireEvent.click(screen.getByLabelText('Pairs confirmed'))
  await act(async () => { fireEvent.click(run) })
  await waitFor(() => expect(store.getState().siRun.result).toBeTruthy())
  expect(store.getState().project!.si).toEqual({ ...SI, targets: [{ ...SI.targets[0], label: 'Pairs' }] })
  expect(store.getState().project!.dirty).toBe(true)
  await act(async () => { await store.getState().saveProject() })
  expect(JSON.stringify(calls('project.save'))).toContain('"tol_pct":10')
  // and the row shows its cross-section with the sizes
  fireEvent.click(within(screen.getByRole('table', { name: 'Signal integrity checks' })).getByText('USB_P / USB_N'))
  expect(screen.getByRole('img', { name: 'Cross-section: trace 150 µm wide, 35.0 µm thick, gap 150 µm, 100 µm to the plane below' })).toBeTruthy()
  expect(screen.getByText('90.4 Ω differential')).toBeTruthy()
})

test('a broken plane is accepted with a reason, and the result is judged again', async () => {
  await open(SI)
  await act(async () => { await store.getState().runSi() })
  fireEvent.click(screen.getByRole('tab', { name: /^Findings/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Accept with a reason…' }))
  fireEvent.change(screen.getByLabelText('Reason to accept the broken plane under USB_P'), { target: { value: 'short' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Accept' })) })
  expect(store.getState().project!.si!.accepted).toEqual([{ net: 'USB_P', layer: 'F.Cu', x_mm: 5, y_mm: 1, length_mm: 1, reason: 'short' }])
  await waitFor(() => expect(calls('si.run').length).toBe(2))
})

test('a change makes the result stale; a cancelled run keeps the one before it and is no error', async () => {
  await open(SI)
  await act(async () => { await store.getState().runSi() })
  act(() => store.getState().setSi({ ...SI, etch_um: 20 }))
  expect(store.getState().siRun.stale).toBe(true)
  expect(screen.getAllByText('STALE').length).toBeGreaterThan(0)
  client.on('si.run', { job_id: 's2' })
  client.on('si.result', () => { throw new EngineError(1009, 'cancelled') })
  await act(async () => { await store.getState().runSi() })
  expect(store.getState().siRun).toMatchObject({ jobId: 's1', stale: true, error: undefined })
  expect(store.getState().siRun.result).toBeTruthy()
  act(() => store.getState().markBoardChanged())
  expect(store.getState().siRun.stale).toBe(true)
})
