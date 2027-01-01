import { expect, test } from 'vitest'
import type { SiSpec, SiSuggestion } from '../engine/types'
import { draftErrors, draftOf, editEntry, moveToNew, specOf, unused } from './siSetup'

const FOUND: SiSuggestion = {
  targets: [
    { label: 'Clocks', kind: 'diff', ohm: 100, pairs: [['CK_P', 'CK_N'], ['REF_P', 'REF_N']], reason: 'net class' },
    { label: 'Pairs', kind: 'diff', ohm: null, pairs: [['USB_P', 'USB_N']], reason: 'names' },
  ],
  groups: [{ name: 'DQ[0..2]', nets: ['DQ0', 'DQ1', 'DQ2'], pairs: [], start: 'U1', end: 'U2', reason: 'bus' }],
  series: [{ ref: 'R1', value: '33R', nets: ['A', 'B'], reason: 'in line' }],
  pairs: [], signals: [], references: ['GND'], netclasses: {},
}
const SPEC: SiSpec = {
  targets: [{ label: 'USB', kind: 'diff', ohm: 90, tol_pct: 10, pairs: [['USB_P', 'USB_N']], skew_ps: 5, confirmed: true }], groups: [], accepted: [{ net: 'X', layer: 'F.Cu', x_mm: 1, y_mm: 2, length_mm: 1, reason: 'r' }],
}

test('a suggestion never brings a tolerance or a limit, and stays out of the project without one', () => {
  const d = draftOf(undefined, FOUND)
  expect(d.targets.map((t) => [t.ohm, t.tol])).toEqual([['100', ''], ['', '']])
  expect([...d.targets, ...d.groups].every(unused)).toBe(true)
  expect(draftErrors(d)).toEqual([])
  expect(specOf(d)).toEqual({ targets: [], groups: [], accepted: [], series: ['R1'] })
})

test('the settings of the project come back unchanged, with only what is new suggested beside them', () => {
  expect(specOf(draftOf(SPEC, null))).toEqual(SPEC)
  const d = draftOf(SPEC, FOUND)
  expect(d.targets.map((t) => t.label)).toEqual(['USB', 'Clocks'])
  expect(d.series).toEqual([{ ref: 'R1', on: false, why: '33R: in line' }]) // the project decided without it
  expect(specOf(d)).toEqual(SPEC)
})

test('a change takes the confirmation away; missing and doubled entries are named', () => {
  let d = draftOf(SPEC, FOUND)
  const [usb, clocks] = d.targets
  d = editEntry(d, usb.id, { tol: '8' })
  expect(d.targets[0].confirmed).toBe(false)
  d = editEntry(d, clocks.id, { tol: '10', ohm: '' })
  expect(draftErrors(d)[0]).toBe('Clocks: enter the impedance')
  d = editEntry(d, clocks.id, { ohm: '100', members: [...clocks.members, ['USB_P', 'USB_N']] })
  expect(draftErrors(d)).toEqual(['USB_P is in USB and in Clocks'])
  expect(draftErrors(editEntry(draftOf(SPEC, null), -1, {}))).toEqual([])
  expect(draftErrors(editEntry(d, clocks.id, { tol: '1o' }))[0]).toMatch(/tolerance/)
})

test('ticked pairs move to a target of their own, beside the one they left', () => {
  const d = draftOf(undefined, FOUND), m = moveToNew(d, d.targets[0].id, new Set(['REF_P']))
  expect(m.draft.targets.map((t) => [t.label, t.members])).toEqual([['Clocks', [['CK_P', 'CK_N']]], ['Clocks 2', [['REF_P', 'REF_N']]], ['Pairs', [['USB_P', 'USB_N']]]])
  expect(m.draft.targets[1]).toMatchObject({ id: m.id, kind: 'diff', ohm: '', tol: '' })
})
