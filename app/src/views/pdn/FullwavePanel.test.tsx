import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../../store/fakeClient'
import { createAppStore, type AppStore } from '../../store/store'
import { StoreProvider } from '../../store/context'
import type { Platform } from '../../platform/platform'
import type { FullwaveProgress, Rail } from '../../engine/types'
import { FAKE_FW_FLAG, FAKE_FW_PASS, FakeFullwave } from '../../engine/fakeTransport'
import { FullwavePanel } from './FullwavePanel'

const rail: Rail = {
  net: 'VDD', ref_net: 'GND', voltage: 0.85, ripple_pct: 3, budget_pct: 3, load_step_a: 3, fmax_hz: 100e6, temp_c: 20,
  source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }], port: { ref: 'U1' },
}
const F = [1e5, 1e6, 1e7, 1e8, 1e9]
const wire = (over: Record<string, unknown> = {}) => ({
  f: F, z: [0.02, 0.004, 0.006, 0.009, 0.5], z_lo: F.map(() => 0.01), z_hi: F.map(() => 0.6), z_target: 0.0085, f_max: 100e6,
  markers: { M1: [1e6, 0.004], M2: [1e8, 0.009], M3: null }, unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [],
  model: '2d', ports: [], effectiveness: [], quality: null, legacy_z: null, other_loads: {}, plane_validated: null, fullwave: null, ...over,
})

let client: FakeClient
let fw: FakeFullwave
let store: AppStore
let platform: Platform
async function setup(over: Record<string, unknown> = {}, script?: (fw: FakeFullwave) => void) {
  client = new FakeClient()
  client.on('project.open', {
    path: '/p/x.project.toml', board_path: '/p/x.kicad_pcb', rails: [rail], overrides: {},
    board: { board_id: 'b1', layers: ['F.Cu'], nets: ['VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] },
  })
  client.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] }))
  client.on('nets.classify', () => [])
  client.on('pdn.planemap', () => { throw new Error('no map') })
  client.onPdn(wire(over))
  fw = new FakeFullwave((n) => client.emitNotify(n.method as 'pdn.fullwave.progress', n.params as FullwaveProgress))
  script?.(fw)
  for (const [m, h] of Object.entries(fw.answers())) client.on(m, h)
  platform = {
    openFileDialog: vi.fn(async () => '/opt/openems/bin/openEMS'), saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
  }
  store = createAppStore(client.asClient(), platform)
  await store.getState().openProject('/p/x.project.toml')
  await act(async () => { await store.getState().runPdn() })
}
const mount = async () => {
  const r = render(<StoreProvider store={store}><FullwavePanel r={store.getState().pdn.result!} /></StoreProvider>)
  await act(async () => { await vi.waitFor(() => expect(store.getState().fullwave.openems).toBeDefined()) }) // located on open
  return r
}
const setupPane = () => screen.getByRole('region', { name: 'Full-wave setup' })
const resultPane = () => screen.getByRole('region', { name: 'Full-wave result' })
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
const click = async (name: string) => { await act(async () => { fireEvent.click(button(name)) }) }
const presets = () => screen.getByRole('table', { name: 'Mesh presets' })
const row = (p: string) => presets().querySelector(`tr[data-preset="${p}"]`) as HTMLElement
const cells = (p: string) => [...row(p).querySelectorAll('td')].map((td) => td.textContent)
const radio = (name: string) => within(presets()).getByRole('radio', { name }) as HTMLInputElement
const message = () => screen.getByTestId('fullwave-message')
/** The check's run answer and result held until `release()`: a check that is still running. */
function holdResult() {
  const answer = fw.answers()['pdn.fullwave.result'] as (p: unknown) => unknown
  let release!: () => void
  client.on('pdn.fullwave.result', (p: unknown) => new Promise((res, rej) => { release = () => { try { res(answer(p)) } catch (e) { rej(e) } } }))
  return () => act(async () => { release() })
}
const progress = (p: Partial<FullwaveProgress>) => act(() => {
  client.emitNotify('pdn.fullwave.progress', {
    fw_job_id: 'fw1', preset: 'standard', phase: 'run', run: 1, runs: 1, excite: 'U1', step: 1000, steps: 104_000, eta_s: 600, cached: false, ...p,
  })
})

