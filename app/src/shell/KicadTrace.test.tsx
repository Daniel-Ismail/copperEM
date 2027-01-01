import { act, fireEvent, render, screen } from '@testing-library/react'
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
  const store = createAppStore(new FakeClient().asClient(), platform), showTrace = vi.fn(async () => {}), showNeighbour = vi.fn(async () => {}), setNoiseInputs = vi.fn(async () => {}), geometry = {}
  store.setState({ showTrace, showNeighbour, setNoiseInputs, geometry, project: { board: {}, overrides: {}, rails: [] }, ...(result ? { traceRun: { busy: false, forGeometry: geometry, forOverrides: undefined, live: { sha256: 'x', stale: false }, result: { ...base, ...result }, ...run } } : {}) } as any)
  store.setState((s) => ({ traceRun: { ...s.traceRun, forOverrides: s.project!.overrides } }))
  render(<StoreProvider store={store}><TracePage busy={false} linked /></StoreProvider>)
  return { store, showTrace, showNeighbour, setNoiseInputs, text: () => document.body.textContent ?? '' }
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

const near = (net: string, near_pct: number, far_pct: number | null = null) => ({ nets: [net], layers: ['F.Cu'], gap_mm: 0.15, length_mm: 12, near_pct, far_pct, full_rise_ps: 223, at_mm: [1, 0], pieces: [0] })
const crosstalk = (neighbours: unknown[], more = {}) => ({ busy: false, result: { rise_ps: null, neighbours, left_out_mm: 0, crowded_mm: 0, rough: false, ...more } })
const estimate = (status: string, over_db: number) => ({ status, over_db, f_mhz: 200, field_dbuv: 30 + over_db, limit_dbuv: 30, distance_m: 10, detour_share: 0 })
const emission = (x: Record<string, unknown> = {}) => ({ busy: false, result: { exposed_mm: 20, shielded_mm: 0, loop_mm2: 2, breaks: [], estimate: null, why_not: null, ...x } })
const ALL = { swing_v: 3.3, rise_ps: 1000, freq_mhz: 100 }

test('the neighbours are listed with what they couple, and shown on the layout', () => {
  const { text, showNeighbour } = show({}, { crosstalk: crosstalk([near('/CLK', 5.98), near('/X', 0.02)], { left_out_mm: 2 }) })
  for (const t of ['CLKup to 6.0 %', '0.15 mm away on F.Cu, beside it for 12.0 mm', 'edges of 223 ps or faster', '1 more, weaker', 'Not calculated over 2.00 mm']) expect(text()).toContain(t)
  fireEvent.click(screen.getByRole('button', { name: /CLK/ }))
  expect(showNeighbour).toHaveBeenCalledWith(0)
})

test('with the rise time both ends are given', () => {
  expect(show({}, { crosstalk: crosstalk([near('/CLK', 1.2, 2.5)]) }).text()).toContain('CLK2.5 %0.15 mm away on F.Cu, beside it for 12.0 mm. Near end 1.2 %, far end 2.5 %.')
})

test('the emission needs the signal’s values, and never says pass', () => {
  const { store, text, setNoiseInputs } = show({}, { emission: emission() })
  expect(text()).toContain('Loop area, trace to plane2.00 mm²')
  expect(text()).toContain('Enter all three')
  const rise = screen.getByLabelText('Rise time')
  fireEvent.change(rise, { target: { value: '-1' } }); fireEvent.blur(rise)
  expect(setNoiseInputs).not.toHaveBeenCalled()
  fireEvent.change(rise, { target: { value: '1,5' } }); fireEvent.blur(rise)
  expect(setNoiseInputs).toHaveBeenCalledWith({ rise_ps: 1500 })
  for (const [status, db, says] of [['over', 12.4, 'About 12 dB over'], ['close', -8, 'Too close to rule'], ['below', -35, 'unlikely to be the problem']] as const) {
    act(() => store.setState((s) => ({ noiseInputs: { '/USB/D_P': ALL }, traceRun: { ...s.traceRun, emission: emission({ estimate: estimate(status, db) }) as any } })))
    expect(text()).toContain(says)
    expect(text()).toContain('not an EMC pass or fail')
    expect(text()).not.toMatch(/passes|compliant/i)
  }
})

test('over a plane cut in two there is no number', () => {
  const { store, text } = show({}, { emission: emission({ breaks: [{ at_mm: [1, 1], loop_mm2: null, why: 'GND on In1.Cu has no way around the break' }], why_not: 'cut' }) })
  act(() => store.setState({ noiseInputs: { '/USB/D_P': ALL } }))
  expect(text()).toContain('Break 1: GND on In1.Cu has no way around the break.')
  expect(text()).toContain('No estimate')
  expect(text()).not.toContain('dB')
})
