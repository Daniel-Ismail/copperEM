import { render, screen, within } from '@testing-library/react'
import { act } from 'react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore, type Pick3d } from '../store/store'
import { StoreProvider } from '../store/context'
import { decodeScene } from '../engine/decode'
import { fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import type { DecapGroup, MountRecord, PdnResult } from '../engine/types'
import type { Platform } from '../platform/platform'
import { SelectionPanel } from './SelectionPanel'

const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}
let store: AppStore
const GROUP: DecapGroup = {
  name: '100n 0402', n: 2, c: 100e-9, esr: 0.02, esl: 9e-10, derate: 1, source: 'user', confirmed: true, unconfirmed_fields: [],
  refs: ['C1', 'C2'], esl_body: 4e-10, mounts: [3.2e-10, 3e-10],
}
const pdn = { f: [1], z: [1], z_lo: [1], z_hi: [1], z_target: 1, f_max: 1, markers: { M1: null, M2: [1, 1], M3: null }, unconfirmed: [], warnings: [], decaps: [GROUP], share: {}, z_elem: {}, findings: [] } as unknown as PdnResult

function setup(pick: Pick3d, o: { solved?: boolean; mount?: Partial<MountRecord>; pdn?: boolean; stale?: boolean; group?: Partial<DecapGroup>; rail?: Partial<typeof FAKE_RAIL>; ret?: { converged: boolean; warnings: { text: string; severity: string }[] } } = {}) {
  store = createAppStore(new FakeClient().asClient(), platform)
  const wire = fakeScene({ board_id: 'b1', rail: FAKE_RAIL, ...(o.solved === false ? {} : { dc_job_id: 'j1' }) })
  if (o.mount) wire.decaps[0].mount = { ...wire.decaps[0].mount, ...o.mount }
  if (o.ret && wire.dc_status) wire.dc_status = { ...wire.dc_status, return: o.ret as NonNullable<typeof wire.dc_status>['return'] }
  store.setState(s => ({
    view3d: { ...s.view3d, scene: decodeScene(wire), status: 'ready', forJob: o.solved === false ? undefined : 'j1', forRail: FAKE_RAIL, stale: !!o.stale },
    pdn: o.pdn ? { stale: false, result: { ...pdn, decaps: [{ ...GROUP, ...o.group }] } as PdnResult, forRail: { ...FAKE_RAIL, ...o.rail } } : { stale: false },
    selection: { nets: [], parts: [], zones: [], vias: [], isolate: false, pick3d: pick },
  }))
  return render(<StoreProvider store={store}><SelectionPanel /></StoreProvider>)
}
const block = () => screen.getByRole('group', { name: /^3D / })
const text = () => block().textContent ?? ''

test('decap: body ESL from the PDN result, mount L split surface / via, dominant, formula, used in PDN', () => {
  setup({ kind: 'decap', ref: 'C1' }, { pdn: true })
  const t = text()
  expect(t).toContain('C1')
  expect(t).toMatch(/Body ESL\s*400 pH/)
  expect(t).toMatch(/Mount L\s*320 pH/)
  expect(t).toMatch(/Surface\s*140 pH/)
  expect(t).toMatch(/Via\s*180 pH/)
  expect(t).toMatch(/Dominant\s*via count/)
  expect(t).toContain('L = surface strip over the plane + via pair (Grover; Novak)')
  expect(t).toMatch(/In PDN\s*no/) // FAKE_RAIL has computed_mount_l off
})

test('decap: without a PDN result the body ESL says to run PDN; a fallback mount names its reason', () => {
  setup({ kind: 'decap', ref: 'C1' }, {
    mount: { mount_h: null, surface_h: null, via_h: null, dominant: null, formula: null, error: 'not locally connected: nearest via 11.0 mm away (limit 10 mm)', used_in_pdn: true, mean_of_group: true },
  })
  const t = text()
  expect(t).toMatch(/Body ESL\s*run PDN/)
  expect(t).toContain('not locally connected: nearest via 11.0 mm away (limit 10 mm)')
  expect(t).toMatch(/flat default/)
  expect(t).toMatch(/In PDN\s*yes · group mean/)
})

test('decap with no body ESL (switch off): the total ESL is labelled as such, not "Body ESL"; the computed mount L is not used', () => {
  setup({ kind: 'decap', ref: 'C1' }, { pdn: true, group: { esl_body: null } })
  const t = text()
  expect(t).not.toContain('Body ESL')
  expect(t).toMatch(/ESL \(PDN, total\)\s*900 pH/)
  expect(t).toContain('includes flat 300 pH mount')
  expect(t).toMatch(/Mount L\s*320 pH.*computed \(not used in PDN\)/)
})

