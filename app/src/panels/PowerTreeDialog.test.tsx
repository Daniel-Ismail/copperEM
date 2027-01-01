import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import { fakeDcResult } from '../engine/fakeTransport'
import type { PowerTree, Rail, TreeCheck, TreeRail, TreeResult } from '../engine/types'
import { railStatus } from '../nets/status'
import type { Platform } from '../platform/platform'
import { StoreProvider } from '../store/context'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import { Loads } from './Loads'
import { PowerTreeDialog } from './PowerTreeDialog'

const RAILS: Rail[] = [
  { net: '+5V', voltage: 5, source: { ref: 'L1' }, sinks: [{ ref: 'U3', current_a: 1 }] },
  { net: '+3V3', voltage: 3.3, source: { ref: 'U2' }, sinks: [{ ref: 'U4', current_a: 0.5, min_a: 0.1 }] },
  { net: 'ALONE', voltage: 1, source: { ref: 'U7' }, sinks: [{ ref: 'U8', current_a: 1 }] },
]
const FOUND: PowerTree = {
  supply: { ref: 'J1', net: 'VIN' }, ground: 'GND', ignored: [],
  converters: [
    { ref: 'U1', kind: 'buck', in_net: 'VIN', out_net: '+5V', voltage: 5, out_ref: 'L1', confirmed: false },
    { ref: 'U2', kind: 'ldo', in_net: '+5V', out_net: '+3V3', voltage: 3.3, confirmed: false },
  ],
  links: [],
}
const FULL: PowerTree = {
  ...FOUND, supply: { ...FOUND.supply, voltage: 12 },
  converters: [{ ...FOUND.converters[0], eff_min: 0.85, eff_max: 0.93, confirmed: true }, { ...FOUND.converters[1], confirmed: true }],
}
const tl = (ref: string, over = {}) => ({ ref, total_v: 0.03, copper_v: 0.02, links_v: 0, ground_v: 0.01, offset_v: 0, above_v: 0, thin_copper_v: 0.033, delta: 0.001, calculated: false, at_min: [], ...over })
const treeRail = (loads: ReturnType<typeof tl>[], passed = true): TreeRail => ({ feeder: 'U1', set_v: 5, reference: 'U1', budget_v: 0.1, passed, loads, problems: [], ignored: [] })
const RESULT: TreeResult = {
  tree: FULL, temp_c: 45, supply_a: 0.72, links: [], warnings: [],
  converters: [
    { ref: 'U1', kind: 'buck', out_net: '+5V', v_in: 12, i_in: 0.72, i_out: 1.5, ground_a: -0.78, loss_w: 1.1, v_in_min: 11.9, v_in_max: 12 },
    { ref: 'U2', kind: 'ldo', out_net: '+3V3', v_in: 5, i_in: 0.5, i_out: 0.5, ground_a: 0, loss_w: 0.85, v_in_min: 4.9, v_in_max: 5 },
  ],
  rails: { '+5V': treeRail([tl('U3', { at_min: ['U4'] }), tl('U2', { calculated: true })]), '+3V3': treeRail([tl('U4', { total_v: 0.12 })], false) },
  dc_job_ids: { '+5V': 'd5', '+3V3': 'd3' },
}
const dcOf = (net: string) => ({ ...fakeDcResult(), tree: RESULT.rails[net], passed: RESULT.rails[net].passed })
let client: FakeClient, store: AppStore

