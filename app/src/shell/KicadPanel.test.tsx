import { act, fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { FakeClient } from '../store/fakeClient'
import { StoreProvider } from '../store/context'
import { createAppStore } from '../store/store'
import type { Platform } from '../platform/platform'
import type { DecapGroup } from '../engine/types'
import { KicadPanel } from './KicadPanel'

const platform: Platform = { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} }
const board = { board_id: 'live-a', layers: ['F.Cu'], nets: [], warnings: [], outline_mm: [], stackup: [], footprints: [] } as any
const rail = { net: '+3V3', ref_net: 'GND', voltage: 3.3, ripple_pct: 3, source: { ref: 'L1' }, sinks: [{ ref: 'U1', current_a: 0.5 }] }
function show(state: Record<string, unknown>) {
  const store = createAppStore(new FakeClient().asClient(), platform)
  store.setState({ kicadPanel: true, ...state })
  // after the project: a new project makes the store publish its own (absent) link again
  store.setState({ link: { state: 'linked', board: { name: 'a.kicad_pcb', path: '/a.kicad_pcb' }, unsupported: [] }, ...(state.link ? { link: state.link as any } : {}) })
  render(<StoreProvider store={store}><KicadPanel onRestart={() => {}} /></StoreProvider>)
  return store
}
const project = (rails: unknown[]) => ({ boardPath: '/a.kicad_pcb', board, rails, overrides: {}, dirty: false })

test('without rails it offers to set them up, and Run is not there', () => {
  const store = show({ project: project([{ net: '', voltage: 0, source: { ref: '' }, sinks: [] }]) })
  fireEvent.click(screen.getByRole('button', { name: 'Set up rails' }))
  expect(store.getState().railSetupOpen).toBe(true)
  expect(screen.queryByRole('button', { name: /Run/ })).toBeNull()
})

test('Run solves on the layout; not while KiCad is away', () => {
  const runInKicad = vi.fn(async () => {})
  const store = show({ project: project([rail]), runInKicad })
  fireEvent.click(screen.getByRole('button', { name: 'Run on this layout' }))
  expect(runInKicad).toHaveBeenCalledTimes(1)
  act(() => { store.setState({ link: { state: 'lost', unsupported: [] } }) })
  expect((screen.getByRole('button', { name: 'Run on this layout' }) as HTMLButtonElement).disabled).toBe(true)
})

test('a link that failed says why', () => {
  show({ link: { state: 'off', error: 'KiCad did not answer', unsupported: [] } })
  const field = document.querySelector('[data-field="kicad"]') as HTMLElement // tools/release/smoke_page.mjs reads it
  expect(field.textContent).toMatch(/^Not linked/)
  expect(field.title).toBe('KiCad did not answer')
  expect(screen.getByText('KiCad did not answer')).toBeTruthy()
})

test('the ripple is taken when it is a sensible number', () => {
  const store = show({ project: project([rail]) })
  const box = screen.getByLabelText('Ripple') as HTMLInputElement
  fireEvent.change(box, { target: { value: '0' } }); fireEvent.blur(box)
  expect(store.getState().project?.rails[0].ripple_pct).toBe(3)
  fireEvent.change(box, { target: { value: '5' } }); fireEvent.blur(box)
  expect(store.getState().project?.rails[0].ripple_pct).toBe(5)
})

test('a stale result never reads as a verdict', () => {
  const geometry = {}
  const dc = { stale: false, live: { sha256: 'x', snapshotPath: '', stale: true }, forGeometry: geometry, result: {
    converged: true, passed: true, max_drop_v: 0.01, budget_v: 0.1, warnings: [], findings: [], load_drops: {}, drop: [new Float32Array([1])], grid: { layers: ['F.Cu'], nx: 1, ny: 1, h_mm: 1, x0_mm: 0, y0_mm: 0 } } }
  show({ project: project([rail]), geometry, dc })
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  expect(screen.getByText('Out of date')).toBeTruthy()
  expect(screen.queryByText(/^Pass/)).toBeNull()
})

test('an unsaved board says what to do', () => {
  show({ link: { state: 'linked', board: { name: '', path: null }, unsupported: [] } })
  expect(screen.getByText(/Save the board in KiCad once/)).toBeTruthy()
})

