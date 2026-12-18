import { describe, expect, test } from 'vitest'
import type { DecapGroup } from '../engine/types'
import { confirmEntry, withDecapOverride } from './decap'

const g = (fields: string[], esl_body: number | null = null) =>
  ({ name: 'C0402 100n', n: 2, c: 1e-7, esr: 0.01, esl: 4e-10, derate: 0.8, source: 'library', confirmed: false,
     unconfirmed_fields: fields, refs: ['C1', 'C2'], esl_body, mounts: [] }) as unknown as DecapGroup

describe('confirmEntry', () => {
  test('every confirmable pending field with the value shown', () => {
    expect(confirmEntry(g(['c', 'esr', 'esl_body', 'mount'], 2e-10))).toEqual({ c_f: 1e-7, esr_ohm: 0.01, esl_body_h: 2e-10 })
  })
  test('null when nothing is confirmable: only the computed mount, or a body ESL with no value', () => {
    expect(confirmEntry(g(['mount']))).toBeNull()
    expect(confirmEntry(g(['esl_body', 'mount'], null))).toBeNull()
  })
})

test('withDecapOverride merges into the group entry', () => {
  expect(withDecapOverride([{ name: 'A', c_f: 1 }], 'A', { esr_ohm: 2 })).toEqual([{ name: 'A', c_f: 1, source: 'user', confirmed: true, esr_ohm: 2 }])
})