async function open(tree?: PowerTree, check: Partial<TreeCheck> | ((p: any) => Partial<TreeCheck>) = {}) {
  client = new FakeClient()
  const board = { board_id: 'b1', layers: ['F.Cu'], nets: ['VIN', '+5V', '+3V3', 'GND'], warnings: [], outline_mm: [], stackup: [], footprints: [] }
  client.on('project.open', { path: '/p/x.toml', board_path: '/p/x.kicad_pcb', board, rails: RAILS, overrides: {}, ...(tree ? { tree } : {}) })
  client.on('board.geometry', { layer: 'F.Cu', nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [] })
  client.on('nets.classify', [])
  client.on('tree.detect', { tree: FOUND, supplies: [{ ref: 'J1', net: 'VIN', voltage: null, reaches: 3 }, { ref: 'J2', net: 'VUSB', voltage: 5, reaches: 1 }],
    reasons: { 'U1|+5V': 'buck converter: its inductor L1 feeds the net' }, questions: [], alternatives: ['D1 could also feed +5V'] })
  client.on('tree.check', (p: any) => ({ error: null, missing: [], idle: [], open: [], fingerprints: {}, changed: [], ...(typeof check === 'function' ? check(p) : check) }))
  client.on('tree.run', { job_id: 't1' })
  client.on('tree.result', RESULT)
  client.on('dc.result', (p: any) => dcOf(p.job_id === 'd5' ? '+5V' : '+3V3'))
  client.on('project.save', { path: '/p/x.toml', sha256: '' })
  store = createAppStore(client.asClient(), { watchFile: async () => () => {} } as unknown as Platform)
  await store.getState().openProject('/p/x.toml')
  render(<StoreProvider store={store}><PowerTreeDialog /><Loads /></StoreProvider>)
}
async function show() {
  act(() => store.getState().setTreeOpen(true))
  await waitFor(() => screen.getByRole('table', { name: 'Power tree parts' }))
}
afterEach(cleanup)
const type = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
const button = (name: string | RegExp) => within(screen.getByRole('dialog')).getByRole('button', { name }) as HTMLButtonElement
const status = () => screen.getByRole('status', { name: 'Power tree progress' }).textContent
const missingEff = (p: any): Partial<TreeCheck> => ({ missing: p.tree.converters.filter((c: any) => c.kind !== 'ldo' && !c.eff_min).map((c: any) => `${c.ref} (${c.out_net}): efficiency`) })

test('the tree read from the board: nothing the board does not hold is filled in, and it cannot be solved before it is given', async () => {
  await open(undefined, missingEff)
  await show()
  expect((screen.getByLabelText('U1 lowest efficiency %') as HTMLInputElement).value).toBe('')
  expect((screen.getByLabelText('Supply voltage') as HTMLInputElement).value).toBe('')
  await waitFor(() => expect(status()).toContain('U1 (+5V): efficiency'))
  expect(button('Save and solve').disabled).toBe(true)
  expect((screen.getByLabelText('U1 confirmed') as HTMLInputElement).disabled).toBe(true)
  type('Supply voltage', '12'); type('U1 lowest efficiency %', '85'); type('U1 highest efficiency %', '93')
  fireEvent.click(screen.getByLabelText('U1 confirmed')); fireEvent.click(screen.getByLabelText('U2 confirmed'))
  await waitFor(() => expect(button('Save and solve').disabled).toBe(false))
  fireEvent.click(button('Save and solve'))
  await waitFor(() => expect(store.getState().treeRun.result).toBeTruthy())
  expect(store.getState().project!.tree).toEqual(FULL)
  expect(client.last('tree.run').params.rails.map((r: Rail) => r.net)).toEqual(['+5V', '+3V3', 'ALONE']) // ALONE is not on the tree, but on the ground
  expect(screen.getByRole('table', { name: 'Rail results' }).textContent).toContain('over budget')
  expect(screen.getByRole('row', { name: 'U1' }).textContent).toContain('GND -780 mA')
})

test('an unconfirmed part or one without a current can be solved, and the window says it is not signed off', async () => {
  await open({ ...FULL, converters: [FULL.converters[0], { ...FULL.converters[1], confirmed: false }] },
    (p) => ({ open: p.tree.ignored.includes('U9') ? [] : [{ ref: 'U9', net: '+5V', label: 'U9', reason: 'supply pin' }] }))
  await show()
  await waitFor(() => expect(status()).toContain('not signed off: 1 part to confirm, 1 part without a current'))
  fireEvent.click(button('Ignore U9'))
  fireEvent.click(button(/^I checked them: confirm 1 part$/))
  await waitFor(() => expect(status()).toContain('Complete'))
  type('U2 output voltage V', '3.2') // a change after confirming
  await waitFor(() => expect(status()).toContain('1 part to confirm'))
})