const rail0 = (store: ReturnType<typeof show>) => store.getState().project!.rails[0]
const type = (name: string, value: string) => { const e = screen.getByLabelText(name); fireEvent.change(e, { target: { value } }); fireEvent.blur(e) }
/** An edit of the project makes the store publish its own (absent) link: put the linked one back. */
const relink = (store: ReturnType<typeof show>) => act(() => { store.setState({ link: { state: 'linked', board: { name: 'a.kicad_pcb', path: '/a.kicad_pcb' }, unsupported: [] } }) })
const runButton = () => screen.getByRole('button', { name: 'Run on this layout' }) as HTMLButtonElement

test('every value the check uses can be entered', () => {
  const store = show({ project: project([rail]) })
  type('Voltage', '3.35'); type('U1 current', '750m'); type('Voltage drop', '2'); type('Copper temperature', '60')
  type('Load step', '0.3'); type('f_max', '50'); type('Return net', 'PGND')
  type('Regulator output resistance', '1.5'); type('Regulator output inductance', '4.8')
  const r = rail0(store)
  expect(r).toMatchObject({ voltage: 3.35, sinks: [{ ref: 'U1', current_a: 0.75 }], budget_pct: 2, temp_c: 60, load_step_a: 0.3, fmax_hz: 50e6, ref_net: 'PGND' })
  expect(r.vrm).toMatchObject({ r_ohm: 0.0015, source: 'user' })
  expect(r.vrm!.l_h).toBeCloseTo(4.8e-9, 15)
  type('f_max', '') // empty: the default again
  expect(rail0(store).fmax_hz).toBeUndefined()
})

test('a value that cannot be used stays, says why and blocks Run', () => {
  const store = show({ project: project([rail]) })
  type('Voltage', '3,3')
  expect((screen.getByLabelText('Voltage') as HTMLInputElement).value).toBe('3,3')
  expect(rail0(store).voltage).toBe(3.3)
  expect(screen.getByText('Voltage: must be a positive number')).toBeTruthy()
  fireEvent.click(screen.getByRole('tab', { name: /Result/ })) // still blocked behind the other page
  expect(runButton().disabled).toBe(true)
  fireEvent.click(screen.getByRole('tab', { name: /Setup/ }))
  type('Voltage', '3.2'); relink(store)
  expect(runButton().disabled).toBe(false)
})

test('half a regulator model is never used', () => {
  const store = show({ project: project([rail]) })
  type('Regulator output resistance', '1.5')
  expect(rail0(store).vrm).toBeUndefined()
  expect(runButton().disabled).toBe(true)
  type('Regulator output resistance', '')
  expect(runButton().disabled).toBe(false)
})

test('a load added has no current until it is entered, and the load step follows the loads', async () => {
  const store = show({ project: project([{ ...rail, load_step_a: 0.25 }]) }) // 0.25 = half: the default, written out by a save
  const add = screen.getByLabelText('Add a load')
  fireEvent.change(add, { target: { value: 'U7' } }); fireEvent.keyDown(add, { key: 'Enter' })
  expect(screen.getByText('U7 current: enter its current')).toBeTruthy()
  expect(runButton().disabled).toBe(true)
  expect(rail0(store).sinks).toHaveLength(1)
  type('U7 current', '1.5')
  expect(rail0(store).sinks).toEqual([{ ref: 'U1', current_a: 0.5 }, { ref: 'U7', current_a: 1.5 }])
  expect(rail0(store).load_step_a).toBeUndefined() // half of 2 A now, not the 0.25 A left behind
  relink(store)
  expect(runButton().disabled).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Remove U1' }))
  expect((screen.getByRole('button', { name: 'Remove U7' }) as HTMLButtonElement).disabled).toBe(true)
})