test('missing openEMS shows install help', async () => {
  await setup({}, (f) => { f.openems = { found: false, path: null, version: null } })
  await mount()
  const status = screen.getByLabelText('openEMS status')
  expect(status.textContent).toContain('openEMS not found')
  const help = screen.getByLabelText('Install openEMS').textContent!
  expect(help).toContain('Windows: the openEMS release zip')
  expect(help).toContain('Linux: tools/openems/build.sh')
  expect(help).toContain('tools/openems/README.md')
  expect(button('Estimate').disabled).toBe(true)
  expect(button('Run').disabled).toBe(true)
  // Locate…: the platform's dialog, then the engine checks and remembers the path
  fw.openems = { found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' }
  await click('Locate…')
  expect(platform.openFileDialog).toHaveBeenCalledWith('openems')
  expect(client.last('pdn.fullwave.locate').params).toEqual({ path: '/opt/openems/bin/openEMS', remember: true })
  expect(status.textContent).toContain('v0.37.0')
  expect(status.textContent).toContain('/opt/openems/bin/openEMS')
  expect(screen.queryByLabelText('Install openEMS')).toBeNull()
  expect(button('Estimate').disabled).toBe(false)
})

test('preset rows show time and labels', async () => {
  await setup({}, (f) => { f.refused = {} })
  await mount()
  await click('Estimate')
  expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick' })
  expect(within(presets()).getAllByRole('columnheader').map((h) => h.textContent))
    .toEqual(['Preset', 'Wall time (min)', 'Cells', 'Runs', 'Cached', 'f_lo (MHz)', 'Status'])
  // units keep their case (the header is uppercased: mΩ is not MΩ, MHz is not MHZ)
  for (const u of within(presets()).getAllByRole('columnheader').flatMap((h) => [...h.querySelectorAll('[data-unit]')])) {
    expect((u as HTMLElement).style.textTransform).toBe('none')
  }
  expect(cells('fast').slice(1, 6)).toEqual(['9.0', '1.24 M', '1', '0', '12.4'])
  expect(cells('standard').slice(1, 6)).toEqual(['21.8', '2.61 M', '1', '0', '11.8'])
  expect(cells('fine').slice(1, 6)).toEqual(['83.0', '8.90 M', '1', '0', '26.1'])
  // labels: UNVALIDATED with its reason, over limit, the default
  const fast = within(row('fast')).getByText('UNVALIDATED')
  expect(fast.getAttribute('title')).toBe('fast mesh preset: case 7_slot peak 3.34 % off (limit 3 %)')
  expect(row('fine').textContent).toContain('over limit')
  expect(row('standard').textContent).toContain('default')
  expect(row('standard').textContent).not.toContain('over limit')
  expect(radio('Standard').checked).toBe(true) // the default is preselected
  expect(radio('Fine').checked).toBe(false)
  // every cell ellipsises with its full text as the tooltip; numbers are mono, right-aligned
  for (const td of presets().querySelectorAll('tbody td')) expect((td as HTMLElement).title).toBe(td.textContent)
  const wall = row('standard').querySelectorAll('td')[1] as HTMLElement
  expect(wall.className).toContain('mono'); expect(wall.style.textAlign).toBe('right')
  // picking one over the limit says where the check will stop
  await act(async () => { fireEvent.click(radio('Fine')) })
  expect(radio('Fine').checked).toBe(true)
  expect(message().textContent).toBe('Fine does not fit the 45 min limit: the check will stop at the limit and be valid only above 26.1 MHz')
  // a check of seconds (a small board) is not 0.0 min
  const e = store.getState().fullwave.estimate!
  await act(async () => {
    store.setState((st) => ({ fullwave: { ...st.fullwave, estimate: { ...e, presets: e.presets.map((r) => (r.preset === 'fast' ? { ...r, seconds: 1.9 } : r)) } } }))
  })
  expect(cells('fast')[1]).toBe('< 0.1')
})

test('a refused preset shows why and cannot be picked; a row note is shown', async () => {
  await setup({}, (f) => { f.refused = { fast: 'a short its coarser mesh would make between C10 and the plane: pick a finer preset' } })
  await mount()
  // the fake's rows carry no note: one is added to Standard's
  const answer = fw.answers()['pdn.fullwave.estimate'] as (p: unknown) => any
  client.on('pdn.fullwave.estimate', (p: unknown) => {
    const e = answer(p)
    e.presets[1].note = 'no ring-down predicted (the PDN job\'s 2D model is no longer at hand): each run\'s steps are its bound'
    return e
  })
  await click('Estimate')
  expect(row('fast').textContent).toContain('a short its coarser mesh would make between C10 and the plane: pick a finer preset')
  expect(cells('fast').slice(1, 6)).toEqual(['—', '—', '—', '—', '—'])
  expect(radio('Fast').disabled).toBe(true)
  expect(row('standard').textContent).toContain('no ring-down predicted')
})

test('no default preselects nothing and shows why', async () => {
  await setup()
  await mount()
  const limit = screen.getByLabelText('Time limit (min)') as HTMLInputElement
  expect(limit.value).toBe('45') // the engine's default until the person sets one
  fireEvent.change(limit, { target: { value: '10' } })
  fireEvent.keyDown(limit, { key: 'Enter' })
  await click('Estimate')
  expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick', time_limit_s: 600 })
  expect(store.getState().fullwave.estimate!.default).toBeNull()
  for (const p of ['Fast', 'Standard', 'Fine']) expect(radio(p).checked).toBe(false)
  const why = store.getState().fullwave.estimate!.why
  expect(why).toMatch(/^no validated preset fits the time limit/)
  expect(message().textContent).toBe(why)
  expect(message().title).toBe(why)
  expect(message().style.textOverflow).toBe('ellipsis'); expect(message().style.whiteSpace).toBe('nowrap')
  expect(button('Run').disabled).toBe(true)
})

test('time limit change re-estimates', async () => {
  await setup()
  await mount()
  await click('Estimate')
  expect(client.count('pdn.fullwave.estimate')).toBe(1)
  const limit = screen.getByLabelText('Time limit (min)') as HTMLInputElement
  fireEvent.change(limit, { target: { value: '120' } })
  await act(async () => { fireEvent.keyDown(limit, { key: 'Enter' }) })
  expect(client.count('pdn.fullwave.estimate')).toBe(2)
  expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick', time_limit_s: 7200 })
  expect(limit.value).toBe('120')
  expect(row('fine').textContent).not.toContain('over limit') // Fine fits 2 h
  expect(radio('Fine').checked).toBe(true) // and is the default now
  // not a positive number: not taken, marked invalid, nothing estimated
  fireEvent.change(limit, { target: { value: '0' } })
  await act(async () => { fireEvent.keyDown(limit, { key: 'Enter' }) })
  expect(limit.getAttribute('aria-invalid')).toBe('true')
  expect(client.count('pdn.fullwave.estimate')).toBe(2)
  // the mode re-estimates too: Full shows its own (long) estimate
  await act(async () => { fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Check mode' })).getByRole('radio', { name: 'Full' })) })
  expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'full', time_limit_s: 7200 })
  expect(cells('standard').slice(1, 4)).toEqual(['174.7', '2.61 M', '8'])
})

test('estimate then run then cancel', async () => {
  await setup()
  await mount()
  expect(button('Run').disabled).toBe(true) // nothing estimated, nothing picked
  await click('Estimate')
  expect(button('Run').disabled).toBe(false)
  expect(button('Cancel').disabled).toBe(true)
  const release = holdResult()
  await click('Run')
  expect(client.last('pdn.fullwave.run').params).toEqual({ job_id: 'p1', mode: 'quick', preset: 'standard', time_limit_s: 2700 })
  // progress: run i of n, a bar, the ETA in minutes
  const p = screen.getByTestId('fullwave-progress')
  expect(p.textContent).toContain('Run 1 of 1')
  expect(p.textContent).toContain('U1 excited')
  expect(p.textContent).toContain('ETA 11 min')
  const bar = within(p).getByRole('progressbar')
  expect(Number(bar.getAttribute('aria-valuenow'))).toBeCloseTo(50, 0) // half the estimate's steps of the only run
  expect(button('Run').disabled).toBe(true)
  expect(button('Estimate').disabled).toBe(true)
  // Cancel asks the engine at once
  await click('Cancel')
  expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' })
  await release()
  const pane = resultPane()
  expect(within(pane).getByTestId('fullwave-verdict').textContent).toBe('Cancelled')
  expect(pane.textContent).toContain('Runs finished before the cancel stay cached: the next check of the same model runs only the others')
  expect(screen.queryByTestId('fullwave-progress')).toBeNull()
  expect(button('Run').disabled).toBe(false)
})

test('null ETA shows past the estimate', async () => {
  await setup()
  await mount()
  await click('Estimate')
  const release = holdResult()
  await click('Run')
  progress({ step: 90_000, eta_s: null }) // past the estimate's steps: its end is not known
  const p = screen.getByTestId('fullwave-progress')
  expect(p.textContent).toContain('past the estimate')
  expect(p.textContent).not.toMatch(/ETA 0|0 min/)
  progress({ phase: 'compare', step: null, steps: null, eta_s: null })
  expect(p.textContent).toContain('Comparing with the 2D model')
  expect(p.textContent).not.toContain('past the estimate')
  await release()
})

test('already running is shown', async () => {
  await setup()
  await mount()
  await click('Estimate')
  client.fail('pdn.fullwave.run', -32602, 'a full-wave check is already running (3f2a9c1d8e7b): cancel it (pdn.fullwave.cancel) or wait for its result')
  await click('Run')
  const err = within(resultPane()).getByTestId('fullwave-error')
  expect(err.textContent).toBe('a full-wave check is already running (3f2a9c1d8e7b): cancel it (pdn.fullwave.cancel) or wait for its result')
  expect(err.title).toBe(err.textContent)
})

test('shows comparison verdict', async () => {
  await setup()
  await mount()
  await click('Estimate')
  await click('Run')
  const pane = resultPane()
  expect(within(pane).getByTestId('fullwave-verdict').textContent).toBe('PASS')
  expect(pane.textContent).toContain('Quick check · Standard mesh')
  const t = within(pane).getByRole('table', { name: 'Full-wave comparison' })
  expect(within(t).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Resonance', '2D (MHz)', 'Full-wave (MHz)', 'Shift (%)'])
  const rows = within(t).getAllByRole('row').slice(1).map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent))
  expect(rows).toEqual([
    ['1', '31.2', '31.8', '+1.92'],
    ['2', '241', '247', '+2.49'],
    ['Max |ΔZ|', '1.12 dB at 162 MHz · Z_in at U1'],
  ])
  expect(pane.textContent).toContain('limits 3 % · 2 dB over 11.8 MHz – 300 MHz')
  expect(within(pane).queryByRole('list', { name: 'Likely causes' })).toBeNull()
  // the head's facts: cells and wall time on the line, the runs and ports in its tooltip
  const facts = within(pane).getByTestId('fullwave-facts')
  expect(facts.textContent).toBe(' · 2.61 M cells · 22 min')
  expect(facts.title).toBe('2.61 M cells · 1 run · 8 full-wave ports (U1, U3, C10, C20, C30, C31, C32, C33) · 22.0 min of the 45 min limit')

  // a band with no resonance in it is compared on |Z| alone: the table says so
  fw.result = { comparison: { ...FAKE_FW_PASS, peaks: [] } }
  await click('Run')
  const t0 = within(pane).getByRole('table', { name: 'Full-wave comparison' })
  expect(within(t0).getAllByRole('row').slice(1).map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent))).toEqual([
    ['No resonance in the band: |Z| compared alone'],
    ['Max |ΔZ|', '1.12 dB at 162 MHz · Z_in at U1'],
  ])

  // a check that flags: its causes, most likely first; an unpartnered peak says so
  fw.result = { comparison: FAKE_FW_FLAG }
  await click('Run')
  expect(within(pane).getByTestId('fullwave-verdict').textContent).toBe('FLAG')
  const causes = within(pane).getByRole('list', { name: 'Likely causes' })
  expect(within(causes).getAllByRole('listitem').map((li) => li.textContent)).toEqual(FAKE_FW_FLAG.causes.map((c, i) => `${i + 1}. ${c}`))
  const t2 = within(pane).getByRole('table', { name: 'Full-wave comparison' })
  const r2 = within(t2).getAllByRole('row').slice(1).map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent))
  expect(r2[0]).toEqual(['1', '31.2', '32.9', '+5.45'])
  expect(r2[1]).toEqual(['2', '241', '—', 'no partner'])
  // an UNVALIDATED preset is labelled on the result; a run that did not ring down is labelled
  fw.result = { rung_down: false, notes: ['C10\'s run did not ring down (its record ends 6 dB below its peak)'] }
  await act(async () => { store.getState().pickFullwavePreset('fast') })
  await click('Run')
  const head = within(pane).getByTestId('fullwave-head')
  expect(head.textContent).toContain('Fast mesh')
  expect(within(head).getByText('UNVALIDATED').getAttribute('title')).toBe('fast mesh preset: case 7_slot peak 3.34 % off (limit 3 %)')
  expect(pane.textContent).toContain('not rung down')
  expect(pane.textContent).toContain('C10\'s run did not ring down (its record ends 6 dB below its peak)')
})

