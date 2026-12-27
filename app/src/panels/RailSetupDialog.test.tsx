import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import type { Rail, RailLoadOption, RailSuggestions } from '../engine/types'
import type { Platform } from '../platform/platform'
import { StoreProvider } from '../store/context'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { AnalysisSetup } from './AnalysisSetup'
import { RailSetupDialog } from './RailSetupDialog'
import { parseCurrent, parseVoltage } from './railSetup'

const load = (ref: string, o: Partial<RailLoadOption> = {}): RailLoadOption =>
  ({ ref, value: `${ref}-value`, kind: 'chip', reason: '1 supply pin here', pads: 1, on_ref_net: true, likely: true, ...o })
const src = (ref: string, reason = '', on_ref_net = true) => ({ ref, value: `${ref}-value`, reason, on_ref_net, return_ref: on_ref_net ? null : 'U1', return_reason: on_ref_net ? '' : 'regulator that makes this supply' })
const returns = [{ ref: 'U1', value: 'AP62301', reason: 'regulator' }, { ref: 'J1', value: 'J1-value', reason: 'connector' }]
// +VIN is the board of the question that started this: J1 feeds the net, the regulator U1 draws from it
const FOUND: RailSuggestions = {
  rails: [
    { net: '/psu/+3V3', ref_net: 'GND', voltage: 3.3, voltage_reason: 'from the net name', source: 'L1', source_reason: 'output inductor of regulator U1',
      sources: [src('L1', 'output inductor of regulator U1', false), src('U2'), src('U4')],
      loads: [load('U2'), load('U4'), load('U6', { likely: false, reason: 'only signal pins here (SENSE)' })], returns },
    { net: '+VIN', ref_net: 'GND', voltage: null, voltage_reason: 'the net name does not give a voltage', source: 'J1', source_reason: 'connector',
      sources: [src('J1', 'connector'), src('U1')], loads: [load('J1', { kind: 'connector' }), load('U1', { kind: 'regulator' })], returns },
  ],
  skipped: [{ net: 'VBUS', reason: 'no part on it looks like a load' }],
}
const platform = { watchFile: async () => () => {} } as unknown as Platform
let client: FakeClient, store: AppStore

async function open(rails: Rail[] | null = null, found: RailSuggestions = FOUND) {
  client = new FakeClient()
  const board = { board_id: 'b1', layers: ['F.Cu'], nets: [], warnings: [], outline_mm: [], stackup: [], footprints: [] }
  client.on('board.open', board)
  client.on('project.open', { path: '/p/x.toml', board_path: '/p/x.kicad_pcb', board, rails: rails ?? [], overrides: {} })
  client.on('board.geometry', { layer: 'F.Cu', nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] })
  client.on('nets.classify', [])
  client.on('rails.suggest', found)
  store = createAppStore(client.asClient(), platform)
  await (rails ? store.getState().openProject('/p/x.toml') : store.getState().openBoard('/p/x.kicad_pcb'))
  render(<StoreProvider store={store}><AnalysisSetup /><RailSetupDialog /></StoreProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Set up rails for me…' }))
  await waitFor(() => screen.getByRole('listbox', { name: 'Rails found' }))
}
afterEach(cleanup)
const type = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const pick = (net: string) => fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: net }))
const button = (name: string | RegExp) => within(screen.getByRole('dialog')).getByRole('button', { name }) as HTMLButtonElement
const rails = () => store.getState().project!.rails

test('no current is filled in, and nothing can be added until every ticked part has one', async () => {
  await open()
  expect((screen.getByLabelText('U2 current A') as HTMLInputElement).value).toBe('')
  expect(button('Add rail').disabled).toBe(true)
  type('U2 current A', '300m')
  expect(button('Add rail').disabled).toBe(true)
  expect(screen.getByRole('status', { name: 'Setup progress' }).textContent).toContain('+3V3 (needs 1 current)')
  type('U4 current A', '0')
  expect(button('Add rail').disabled).toBe(true) // 0 A is said by unticking the part
  type('U4 current A', '0.1')
  fireEvent.click(button('Add +3V3'))
  expect(rails()).toEqual([{
    net: '/psu/+3V3', ref_net: 'GND', voltage: 3.3, source: { ref: 'L1' }, return_source: { ref: 'U1' }, sinks: [{ ref: 'U2', current_a: 0.3 }, { ref: 'U4', current_a: 0.1 }],
    port: { ref: 'U2' }, gnd_in_budget: true, computed_mount_l: true,
  }]) // the empty rail of a new board is gone
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(store.getState().project!.dirty).toBe(true)
})

test('the source is never offered as a load, also after another source is chosen', async () => {
  await open()
  pick('+VIN')
  expect(screen.queryByLabelText('J1 current A')).toBeNull()
  expect(screen.getByLabelText('U1 current A')).toBeTruthy()
  type('Power source', 'U1')
  expect(screen.queryByLabelText('U1 current A')).toBeNull()
  expect(screen.getByLabelText('J1 current A')).toBeTruthy()
})