test('capacitor values: a typed one is confirmed alone, Confirm takes the rest', () => {
  const g: DecapGroup = { name: '22uF', n: 2, c: 22e-6, esr: 0.003, esl: 5e-10, derate: 0.8, source: 'default', confirmed: false, unconfirmed_fields: ['c', 'esr', 'derate', 'mount'], refs: ['C1', 'C2'], esl_body: null, mounts: [] }
  const geometry = {}
  const store = show({ project: project([rail]), geometry })
  act(() => { store.setState({ pdn: { stale: false, forGeometry: geometry, forRail: rail, result: { f: [1], z: [1], f_max: 1, z_target: 1, markers: { M1: null }, findings: [], warnings: [], unconfirmed: ['22uF'], decaps: [g] } } as any }) })
  type('C at bias of 22uF', '40')
  expect(rail0(store).decap).toEqual([{ name: '22uF', source: 'user', confirmed: true, derate: 0.4 }])
  fireEvent.click(screen.getByRole('button', { name: 'Confirm', hidden: true }))
  expect(rail0(store).decap![0]).toMatchObject({ derate: 0.4, c_f: 22e-6, esr_ohm: 0.003 })
  expect(screen.getByText('mounting is an estimate')).toBeTruthy() // not for the user to confirm
  type('C at bias of 22uF', '140')
  expect(rail0(store).decap![0].derate).toBe(0.4)
})

test('the drop is labelled by what it counts, and says when the ground return is missing', () => {
  const geometry = {}
  const result = { converged: true, passed: false, max_drop_v: 0.12, budget_v: 0.1, budget_mode: 'rail+return', load_total_v: null, return_error: 'L1 has no pad on GND', warnings: [], findings: [], load_drops: {}, drop: [new Float32Array([1])], grid: { layers: ['F.Cu'], nx: 1, ny: 1, h_mm: 1, x0_mm: 0, y0_mm: 0 } }
  const store = show({ project: project([rail]), geometry, dc: { stale: false, forGeometry: geometry, result } })
  fireEvent.click(screen.getByRole('tab', { name: /Result/ }))
  expect(screen.getByRole('group', { name: 'Voltage drop, supply only' }).textContent).toContain('over')
  expect(screen.getByText('The ground return is not in this drop: L1 has no pad on GND.')).toBeTruthy()
  act(() => { store.setState({ dc: { stale: false, forGeometry: geometry, result: { ...result, max_drop_v: 0.08, load_total_v: { U1: 0.11 }, return_error: null } } as any }) })
  expect(screen.getByRole('group', { name: 'Voltage drop with ground' }).textContent).toMatch(/110 mV.*over/) // the total, not the 80 mV of the supply alone
})

describe('return source', () => {
  const source = (ref: string, on: boolean) => ({ ref, value: '', reason: '', on_ref_net: on, return_ref: on ? null : 'U9', return_reason: on ? '' : 'regulator that makes this supply' })
  const found = { rails: [{ net: '+3V3', ref_net: 'GND', voltage: 3.3, voltage_reason: '', source: 'L1', source_reason: '', loads: [],
    sources: [source('L1', false), source('J2', true)], returns: [{ ref: 'U9', value: 'AP62301', reason: 'regulator' }, { ref: 'J2', value: '', reason: 'connector' }] }], skipped: [] }

  test('a saved rail fed by an inductor is offered its regulator, and takes it only on a click', async () => {
    const store = show({ project: project([rail]), suggestRails: async () => found })
    const use = await screen.findByRole('button', { name: 'Use U9' })
    expect(screen.getByText(/L1 has no ground pad\. Suggested: U9, regulator that makes this supply/)).toBeTruthy()
    expect(rail0(store).return_source).toBeUndefined()
    fireEvent.click(use)
    expect(rail0(store).return_source).toEqual({ ref: 'U9' })
    expect((screen.getByLabelText('Return source') as HTMLSelectElement).value).toBe('U9')
  })

  test('another source drops the return source given for the old one', async () => {
    const store = show({ project: project([{ ...rail, return_source: { ref: 'U9' } }]), suggestRails: async () => found })
    await screen.findByRole('option', { name: 'U9 · AP62301' })
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'J2' } })
    expect(rail0(store)).toMatchObject({ source: { ref: 'J2' } })
    expect(rail0(store).return_source).toBeUndefined()
    expect(screen.queryByLabelText('Return source')).toBeNull()
  })
})
