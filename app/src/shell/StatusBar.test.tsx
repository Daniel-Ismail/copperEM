import { act, fireEvent, render, screen } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppState, type AppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import type { Rail } from '../engine/types'
import { StatusBar } from './StatusBar'
import { makeCommands } from './commands'

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const rail: Rail = { net: '+0V85_CORE', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const board = { board_id: 'b1', layers: LAYERS, nets: ['GND', '+0V85_CORE'], warnings: [], outline_mm: sq(0, 0, 100, 40), stackup: [], footprints: [] }
const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
// 3 x 1 cells; F.Cu has copper in 2 cells, In2.Cu in 3: 5 copper cells.
const dcWire = {
  converged: true, delta: 0.001, h_mm: 0.155, max_drop_v: 0.0355, band_v: [0.03, 0.04], budget_v: 0.0255, passed: false,
  load_drops: {}, pad_drops: {}, grid: { x0_mm: 0, y0_mm: 0, h_mm: 0.155, nx: 3, ny: 1, layers: ['F.Cu', 'In2.Cu'] },
  drop_mv: [b64([1, NaN, 2]), b64([1, 2, 3])], j_a_per_mm: [b64([1, NaN, 2]), b64([1, 2, 3])],
  warnings: [], via_current_max_a: 0, vias: [], findings: [],
}

let client: FakeClient
let store: AppStore

beforeEach(async () => {
  client = new FakeClient()
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  client.on('nets.classify', [])
  client.on('dc.run', { job_id: 'j1' })
  client.on('dc.result', dcWire)
  client.on('engine.version', { version: '0.1.0' })
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/demo.project.toml')
})

const mount = (onRestart = () => {}) => render(<StoreProvider store={store}><StatusBar onRestart={onRestart} /></StoreProvider>)
const bar = () => screen.getByRole('status', { name: 'Status bar' })

// ---- the brief's tests -----------------------------------------------------------------------------------------------

test('status bar shows Engine stopped with Restart', () => {
  const onRestart = vi.fn()
  mount(onRestart)
  act(() => { store.setState({ engine: { status: 'stopped' } }) })
  expect(screen.getByText('Engine stopped')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
  expect(onRestart).toHaveBeenCalledTimes(1)
})

test('status bar never wraps', () => {
  mount()
  expect(bar().style.whiteSpace).toBe('nowrap')
  expect(bar().style.overflow).toBe('hidden')
})

// ---- fields ------------------------------------------------------------------------------------------------------------

test('fields left to right: state, last run, copper cells, net and layer, cursor, hint, zoom, grid, KiCad link', async () => {
  await act(() => store.getState().fetchEngineVersion())
  await act(() => store.getState().runDc())
  act(() => {
    store.getState().setCursor({ x: 58.5, y: 24.2, layer: 'In2.Cu', net: '+0V85_CORE' })
    store.getState().setHint('Wheel zoom · drag pan')
    store.getState().setFitZoom(4)
    store.getState().setCamera({ cx: 50, cy: 20, zoom: 10.4 })
  })
  mount()
  const text = [...bar().querySelectorAll('[data-field]')].map((e) => [(e as HTMLElement).dataset.field, e.textContent])
  expect(text.map(([f]) => f)).toEqual(['engine', 'run', 'nodes', 'net', 'cursor', 'hint', 'zoom', 'grid', 'kicad'])
  const t = Object.fromEntries(text) as Record<string, string>
  expect(t.engine).toBe('Ready · engine 0.1.0')
  expect(t.run).toMatch(/^DC solve converged in \d+ ms$/)
  expect(t.nodes).toBe('5 copper cells') // the result has no node count: honest label
  expect(t.net).toBe('+0V85_CORE · L3 In2.Cu')
  expect(t.cursor).toBe('x 58.50 y 24.20 mm')
  expect(t.hint).toBe('Wheel zoom · drag pan')
  expect(t.zoom).toBe('zoom 260 %')
  expect(t.grid).toBe('grid 0.155 mm')
  expect(t.kicad).toBe('KiCad link: off')
})

test('over a trace drawn above the heatmap the net field names that trace and its own layer', () => {
  act(() => store.getState().setCursor({ x: 66, y: 14, layer: 'In2.Cu', net: 'DDR_DQ0', netLayer: 'F.Cu' }))
  mount()
  expect(bar().querySelector('[data-field="net"]')!.textContent).toBe('DDR_DQ0 · L1 F.Cu')
})

test('while a DC run is solving the state reads Solving step/steps with the cell size', () => {
  mount()
  act(() => { store.setState({ running: 'dc', phase: 'dc', dc: { stale: false, progress: { job_id: 'j1', step: 2, steps: 3, h: 0.1e-3 } } }) }) // metres on the wire
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Solving 2/3 · h 0.10 mm')
  act(() => { store.setState({ running: 'all', phase: 'pdn' }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Solving PDN…')
  act(() => { store.setState({ running: 'report', phase: 'report' }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Exporting report…')
})

test('the GND return solve has its own label beside the rail\'s count, so the count never jumps back (R3c)', () => {
  mount()
  const rail = { job_id: 'j1', phase: 'rail' as const, step: 2, steps: 3, h: 0.1e-3 }
  act(() => { store.setState({ running: 'dc', phase: 'dc', dc: { stale: false, progress: rail } }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Solving 2/3 · h 0.10 mm')
  act(() => { store.setState({ dc: { stale: false, progress: rail, returnProgress: { job_id: 'j1', phase: 'return', step: 1, steps: 2, h: 0.2e-3 } } }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Solving 2/3 · h 0.10 mm · GND return 1/2')
  act(() => { store.setState({ dc: { stale: false, returnProgress: { job_id: 'j1', phase: 'return', step: 1, steps: 2, h: 0.2e-3 } } }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Solving DC… · GND return 1/2')
})

test('a stale or failed result says so in the last run summary', async () => {
  await act(() => store.getState().runDc())
  mount()
  act(() => { store.getState().markBoardChanged() })
  const run = bar().querySelector('[data-field="run"]') as HTMLElement
  expect(run.textContent).toMatch(/DC solve converged in \d+ ms/)
  expect(run.textContent).toMatch(/STALE/)
  client.fail('dc.run', 1001, 'source U9 not found')
  await act(() => store.getState().runDc())
  expect(run.textContent).toBe('DC run failed')
})

test('free text shrinks first; the engine state, numbers and KiCad link never shrink', () => {
  mount()
  const f = (k: string) => bar().querySelector(`[data-field="${k}"]`) as HTMLElement
  for (const k of ['engine', 'nodes', 'cursor', 'zoom', 'grid', 'kicad']) expect(f(k).style.flexShrink).toBe('0')
  for (const k of ['hint', 'run']) {
    expect(f(k).style.minWidth).toBe('0px')
    expect(f(k).style.textOverflow).toBe('ellipsis')
  }
  expect(Number(f('hint').style.flexShrink)).toBeGreaterThan(Number(f('run').style.flexShrink))
})

test('the PDN tab shows the cursor frequency instead of x and y', () => {
  mount()
  act(() => { store.getState().setTab('pdn'); store.setState({ cursorF: 1.21e7 }) })
  expect(bar().querySelector('[data-field="cursor"]')!.textContent).toBe('f 12.1 MHz')
})

test('a failed restart logs an error and keeps Restart available', async () => {
  const cmds = makeCommands(store, platform, async () => { throw new Error('spawn failed') })
  render(<StoreProvider store={store}><StatusBar onRestart={cmds.restart} /></StoreProvider>)
  act(() => { store.setState({ engine: { status: 'stopped' } }) })
  fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
  await screen.findByRole('button', { name: 'Restart' })
  expect(store.getState().log.some((l) => l.level === 'error' && l.text === 'engine restart failed: spawn failed')).toBe(true)
  expect(screen.getByText('Engine stopped')).toBeTruthy()
})

// ---- Final fix wave ----------------------------------------------------------------------------------------------------

test('while a board opens the state reads Opening board… (I3)', () => {
  mount()
  act(() => { store.setState({ opening: true }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Opening board…')
  act(() => { store.setState({ opening: false }) })
  expect(bar().querySelector('[data-field="engine"]')!.textContent).toBe('Ready')
})

test('while a run is in progress the status bar offers Stop & restart (I6)', () => {
  const onRestart = vi.fn()
  mount(onRestart)
  expect(screen.queryByRole('button', { name: /Restart|Stop/ })).toBeNull()
  act(() => { store.setState({ running: 'dc', phase: 'dc' }) })
  const b = screen.getByRole('button', { name: 'Stop & restart' })
  expect(b.getAttribute('title')).toBe('Stop the run in progress and restart the engine')
  fireEvent.click(b)
  expect(onRestart).toHaveBeenCalledTimes(1)
})

// ---- KiCad link (Task 11) -------------------------------------------------------------------------------------------
test('status bar copy for every state', () => {
  mount()
  const text = () => bar().querySelector('[data-field="kicad"]')!.textContent
  const set = (link: Partial<AppState['link']>) => act(() => { store.setState({ link: { unsupported: [], ...link } as AppState['link'] }) })
  set({ state: 'off' }); expect(text()).toBe('KiCad link: off')
  set({ state: 'connecting' }); expect(text()).toBe('KiCad link: connecting…')
  set({ state: 'linked', kicadVersion: '10.0.9', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb' } }); expect(text()).toBe('KiCad link: KiCad 10.0.9 · demo.kicad_pcb')
  set({ state: 'other-board', kicadVersion: '10.0.9', board: { name: 'other.kicad_pcb', path: '/q/other.kicad_pcb' } }); expect(text()).toBe('KiCad link: other board open (other.kicad_pcb)')
  set({ state: 'other-board', kicadVersion: '10.0.9', board: { name: '', path: null } }); expect(text()).toBe('KiCad link: other board open (unsaved board)')
  set({ state: 'lost' }); expect(text()).toBe('KiCad link: lost')
  set({ state: 'unsupported', kicadVersion: '9.0.4' }); expect(text()).toBe('KiCad link: KiCad 9.0.4 not supported')
})

test('the last run summary shows LIVE for a live result and STALE once the live board is stale', async () => {
  await act(() => store.getState().runDc())
  mount()
  const run = () => (bar().querySelector('[data-field="run"]') as HTMLElement).textContent
  const live = (stale: boolean) => act(() => { store.setState((s) => ({ dc: { ...s.dc, live: { sha256: 'a'.repeat(64), snapshotPath: '/s/x.zst', stale } } })) })
  live(false)
  expect(run()).toMatch(/LIVE/)
  live(true)
  expect(run()).toMatch(/STALE/)
  expect(run()).not.toMatch(/LIVE/)
})
