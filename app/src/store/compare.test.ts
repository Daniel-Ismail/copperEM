import type { PowerTree, Rail } from '../engine/types'
import { ALL, changes, keep, moved, record, settingsOf, type RunRecord } from './compare'

const run = (over: Partial<RunRecord> = {}): RunRecord => ({ of: 'V', at: '10:00', sha256: 'a', settings: 's', loads: [{ net: 'V', ref: 'U1', total_v: 0.02, budget_v: 0.03 }], over: 0, ...over })
const rails: Rail[] = [{ net: 'V', voltage: 1, source: { ref: 'U9' }, sinks: [{ ref: 'U1', current_a: 1 }], ripple_pct: 3 }]
const tree = { supply: { ref: 'J1', net: 'VIN', voltage: 5 }, ground: 'GND', links: [], ignored: [], converters: [{ ref: 'U9', kind: 'ldo', in_net: 'VIN', out_net: 'V', voltage: 1, confirmed: false }] } as PowerTree

test('each run moves the one before it back, and a kept run stays', () => {
  const a = run(), b = run({ at: '10:05' }), c = run({ at: '10:10' })
  let h = keep(record({}, a), 'V', true)
  h = record(record(h, b), c)
  expect(h.V).toEqual({ last: c, previous: b, kept: a })
  expect(keep(h, 'V', false).V.kept).toBeUndefined()
})

test('the largest change comes first, and a load of one run only has no change', () => {
  const l = (ref: string, total_v: number) => ({ net: 'V', ref, total_v, budget_v: 0.03 })
  const got = changes(run({ loads: [l('U1', 0.02), l('U2', 0.01), l('U3', 0.01)] }), run({ loads: [l('U1', 0.021), l('U2', 0.004), l('U4', 0.01)] }))
  expect(got.map((x) => x.ref)).toEqual(['U4', 'U3', 'U2', 'U1'])
  expect(got[0].before).toBeUndefined()
  expect([moved(0.02, 0.02005), moved(0.02, 0.021)]).toEqual([false, true])
})

test('settings: a confirmation is no change, a current is; the tree does not read impedance settings', () => {
  const of = (t: PowerTree, r: Rail[]) => settingsOf(t, r, ALL)
  expect(of({ ...tree, converters: [{ ...tree.converters[0], confirmed: true }] }, rails)).toBe(of(tree, rails))
  expect(of(tree, [{ ...rails[0], ripple_pct: 5 }])).toBe(of(tree, rails))
  expect(of(tree, [{ ...rails[0], sinks: [{ ref: 'U1', current_a: 2 }] }])).not.toBe(of(tree, rails))
  expect(settingsOf(tree, [{ ...rails[0], ripple_pct: 5 }], 'V')).not.toBe(settingsOf(tree, rails, 'V'))
})