test('a net without a voltage in its name asks for one', async () => {
  await open()
  pick('+VIN')
  type('U1 current A', '1')
  expect(within(screen.getByRole('listbox')).getByRole('option', { name: '+VIN' }).textContent).toContain('needs voltage')
  type('Rail voltage', '18')
  fireEvent.click(button('Add +VIN'))
  expect(rails()[0]).toMatchObject({ net: '+VIN', voltage: 18, source: { ref: 'J1' }, sinks: [{ ref: 'U1', current_a: 1 }], port: { ref: 'U1' } })
})

test('unticking a load leaves it out, and the port follows to a part that is still a load', async () => {
  await open()
  expect((screen.getByLabelText('Impedance port') as HTMLSelectElement).value).toBe('U2')
  fireEvent.click(screen.getByLabelText('U2 draws current'))
  expect((screen.getByLabelText('Impedance port') as HTMLSelectElement).value).toBe('U4')
  expect((screen.getByLabelText('U6 draws current') as HTMLInputElement).checked).toBe(false) // unlikely: listed, not ticked
  type('U4 current A', '2')
  fireEvent.click(button('Add +3V3'))
  expect(rails()[0].sinks).toEqual([{ ref: 'U4', current_a: 2 }])
})

const returnBox = () => screen.queryByLabelText('Return source') as HTMLSelectElement | null

test('a source without a ground pad gets the regulator as return source; one with a pad needs none', async () => {
  await open()
  expect(returnBox()!.value).toBe('U1')
  expect(screen.getByText(/Suggested, because L1 has no pad on GND: regulator that makes this supply/)).toBeTruthy()
  type('Return source', 'J1')
  expect(returnBox()!.value).toBe('J1')
  type('Power source', 'U2')
  expect(returnBox()).toBeNull()
  type('U4 current A', '1')
  fireEvent.click(button('Add +3V3'))
  expect(rails()[0].return_source).toBeUndefined() // the pick made for L1 does not stay behind
})

test('without a known return source it is asked for, and says what leaving it open costs', async () => {
  const s = FOUND.rails[0]
  await open(null, { rails: [{ ...s, sources: [{ ...s.sources[0], return_ref: null, return_reason: 'on +5V, 2 parts could feed this net (J1, J2): choose the one that does' }] }], skipped: [] })
  expect(returnBox()!.value).toBe('')
  expect(screen.getByText(/L1 has no pad on GND\. On \+5V, 2 parts could feed.*stays "Not signed off"/)).toBeTruthy()
})

test('a part that is a load is not offered as return source', async () => {
  const s = FOUND.rails[0]
  await open(null, { rails: [{ ...s, loads: [...s.loads, load('U1')] }], skipped: [] })
  expect(returnBox()!.value).toBe('')
  expect([...returnBox()!.options].map((o) => o.value)).toEqual(['', 'J1'])
  fireEvent.click(screen.getByLabelText('U1 draws current'))
  expect(returnBox()!.value).toBe('U1')
})

test('a load without a ground pad stops the return solve too, and is named', async () => {
  const s = FOUND.rails[1]
  await open(null, { rails: [{ ...s, loads: [s.loads[0], { ...s.loads[1], on_ref_net: false }] }], skipped: [] })
  expect(screen.getByText(/U1 has no pad on GND, so the drop in the ground return cannot be solved/)).toBeTruthy()
})

test('parts without a current are left out in one step, only when the user says so', async () => {
  await open()
  expect(screen.queryByRole('button', { name: /Leave out/ })).toBeNull() // nothing entered yet
  type('U2 current A', '1')
  fireEvent.click(button('Leave out the 1 part without a current'))
  expect((screen.getByLabelText('U4 draws current') as HTMLInputElement).checked).toBe(false)
  fireEvent.click(button('Add +3V3'))
  expect(rails()[0].sinks).toEqual([{ ref: 'U2', current_a: 1 }])
})

test('several possible sources leave the choice open', async () => {
  const s = FOUND.rails[1]
  await open(null, { rails: [{ ...s, source: null, source_reason: '2 parts could feed this net (J1, J2): choose the one that does' }], skipped: [] })
  expect(screen.getByText(/2 parts could feed this net/)).toBeTruthy()
  type('Rail voltage', '5'); type('J1 current A', '1'); type('U1 current A', '1')
  expect(button('Add rail').disabled).toBe(true)
})