test('capped result says valid above f_lo', async () => {
  await setup()
  await mount()
  await click('Estimate')
  fw.result = { capped: true, f_lo_hz: 31e6, notes: ['U1\'s run was stopped at its share of the time limit: trusted above 31.0 MHz'] }
  await click('Run')
  expect(within(resultPane()).getByText('stopped at the time limit: valid above 31.0 MHz')).toBeTruthy()
})

test('sign-off note uses the result\'s f_lo', async () => {
  await setup()
  await mount()
  // a quick check: the 2D curve signs off
  await click('Estimate')
  await click('Run')
  expect(screen.getByTestId('fullwave-signoff').textContent).toBe('2D signs off; a disagreement is a warning')
  // a full check that signs off: the result's f_lo, not a fixed one
  await act(async () => { fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Check mode' })).getByRole('radio', { name: 'Full' })) })
  await act(async () => { fireEvent.click(radio('Fast')) })
  fw.result = { f_lo_hz: 17.3e6 }
  await click('Run')
  expect(store.getState().fullwave.result!.used).toBe(true)
  expect(screen.getByTestId('fullwave-signoff').textContent).toBe('Sign-off uses the worse of 2D and full-wave above 17.3 MHz')
  // stale: never presented as current, never signs off
  act(() => { store.getState().markBoardChanged('edit') })
  expect(within(resultPane()).getByTestId('fullwave-verdict').textContent).toBe('STALE')
  expect(screen.getByTestId('fullwave-signoff').textContent).toBe('Stale: the board or rail changed since this check; it does not affect the sign-off')
  expect(button('Run').disabled).toBe(true)
})

test('a legacy-model result needs the plane model', async () => {
  await setup({ model: undefined })
  render(<StoreProvider store={store}><FullwavePanel r={store.getState().pdn.result!} /></StoreProvider>)
  expect(screen.getByText('Needs the plane model: the full-wave check compares with the 2D plane model')).toBeTruthy()
})