test('Run DC on a rail of the tree solves the tree once and gives every rail its own result', async () => {
  await open(FULL)
  await store.getState().runDc()
  const s = store.getState()
  expect([client.count('tree.run'), client.count('dc.run')]).toEqual([1, 0])
  expect([s.dc.jobId, s.dc.stale, s.railResults[1]?.dc.jobId, s.railResults[2]]).toEqual(['d5', false, 'd3', undefined])
  expect(screen.getByRole('table', { name: 'Loads' }).textContent).toContain('GND rise')
  expect(railStatus(undefined, s.railResults[1]!.dc, { stale: false }).reason).toContain('worst load combination')
  store.getState().setActiveRail(2)
  client.on('dc.run', { job_id: 'x' }); client.on('dc.result', { ...fakeDcResult() })
  await store.getState().runDc()
  expect([client.count('tree.run'), client.count('dc.run')]).toEqual([1, 1])
})

test('a load changed on one rail makes every rail of the tree stale, and no other', async () => {
  await open(FULL)
  await store.getState().runDc()
  store.getState().setActiveRail(2)
  client.on('dc.run', { job_id: 'x' }); client.on('dc.result', { ...fakeDcResult() })
  await store.getState().runDc()
  store.getState().updateRail(1, { fmax_hz: 5e7 })
  expect(store.getState().railResults[0]!.dc.stale).toBe(false)
  store.getState().updateRail(1, { sinks: [{ ref: 'U4', current_a: 0.7 }] })
  const s = store.getState()
  expect([s.railResults[0]!.dc.stale, s.railResults[1]!.dc.stale, s.dc.stale, s.treeRun.stale]).toEqual([true, true, false, true])
  await store.getState().runTree()
  store.getState().updateRail(2, { sinks: [{ ref: 'U8', current_a: 3 }] }) // off the tree, on the same ground
  expect(store.getState().railResults[0]!.dc.stale).toBe(true)
})

test('an edit made while the tree is solving leaves its results stale', async () => {
  await open(FULL)
  let done: (r: unknown) => void = () => {}
  client.on('tree.result', () => new Promise((r) => { done = r }))
  const run = store.getState().runDc()
  await waitFor(() => expect(client.count('tree.result')).toBe(1))
  store.getState().updateRail(1, { sinks: [{ ref: 'U4', current_a: 0.7 }] })
  done(RESULT)
  await run
  expect([store.getState().dc.stale, store.getState().treeRun.stale]).toEqual([true, true])
})

test('a failed run clears the results of the tree and says why', async () => {
  await open(FULL)
  await store.getState().runDc()
  client.fail('tree.run', 1001, 'the supply of U1 collapses')
  await store.getState().runDc()
  const s = store.getState()
  expect([s.dc.result, s.railResults[1]!.dc.result, s.dc.error, s.treeRun.error]).toEqual([undefined, undefined, 'the supply of U1 collapses', 'the supply of U1 collapses'])
})

test('the tree and the lowest currents are saved with the project; the guided window keeps a lowest current', async () => {
  await open(FULL)
  await show()
  fireEvent.click(screen.getByRole('button', { name: 'U2' }))
  type('U4 lowest current A', '0.2')
  fireEvent.click(button('Save'))
  await waitFor(() => expect(store.getState().project!.rails[1].sinks[0].min_a).toBe(0.2))
  await store.getState().saveProject()
  const p = client.last('project.save').params
  expect([p.tree, p.rails[1].sinks]).toEqual([FULL, [{ ref: 'U4', current_a: 0.5, min_a: 0.2 }]])
  store.getState().applyRails([{ net: '+3V3', ref_net: 'GND', voltage: 3.3, source: { ref: 'U2' }, sinks: [{ ref: 'U4', current_a: 0.15 }], port: { ref: 'U4' } }])
  expect(store.getState().project!.rails[1].sinks).toEqual([{ ref: 'U4', current_a: 0.15, min_a: 0.15 }])
})

