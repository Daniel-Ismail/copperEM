import { expect, test } from 'vitest'
import type { PowerTree, Rail } from '../engine/types'
import { copyValues, draftErrors, draftOf, editPart, idleParts, num, partGaps, rowsOf, sinksOf, treeOf } from './powerTree'

const TREE: PowerTree = {
  supply: { ref: 'J1', net: 'VIN', voltage: 12 }, ground: 'GND', ignored: ['U9'],
  converters: [
    { ref: 'U2', kind: 'ldo', in_net: '+5V', out_net: '+3V3', voltage: 3.3, iq_a: 0.005, confirmed: true },
    { ref: 'U1', kind: 'buck', in_net: 'VIN', out_net: 'SW_OUT', voltage: 5, eff_min: 0.07, eff_max: 0.93, out_ref: 'L1', confirmed: true },
  ],
  links: [{ ref: 'R1', from_net: 'SW_OUT', to_net: '+5V', r_ohm: 0.0005, kind: 'link', confirmed: false }],
}
const RAILS: Rail[] = [
  { net: '+3V3', voltage: 3.3, source: { ref: 'U2' }, sinks: [{ ref: 'U3', current_a: 0.5, min_a: 0.1 }] },
  { net: 'OTHER', voltage: 1, source: { ref: 'U7' }, sinks: [{ ref: 'U8', current_a: 1 }] },
]

test('a tree goes through the window unchanged, percent and milliohms included', () => {
  const d = draftOf(TREE, RAILS)
  expect(d.parts.map((p) => [p.ref, p.effMin, p.r, p.iq])).toEqual([['U2', '', '', '5'], ['U1', '7', '', ''], ['R1', '', '0.5', '']])
  expect(treeOf(d)).toEqual(TREE)
  expect(sinksOf(d)).toEqual({ '+3V3': RAILS[0].sinks })
  expect(draftErrors(d)).toEqual([])
})

test('the parts come in tree order with their depth, a part nothing leads to last', () => {
  const d = draftOf({ ...TREE, links: [...TREE.links, { ref: 'F1', from_net: 'X', to_net: 'Y', confirmed: false }] }, RAILS)
  expect(rowsOf(d).map((r) => [r.part.ref, r.depth, r.loose])).toEqual([['U1', 1, false], ['R1', 2, false], ['U2', 3, false], ['F1', 1, true]])
})

test('a loop in the drawing ends', () => {
  const d = draftOf({ ...TREE, links: [{ ref: 'A', from_net: 'VIN', to_net: 'Q' }, { ref: 'B', from_net: 'Q', to_net: 'VIN' }], converters: [] }, [])
  expect(rowsOf(d).map((r) => r.part.ref)).toEqual(['A', 'B'])
})

test('a value not entered is left out and named; a wrong one is an error and never a number', () => {
  let d = draftOf({ ...TREE, converters: [{ ref: 'U1', kind: 'buck', in_net: 'VIN', out_net: 'SW_OUT' }] }, [])
  expect(partGaps(d.parts[0])).toEqual(['output voltage', 'lowest efficiency', 'highest efficiency'])
  expect(treeOf(d).converters[0]).toEqual({ ref: 'U1', kind: 'buck', in_net: 'VIN', out_net: 'SW_OUT', confirmed: false })
  const id = d.parts[0].id
  d = editPart(d, id, { effMin: '0.85', effMax: '93' })
  expect(draftErrors(d)[0]).toContain('must be 1 to 100 %') // a fraction typed where percent is asked
  d = editPart(d, id, { effMin: '95' })
  expect(draftErrors(d)).toEqual(['U1: lowest efficiency the lowest is above the highest'])
  expect(num('1,2')).toBeNull()
  expect(num('-1')).toBeNull()
  expect(num('')).toBeNull()
})

test('a change takes the confirmation back', () => {
  const d = draftOf(TREE, RAILS)
  expect(editPart(d, d.parts[1].id, { voltage: '5.1' }).parts.map((p) => p.confirmed)).toEqual([true, false, false])
  expect(editPart(d, d.parts[2].id, { confirmed: true }).parts[2].confirmed).toBe(true)
})

test('copying fills only converters without an efficiency', () => {
  const d = draftOf({ ...TREE, converters: [...TREE.converters, { ref: 'U4', kind: 'boost', in_net: '+5V', out_net: '+9V', confirmed: true }] }, [])
  const c = copyValues(d, d.parts[1])
  expect(c.parts.map((p) => [p.ref, p.effMin, p.effMax, p.confirmed])).toEqual([['U2', '', '', true], ['U1', '7', '93', true], ['U4', '7', '93', false], ['R1', '', '', false]])
})

test('loads: a lowest current above the highest and a part listed twice are errors', () => {
  const d = draftOf(TREE, RAILS)
  d.loads['+3V3'] = [{ ref: 'U3', max: '0.1', min: '0.2' }, { ref: 'U3', max: '1', min: '' }]
  expect(draftErrors(d)).toEqual(['U3 on +3V3: the lowest current is above the highest', 'U3 is listed twice on +3V3'])
})

test('a branch without a load is idle; an operating current or a load behind it puts it to use', () => {
  const extra = { ...TREE, converters: [...TREE.converters, { ref: 'U5', kind: 'ldo' as const, in_net: '+5V', out_net: '+1V8' }] }
  const idle = (d: ReturnType<typeof draftOf>) => d.parts.filter((p) => idleParts(d).has(p.id)).map((p) => p.ref)
  expect(idle(draftOf(extra, RAILS))).toEqual(['U5'])
  expect(idle(draftOf({ ...extra, converters: extra.converters.map((c) => ({ ...c, iq_a: 0 })) }, []))).toEqual(['U2', 'U1', 'U5', 'R1'])
  expect(idle(draftOf(extra, []))).toEqual(['U5']) // U2's own current flows through U1 and R1
})