test('a rail with one part as source and load starts over from the suggestion and keeps its other settings', async () => {
  await open([{ net: '+VIN', voltage: 18, ripple_pct: 2, load_step_a: 0.5, source: { ref: 'J1' }, sinks: [{ ref: 'J1', current_a: 1 }], port: { ref: 'J1' } }])
  pick('+VIN')
  expect(within(screen.getByRole('listbox')).getByRole('option', { name: '+VIN' }).textContent).toContain('in the project')
  type('U1 current A', '4')
  fireEvent.click(button('Add +VIN'))
  expect(rails()).toHaveLength(1)
  expect(rails()[0]).toMatchObject({ voltage: 18, ripple_pct: 2, source: { ref: 'J1' }, sinks: [{ ref: 'U1', current_a: 4 }], port: { ref: 'U1' } })
  expect(rails()[0].load_step_a).toBeUndefined() // it was only half the old current: it follows the new one
  expect(store.getState().dc.stale).toBe(true)
})

test('a finished rail of the project is not added again unless it is changed; a load step the user set stays', async () => {
  await open([{ net: '/psu/+3V3', voltage: 3.3, load_step_a: 3, source: { ref: 'L1' }, sinks: [{ ref: 'U2', current_a: 1 }], port: { ref: 'U2' } }])
  expect(button('Add rail').disabled).toBe(true)
  expect((screen.getByLabelText('U2 current A') as HTMLInputElement).value).toBe('1')
  type('U2 current A', '2')
  fireEvent.click(button('Add +3V3'))
  expect(rails()[0]).toMatchObject({ load_step_a: 3, sinks: [{ ref: 'U2', current_a: 2 }] })
})

test('two rails at once: both are added and the first is shown', async () => {
  await open()
  type('U2 current A', '1'); type('U4 current A', '1')
  pick('+VIN')
  type('Rail voltage', '12'); type('U1 current A', '0.5')
  fireEvent.click(button('Add 2 rails'))
  expect(rails().map((r) => r.net)).toEqual(['/psu/+3V3', '+VIN'])
  expect(store.getState().activeRail).toBe(0)
})

test('Esc closes without a change; an engine error is shown', async () => {
  await open()
  type('U2 current A', '1')
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(store.getState().project!.dirty).toBe(false)
  client.fail('rails.suggest', -32603, 'boom')
  act(() => store.getState().setRailSetupOpen(true))
  await waitFor(() => expect(within(screen.getByRole('dialog')).getByRole('alert').textContent).toContain('boom'))
})

test('a board just opened shows the way in and no errors, and still cannot run; a typed error shows', async () => {
  await open()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.getByText(/Start here/)).toBeTruthy()
  expect(screen.queryAllByRole('alert')).toEqual([])
  expect((screen.getByRole('button', { name: 'Run all' }) as HTMLButtonElement).disabled).toBe(true)
  type('Voltage', '-1')
  expect(screen.getByRole('alert').textContent).toBe('must be a positive number')
})

test('the overview follows what is entered', async () => {
  await open()
  const glance = () => screen.getByRole('group', { name: 'Rail overview' }).textContent
  expect(glance()).toContain('L1'); expect(glance()).toContain('no current entered yet')
  type('U2 current A', '1.5'); type('U4 current A', '500m')
  expect(glance()).toContain('2 parts'); expect(glance()).toContain('2.00 A in total')
})

test('every field has a hint: hover or focus shows what to enter, Esc hides only the hint', async () => {
  await open()
  const dialog = screen.getByRole('dialog')
  for (const t of ['Voltage', 'Source', 'Sinks (loads)', 'Impedance port']) expect(within(dialog).getByRole('button', { name: `About ${t}` })).toBeTruthy()
  const hint = within(dialog).getByRole('button', { name: 'About Source' })
  fireEvent.mouseEnter(hint)
  expect(screen.getByRole('tooltip').textContent).toContain('Enter: ')
  fireEvent.mouseLeave(hint)
  expect(screen.queryByRole('tooltip')).toBeNull()
  fireEvent.focus(hint)
  fireEvent.keyDown(hint, { key: 'Escape' })
  expect(screen.queryByRole('tooltip')).toBeNull()
  expect(screen.getByRole('dialog')).toBeTruthy()
  fireEvent.keyDown(document, { key: 'Escape' })
  const setup = screen.getByRole('region', { name: 'Analysis setup' })
  expect(within(setup).getAllByRole('button', { name: /^About / })).toHaveLength(13) // Rail and its twelve fields
})

test('power nets without a suggestion are listed with the reason', async () => {
  await open()
  expect(screen.getByText('1 power net not suggested')).toBeTruthy()
  expect(screen.getByText(/no part on it looks like a load/)).toBeTruthy()
})

test.each([['0.5', 0.5], ['500m', 0.5], ['500 mA', 0.5], ['2A', 2], ['.25', 0.25], ['1,5', null], ['5M', null], ['0', null], ['-1', null], ['', null], ['1e3', null], ['abc', null]])(
  'current %s', (t, v) => expect(parseCurrent(t)).toBe(v))
test.each([['3.3', 3.3], ['18 V', 18], ['0', null], ['-5', null], ['3V3', null]])('voltage %s', (t, v) => expect(parseVoltage(t)).toBe(v))