test('decap with no body ESL and the switch on: a total ESL override won', () => {
  setup({ kind: 'decap', ref: 'C1' }, { pdn: true, group: { esl_body: null }, rail: { computed_mount_l: true } })
  const t = text()
  expect(t).not.toContain('Body ESL')
  expect(t).toMatch(/ESL \(PDN, total\)\s*900 pH/)
  expect(t).toContain('user total override')
  expect(t).not.toContain('flat 300 pH')
  expect(t).toMatch(/Mount L\s*320 pH.*computed \(not used in PDN\)/)
})

test('decap with no body ESL, switch off, but a user total esl_h override: "user total override"', () => {
  setup({ kind: 'decap', ref: 'C1' }, { pdn: true, group: { esl_body: null }, rail: { decap: [{ name: '100n 0402', esl_h: 9e-10 }] } })
  const t = text()
  expect(t).toMatch(/ESL \(PDN, total\)\s*900 pH/)
  expect(t).toContain('user total override')
  expect(t).not.toContain('flat 300 pH')
})

test('via: each segment with current, limit, % and connected state; over the limit marked', () => {
  setup({ kind: 'via', name: 'via 2', net: 'VDD', at: [8, 8] })
  const rows = within(block()).getAllByRole('row')
  expect(rows).toHaveLength(2)
  expect(rows[0].textContent).toContain('F.Cu → In1.Cu')
  expect(rows[0].textContent).toContain('2.00 A')
  expect(rows[0].textContent).toContain('1.40 A')
  expect(rows[0].textContent).toContain('143 %')
  expect(rows[0].dataset.overLimit).toBe('true')
})

test('via before a DC run: not solved; stale: the STALE pill', () => {
  setup({ kind: 'via', name: 'via 0', net: 'VDD', at: [3, 2] }, { solved: false })
  expect(text()).toContain('not solved')
  act(() => { store.setState(s => ({ view3d: { ...s.view3d, forJob: 'j1', scene: decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL, dc_job_id: 'j1' })), stale: true } })) })
  expect(text()).toContain('1.20 A')
  expect(text()).toContain('STALE')
})

test('sheet: layer, net and max J in the region', () => {
  setup({ kind: 'sheet', layer: 'In2.Cu', net: 'VDD' })
  const t = text()
  expect(t).toMatch(/Layer\s*In2.Cu/)
  expect(t).toMatch(/Net\s*VDD \(rail\)/)
  expect(t).toMatch(/Max \|J\|\s*0\.857 A\/mm/) // ramp(4, 4, 1.0): (3 + 2 + 1) / 7, last cell NaN
})

test('a 3D selection whose part is no longer in the scene shows nothing for it', () => {
  setup({ kind: 'decap', ref: 'C99' })
  expect(screen.queryByRole('group', { name: /^3D / })).toBeNull()
})

test('a return via and a return sheet carry the return solve\'s own provenance, not the rail\'s (final review I4)', () => {
  const ret = { converged: false, warnings: [{ text: 'GND return: default stackup', severity: 'unvalidated' }] }
  setup({ kind: 'via', name: 'via 1', net: 'GND', at: [2, 3] }, { ret })
  expect(text()).toContain('✗ not converged')
  expect(text()).toContain('UNVALIDATED')
  act(() => { store.setState(s => ({ selection: { ...s.selection, pick3d: { kind: 'via', name: 'via 0', net: 'VDD', at: [3, 2] } } })) })
  expect(text()).toContain('✓ converged') // the rail via: the rail's own state
  expect(text()).not.toContain('UNVALIDATED')
  act(() => { store.setState(s => ({ selection: { ...s.selection, pick3d: { kind: 'sheet', layer: 'In1.Cu', net: 'GND' } } })) })
  expect(text()).toContain('✗ not converged')
})

test('all rails: a return via shows the combined current and says so; without combined via currents it says it is this rail\'s own', async () => {
  const { fakeGndCombined } = await import('../engine/fakeTransport')
  const { decodeGndCombined } = await import('../engine/decode')
  setup({ kind: 'via', name: 'via 1', net: 'GND', at: [2, 3] })
  const comb = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1', 'j2'] }, { j1: 'VDD', j2: 'VCC' }))
  act(() => { store.setState(s => ({ view3d: { ...s.view3d, returnMode: 'all', combined: comb } })) })
  expect(text()).toContain('2.20 A')
  expect(text()).toContain('all rails combined')
  const { vias: _v, ...old } = comb
  act(() => { store.setState(s => ({ view3d: { ...s.view3d, combined: old as typeof comb } })) })
  expect(text()).toContain('1.10 A')
  expect(text()).toContain("this rail's own return (the view shows all rails)")
})
