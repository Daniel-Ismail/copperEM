import { fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { FakeClient } from '../store/fakeClient'
import { StoreProvider } from '../store/context'
import { createAppStore } from '../store/store'
import type { Platform } from '../platform/platform'
import { TracePage } from './KicadTrace'

const platform: Platform = { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} }
const base = {
  net: '/USB/D_P', nets: ['/USB/D_P'], kind: 'single', by: '', target: null, z_min: 48.94, z_max: 62.71, z_mean: 55,
  here: { layer: 'F.Cu', width_mm: 0.15, length_mm: 3, z_min: 51.82, z_max: 51.83, delay_ps: 19.8, broken_mm: 0 }, layers: [{ layer: 'F.Cu', length_mm: 20, z_min: 48.94, z_max: 62.71, planes: ['GND on In1.Cu'] }],
  path: { from: 'U1.1', to: 'U2.3', delay_ps: 132.44, length_mm: 20.1 }, skew_ps: null, skew_limit_ps: null, breaks: [], held: [], findings: [], drawing: [[0, 0, 1, 0, 0.1, 0, 0]], board_layers: ['F.Cu'],
}
function show(result: Record<string, unknown> | null, run: Record<string, unknown> = {}) {
  const store = createAppStore(new FakeClient().asClient(), platform), showTrace = vi.fn(async () => {}), geometry = {}
  store.setState({ showTrace, geometry, project: { board: {}, overrides: {}, rails: [] }, ...(result ? { traceRun: { busy: false, forGeometry: geometry, forOverrides: undefined, live: { sha256: 'x', stale: false }, result: { ...base, ...result }, ...run } } : {}) } as any)
  store.setState((s) => ({ traceRun: { ...s.traceRun, forOverrides: s.project!.overrides } }))
  render(<StoreProvider store={store}><TracePage busy={false} linked /></StoreProvider>)
  return { showTrace, text: () => document.body.textContent ?? '' }
}

test('before a click it says what to do', () => {
  expect(show(null).text()).toContain('Click a trace in KiCad')
})

test('without a target the values are shown and not judged', () => {
  const { text } = show({})
  for (const t of ['Impedance of this track51.8 Ω', 'Whole net48.9 to 62.7 Ω', 'Delay of this track, 3.00 mm19.8 ps', 'Delay from pin to pin132.4 ps', 'U1.1 to U2.3', 'not judged', 'No break found', 'LIVE']) expect(text()).toContain(t)
  expect(text()).not.toMatch(/Pass|Inside|Outside/)
})

test('a target judges it, a live board is not signed off', () => {
  const { text } = show({ by: 'target', target: { label: 'USB', ohm: 50, tol_pct: 10, confirmed: true, status: 'held', inside: true }, held: ['the board was read from a running KiCad'] })
  expect(text()).toContain('Inside USB: 50 Ω ± 10 %')
  expect(text()).toContain('Not signed off, because')
})

test('a break is shown on the layout; not when the result is out of date', () => {
  const breaks = [{ net: '/USB/D_P', layer: 'F.Cu', at_mm: [1, 1], length_mm: 2.04, accepted: null }]
  const { showTrace } = show({ breaks })
  fireEvent.click(screen.getByRole('button', { name: /Missing for 2.04 mm under D_P on F.Cu/ }))
  expect(showTrace).toHaveBeenCalledWith(0)
})

test('out of date says so and draws nothing', () => {
  const { text } = show({}, { live: { sha256: 'x', stale: true } })
  expect(text()).toContain('Out of date')
  expect((screen.getByRole('button', { name: 'Show the whole trace' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByRole('button', { name: 'Calculate again' })).toBeTruthy()
})
