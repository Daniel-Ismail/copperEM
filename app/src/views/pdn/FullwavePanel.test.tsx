import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../../store/fakeClient'
import { createAppStore, type AppStore } from '../../store/store'
import { StoreProvider } from '../../store/context'
import type { Platform } from '../../platform/platform'
import type { Finding, FullwaveProgress, Rail } from '../../engine/types'
import { FAKE_FW_FLAG, FAKE_FW_PASS, FakeFullwave } from '../../engine/fakeTransport'
import { Findings } from '../../dock/Findings'
import { signoffPdn } from '../../store/fullwave'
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
  client.withFullwave(fw) // pdn.result with fw_job_id: the job's result with the check applied, as the engine gives it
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

test('missing openEMS shows what to do', async () => {
  await setup({}, (f) => { f.openems = { found: false, path: null, version: null } })
  await mount()
  const status = screen.getByLabelText('openEMS status')
  expect(status.textContent).toContain('openEMS not found')
  const help = screen.getByLabelText('openEMS help').textContent!
  expect(help).toContain('install CopperEM again')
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
  expect(screen.queryByLabelText('openEMS help')).toBeNull()
  expect(button('Estimate').disabled).toBe(false)
})

test('the built-in openEMS needs no setup; another one can be picked, and left again', async () => {
  const ours = { found: true, path: '/app/openems/openEMS', version: 'v0.37.0', builtin: true, builtin_available: true }
  await setup({}, (f) => { f.openems = ours })
  await mount()
  const status = screen.getByLabelText('openEMS status')
  expect(status.textContent).toContain('v0.37.0')
  expect(status.textContent).toContain('built in')
  expect(status.textContent).not.toContain('/app/openems')
  expect(screen.queryByLabelText('openEMS help')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Use built-in' })).toBeNull()
  expect(button('Estimate').disabled).toBe(false)
  fw.openems = { found: true, path: '/opt/openems/bin/openEMS', version: 'v0.38.0', builtin: false, builtin_available: true }
  await click('Change…')
  expect(client.last('pdn.fullwave.locate').params).toEqual({ path: '/opt/openems/bin/openEMS', remember: true })
  expect(status.textContent).toContain('/opt/openems/bin/openEMS')
  fw.openems = ours
  await click('Use built-in')
  expect(client.last('pdn.fullwave.locate').params).toEqual({ reset: true })
  expect(status.textContent).toContain('built in')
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

test('a rail with parts the full-wave model cannot draw: every preset refused with the engine\'s reason, nothing runs', async () => {
  // the engine's refusal on the Kria K26 (geometry._refusal): the parts named, and the 2D result signs off
  const why = 'no full-wave check of PS_3V3: R162 has no ground pad (GND) on F.Cu: no full-wave port for it; C12 and C46 reach the planes through traces or pours, which the full-wave model does not draw; the sign-off uses the 2D result'
  await setup({}, (f) => { f.refused = { fast: why, standard: why, fine: why } })
  await mount()
  await click('Estimate')
  for (const p of ['fast', 'standard', 'fine']) {
    expect(row(p).textContent).toContain(why)
    expect(within(row(p)).getAllByTitle(why).length).toBeGreaterThan(0) // the whole reason on hover: the cell is cut
  }
  for (const name of ['Fast', 'Standard', 'Fine']) expect(radio(name).disabled).toBe(true)
  expect(button('Run').disabled).toBe(true)
  // in full below the table, once, a line per reason
  const note = screen.getByRole('note', { name: 'Why this rail cannot be checked' })
  expect([...note.children].map((x) => x.textContent)).toEqual([
    'openEMS cannot check this rail on any mesh. Another mode or time limit does not change that.', ...why.split('; '),
  ])
})

test('a preset the limit would stop with nothing to compare cannot run until the limit is raised, in one click', async () => {
  await setup()
  await mount()
  const answer = fw.answers()['pdn.fullwave.estimate'] as (p: unknown) => any
  client.on('pdn.fullwave.estimate', (p: unknown) => {
    const e = answer(p), fine = e.presets[2]
    if (!fine.fits) Object.assign(fine, { f_lo_hz: 2.88e9 }) // the demo board's Fine within 45 min
    return e
  })
  await click('Estimate')
  expect(button('Run').disabled).toBe(false) // the default, Standard
  await act(async () => { fireEvent.click(radio('Fine')) })
  expect(message().textContent).toBe('Fine cannot finish within 45 min: nothing would be left to compare. It needs about 107 min')
  expect(button('Run').disabled).toBe(true)
  expect(button('Run').title).toContain('time limit is too short')
  await click('Use 107 min')
  expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick', time_limit_s: 6420 })
  expect(radio('Fine').checked).toBe(true)
  expect(button('Run').disabled).toBe(false)
  expect(screen.queryByRole('button', { name: /^Use \d+ min/ })).toBeNull()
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
  progress({ phase: 'estimate', run: null, runs: null, step: null, steps: null, eta_s: null })
  const p = screen.getByTestId('fullwave-progress')
  expect(p.textContent).toContain('Preparing: the model, then timing openEMS on this board')
  progress({ step: 90_000, eta_s: null }) // past the estimate's steps: its end is not known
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
  expect(screen.getByTestId('fullwave-signoff').textContent).toBe('Stale: the board or rail changed since this check; not applied: the 2D model signs off')
  expect(button('Run').disabled).toBe(true)
})

test('a legacy-model result needs the plane model', async () => {
  const why = 'U4, the sign-off port, is not in the plane model (see the notes before): legacy lumped model used'
  await setup({ model: undefined, warnings: [{ text: 'another note' }, { text: why }] })
  render(<StoreProvider store={store}><FullwavePanel r={store.getState().pdn.result!} /></StoreProvider>)
  expect(screen.getByText('Needs the plane model: the full-wave check compares with the 2D plane model')).toBeTruthy()
  expect(screen.getByText(why)).toBeTruthy()
  expect(screen.queryByText('another note')).toBeNull()
})

// ---- fix round 1: the check applied to the sign-off (spec §7.3, R23.5), the cancel and the locate --------------------

const finding = (over: Partial<Finding>): Finding => ({
  id: 'PDN-001', severity: 'fail', rule: 'PDN-TARGET', title: 't', why: 'w', fix: 'f', net: 'VDD', layer: null, at_mm: null,
  f_hz: null, value: null, limit: null, parts: [], vias: [], items: [], ...over,
})
/** A 2D result over the 8.50 mΩ target at 100 kHz (M1) and at f_max (M2, 9.00 mΩ), with those two findings. */
const OVER = {
  markers: { M1: [1e5, 0.02], M2: [1e8, 0.009], M3: null },
  findings: [
    finding({ id: 'PDN-001', rule: 'PDN-TARGET', title: '|Z| exceeds target at 100 kHz', f_hz: 1e5, value: '20.0 mΩ', limit: '8.50 mΩ' }),
    finding({ id: 'PDN-002', rule: 'PDN-FMAX', title: '|Z| exceeds target at 100 MHz (top of the band)', f_hz: 1e8, value: '9.00 mΩ', limit: '8.50 mΩ' }),
  ],
}
/** The panel and the Findings dock. */
const mountWithFindings = async () => {
  render(<StoreProvider store={store}><FullwavePanel r={store.getState().pdn.result!} /><Findings /></StoreProvider>)
  await act(async () => { await vi.waitFor(() => expect(store.getState().fullwave.openems).toBeDefined()) })
}
const findingRow = (id: string) => document.querySelector(`[data-finding="${id}"]`) as HTMLElement
const signoff = () => screen.getByTestId('fullwave-signoff').textContent
/** A full check on the Fast mesh (nothing fits 45 min in full: Fast picked). */
async function fullCheck() {
  await click('Estimate')
  await act(async () => { fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Check mode' })).getByRole('radio', { name: 'Full' })) })
  await act(async () => { fireEvent.click(radio('Fast')) })
  await click('Run')
}

test('full check applies worse-of to findings and markers', async () => {
  await setup(OVER)
  await mountWithFindings()
  expect(findingRow('PDN-002').textContent).toContain('9.00 mΩ')
  await fullCheck()
  // the check is applied to its PDN job as the engine does it: pdn.result with its fw_job_id
  expect(client.last('pdn.result').params).toEqual({ job_id: 'p1', fw_job_id: 'fw1' })
  const shown = signoffPdn(store.getState()).result!
  // from f_lo (11.8 MHz) up the sign-off curve is the worse of the two: M2 at f_max is the full-wave's 42.8 mΩ, M1 at
  // 100 kHz (below f_lo) the 2D model's
  expect(shown.markers).toEqual({ M1: [1e5, 0.02], M2: [1e8, 0.0428], M3: null })
  expect(shown.fullwave).toMatchObject({ fw_job_id: 'fw1', used: true, stale: false })
  expect(shown.fullwave!.source!.slice(2)).toEqual(['2d', 'fullwave', '2d']) // 10 MHz below f_lo; at 1 GHz the 2D is worse
  expect(store.getState().pdn.result!.markers.M2).toEqual([1e8, 0.009]) // the 2D result itself is kept
  // the findings (and with them the rail's verdict) are the sign-off curve's
  expect(findingRow('PDN-002').textContent).toContain('42.8 mΩ')
  expect(findingRow('PDN-002').textContent).not.toContain('9.00 mΩ')
  expect(findingRow('PDN-001').textContent).toContain('20.0 mΩ')
  expect(signoff()).toBe('Sign-off uses the worse of 2D and full-wave above 11.8 MHz')
})

test('a quick check: 2D signs off and a disagreement is a warning finding', async () => {
  await setup(OVER, (f) => { f.result = { comparison: FAKE_FW_FLAG } })
  await mountWithFindings()
  await click('Estimate')
  await click('Run')
  expect(client.last('pdn.result').params).toEqual({ job_id: 'p1', fw_job_id: 'fw1' })
  const shown = signoffPdn(store.getState()).result!
  expect(shown.z).toEqual(store.getState().pdn.result!.z) // the 2D curve signs off
  expect(shown.markers).toEqual(OVER.markers)
  expect(shown.fullwave).toMatchObject({ mode: 'quick', used: false, stale: false })
  expect(findingRow('PDN-002').textContent).toContain('9.00 mΩ')
  const warn = findingRow('PDN-003')
  expect(warn.textContent).toContain('PDN-FULLWAVE')
  expect(warn.textContent).toContain('Full-wave and 2D disagree: a resonance at 241 MHz only the 2D model has')
  expect(signoff()).toBe('2D signs off; a disagreement is a warning')
})

test('stale check is not applied', async () => {
  await setup(OVER)
  await mountWithFindings()
  await fullCheck()
  expect(findingRow('PDN-002').textContent).toContain('42.8 mΩ')
  // the board changed: the check is stale and never applied; the 2D result is the sign-off again and the panel says why
  act(() => { store.getState().markBoardChanged('edit') })
  expect(signoffPdn(store.getState()).result).toBe(store.getState().pdn.result)
  expect(findingRow('PDN-002').textContent).toContain('9.00 mΩ')
  expect(within(resultPane()).getByTestId('fullwave-verdict').textContent).toBe('STALE')
  expect(signoff()).toBe('Stale: the board or rail changed since this check; not applied: the 2D model signs off')
  // the engine judges the check stale for its PDN job (its model changed): not applied either
  await act(async () => { await store.getState().runPdn() })
  fw.stale = true
  await fullCheck()
  expect(client.last('pdn.result').params).toEqual({ job_id: 'p2', fw_job_id: 'fw2' })
  expect(signoffPdn(store.getState()).result).toBe(store.getState().pdn.result)
  expect(findingRow('PDN-002').textContent).toContain('9.00 mΩ')
  expect(signoff()).toBe('Not applied: the engine judged the check stale for this PDN job; the 2D model signs off')
  // a check that fails, or is cancelled, is never applied: the one applied before goes with it (a run supersedes it)
  fw.stale = false
  await click('Run')
  expect(findingRow('PDN-002').textContent).toContain('42.8 mΩ')
  fw.fail = { code: 1007, message: 'openEMS failed (exit code 1): out of memory' }
  await click('Run')
  expect(signoffPdn(store.getState()).result).toBe(store.getState().pdn.result)
  expect(findingRow('PDN-002').textContent).toContain('9.00 mΩ')
  expect(within(resultPane()).getByTestId('fullwave-error').textContent).toBe('openEMS failed (exit code 1): out of memory')
  expect(signoff()).toBe('2D signs off: a check that failed is never applied')
  fw.fail = null
  const release = holdResult()
  await click('Run')
  await click('Cancel')
  await release()
  expect(within(resultPane()).getByTestId('fullwave-verdict').textContent).toBe('Cancelled')
  expect(signoff()).toBe('2D signs off: a cancelled check is never applied')
  expect(signoffPdn(store.getState()).result).toBe(store.getState().pdn.result)
})

test('run stays disabled until cancel completes', async () => {
  await setup()
  await mount()
  await click('Estimate')
  const release = holdResult()
  await click('Run')
  await click('Cancel')
  expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' })
  // the engine answered at once, but it keeps its one-check slot until the check has ended: no Run before then
  const p = screen.getByTestId('fullwave-progress')
  expect(p.textContent).toContain('Cancelling…')
  expect(button('Run').disabled).toBe(true)
  expect(button('Run').title).toBe('cancelling: the engine is ending the check')
  expect(button('Cancel').disabled).toBe(true)
  expect(button('Estimate').disabled).toBe(true)
  await act(async () => { await store.getState().runFullwave() }) // the store does not send one either
  expect(client.count('pdn.fullwave.run')).toBe(1)
  expect(screen.queryByTestId('fullwave-verdict')).toBeNull()
  await release() // the check has ended: its result is the engine's 1008
  expect(within(resultPane()).getByTestId('fullwave-verdict').textContent).toBe('Cancelled')
  expect(screen.queryByTestId('fullwave-progress')).toBeNull()
  expect(button('Run').disabled).toBe(false)
  // the engine takes the next check (the fake, as the engine, held its slot until the cancelled one ended)
  client.on('pdn.fullwave.result', fw.answers()['pdn.fullwave.result'])
  await click('Run')
  expect(client.count('pdn.fullwave.run')).toBe(2)
  expect(store.getState().fullwave.error).toBeUndefined()
  expect(within(resultPane()).getByTestId('fullwave-verdict').textContent).toBe('PASS')
})

test('late cancel error does not touch a newer run', async () => {
  await setup()
  await mount()
  await click('Estimate')
  const release = holdResult()
  await click('Run')
  await click('Cancel')
  // a newer check is on screen while fw1's progress and 1008 are still on their way (as after the engine ended fw1 and
  // started fw2): every update of a run touches its own check only
  const fw1 = store.getState().fullwave.running!
  act(() => { store.setState((s) => ({ fullwave: { ...s.fullwave, running: { ...fw1, fwJobId: 'fw2', cancelling: false, step: 10 } } })) })
  progress({ fw_job_id: 'fw1', step: 50_000 })
  expect(store.getState().fullwave.running).toMatchObject({ fwJobId: 'fw2', step: 10 })
  await release() // fw1's late 1008
  const f = store.getState().fullwave
  expect(f.running).toMatchObject({ fwJobId: 'fw2', step: 10, cancelling: false })
  expect(f.cancelled).toBeUndefined(); expect(f.error).toBeUndefined()
  expect(screen.getByTestId('fullwave-progress')).toBeTruthy()
  expect(button('Cancel').disabled).toBe(false)
})

test('a failed locate is asked once and its error shown once', async () => {
  await setup()
  client.fail('pdn.fullwave.locate', -32603, 'cannot read the settings file')
  render(<StoreProvider store={store}><FullwavePanel r={store.getState().pdn.result!} /></StoreProvider>)
  await act(async () => { await vi.waitFor(() => expect(store.getState().fullwave.locateError).toBeDefined()) })
  await act(async () => { await new Promise((r) => setTimeout(r, 30)) })
  expect(client.count('pdn.fullwave.locate')).toBe(1)
  expect(screen.getAllByText('cannot read the settings file')).toHaveLength(1)
  expect(store.getState().log.filter((l) => l.text.startsWith('locate openEMS failed'))).toHaveLength(1)
  // Locate… asks again
  client.on('pdn.fullwave.locate', fw.answers()['pdn.fullwave.locate'])
  await click('Locate…')
  expect(client.count('pdn.fullwave.locate')).toBe(2)
  expect(screen.getByLabelText('openEMS status').textContent).toContain('v0.37.0')
  expect(screen.queryByText('cannot read the settings file')).toBeNull()
})

test('a Locate… path that is not openEMS keeps the openEMS found', async () => {
  await setup()
  await mount()
  ;(platform.openFileDialog as ReturnType<typeof vi.fn>).mockResolvedValueOnce('/home/me/notes.txt')
  await click('Locate…')
  expect(client.last('pdn.fullwave.locate').params).toEqual({ path: '/home/me/notes.txt', remember: true })
  const status = screen.getByLabelText('openEMS status')
  expect(status.textContent).toContain('v0.37.0') // the engine keeps its earlier path, and so does the panel
  expect(status.textContent).toContain('/home/me/notes.txt is not an openEMS executable')
  expect(screen.queryByLabelText('openEMS help')).toBeNull()
  expect(button('Estimate').disabled).toBe(false)
})

test('a run the cache serves is not past the estimate', async () => {
  await setup()
  await mount()
  await click('Estimate')
  const release = holdResult()
  await click('Run')
  progress({ phase: 'run', step: null, steps: null, eta_s: null, cached: true }) // the engine's cached-run progress has no ETA
  const p = screen.getByTestId('fullwave-progress')
  expect(p.textContent).toContain('from the run cache')
  expect(p.textContent).not.toContain('past the estimate')
  progress({ phase: 'setup', run: 1, step: null, steps: null, eta_s: null }) // nor is a set-up
  expect(p.textContent).not.toContain('past the estimate')
  progress({ phase: 'run', step: 90_000, eta_s: null })
  expect(p.textContent).toContain('past the estimate')
  await release()
})

test('before an estimate the preset rows are placeholders that cannot be picked', async () => {
  await setup()
  await mount()
  for (const p of ['fast', 'standard', 'fine']) {
    expect(cells(p).slice(1)).toEqual(['—', '—', '—', '—', '—', ''])
    expect(row(p).getAttribute('aria-selected')).toBe('false')
  }
  for (const p of ['Fast', 'Standard', 'Fine']) expect(radio(p).disabled).toBe(true)
})
