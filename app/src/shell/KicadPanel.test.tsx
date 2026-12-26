import { act, fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { FakeClient } from '../store/fakeClient'
import { StoreProvider } from '../store/context'
import { createAppStore } from '../store/store'
import type { Platform } from '../platform/platform'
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
  expect(screen.getByText('L1 feeds U1 (500 mA). Copper at 20 °C.')).toBeTruthy()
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
  const box = screen.getByLabelText('Allowed ripple') as HTMLInputElement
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
  expect(screen.getByText('Out of date')).toBeTruthy()
  expect(screen.queryByText(/^Pass/)).toBeNull()
})

test('an unsaved board says what to do', () => {
  show({ link: { state: 'linked', board: { name: '', path: null }, unsupported: [] } })
  expect(screen.getByText(/Save the board in KiCad once/)).toBeTruthy()
})