test('Cancel with typed values asks first; removing the tree goes back to one rail at a time', async () => {
  await open(FULL)
  await show()
  type('Supply voltage', '9')
  fireEvent.click(button('Cancel'))
  fireEvent.click(button('Discard changes'))
  expect([store.getState().treeOpen, store.getState().project!.tree!.supply.voltage]).toEqual([false, 12])
  await show()
  fireEvent.click(button('Remove tree'))
  expect(store.getState().project!.tree).toBeUndefined()
  client.on('dc.run', { job_id: 'x' })
  await store.getState().runDc()
  expect(client.count('tree.run')).toBe(0)
})

test('a confirmation is stored with what the board said, and a part changed since asks again', async () => {
  await open(undefined, (p) => ({ ...missingEff(p), fingerprints: { 'U1|+5V': 'aaa', 'U2|+3V3': 'bbb' } }))
  await show()
  type('Supply voltage', '12'); type('U1 lowest efficiency %', '85'); type('U1 highest efficiency %', '93')
  fireEvent.click(screen.getByLabelText('U1 confirmed'))
  await waitFor(() => expect(button('Save').disabled).toBe(false))
  fireEvent.click(button('Save'))
  await waitFor(() => expect(store.getState().project!.tree).toBeTruthy())
  expect(store.getState().project!.tree!.converters.map((c) => [c.confirmed, c.fingerprint])).toEqual([[true, 'aaa'], [false, undefined]])
  cleanup()
  await open({ ...FULL, converters: FULL.converters.map((c) => ({ ...c, fingerprint: 'old' })) }, (p) => ({
    changed: p.tree.converters.filter((c: any) => c.ref === 'U1' && c.confirmed).map((c: any) => ({ ref: c.ref, net: c.out_net })) }))
  await show()
  await waitFor(() => expect(screen.getByRole('row', { name: 'U1' }).textContent).toContain('changed on the board'))
  expect([(screen.getByLabelText('U1 confirmed') as HTMLInputElement).checked, (screen.getByLabelText('U2 confirmed') as HTMLInputElement).checked]).toEqual([false, true])
})

test('Set up rails for me… does not throw away what was typed', async () => {
  await open(FULL)
  await show()
  type('Supply voltage', 'abc')
  fireEvent.click(button('Set up rails for me…'))
  expect([store.getState().treeOpen, store.getState().railSetupOpen]).toEqual([true, false])
  expect(status()).toContain('not saved')
  fireEvent.click(button('Keep editing'))
  type('Supply voltage', '9')
  fireEvent.click(button('Set up rails for me…'))
  await waitFor(() => expect(store.getState().railSetupOpen).toBe(true))
  expect(store.getState().project!.tree!.supply.voltage).toBe(9)
})

test('an edit on another rail of the tree greys the currents of the 3D view', async () => {
  await open(FULL)
  await store.getState().runDc()
  await store.getState().loadScene()
  expect([store.getState().view3d.forJob, store.getState().view3d.stale]).toEqual(['d5', false])
  store.getState().updateRail(1, { sinks: [{ ref: 'U4', current_a: 0.7 }] })
  expect(store.getState().view3d.stale).toBe(true)
})

test('beside KiCad, Solve closes the window and runs KiCad’s board as it is now', async () => {
  await open(FULL)
  let ran = 0
  act(() => { store.setState({ kicadPanel: true, treeOpen: true, runInKicad: async () => { ran++ } }) })
  await waitFor(() => expect(button('Run on this layout').disabled).toBe(false))
  fireEvent.click(button('Run on this layout'))
  await waitFor(() => expect(ran).toBe(1))
  expect([store.getState().treeOpen, store.getState().kicadWhole]).toEqual([false, true])
  expect(client.count('tree.run')).toBe(0)
})
