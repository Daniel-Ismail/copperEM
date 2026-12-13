import { railStatus, worstStatus } from './status'

test('worst member status follows Fail > Not signed off > Review class > Not run > Confirm IBIS > Planned > Pass', () => {
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class', 'Not signed off', 'Fail'])).toBe('Fail')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class', 'Not signed off'])).toBe('Not signed off')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class'])).toBe('Review class')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run'])).toBe('Not run')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS'])).toBe('Confirm IBIS')
  expect(worstStatus(['Pass', 'Planned'])).toBe('Planned')
  expect(worstStatus(['Pass'])).toBe('Pass')
})

const cls = { net: 'VDD', cls: 'power', rule: 0, reason: '', confirmed: true } as never
const dcState = { stale: false, result: { converged: true, passed: true, warnings: [], findings: [] } } as never
const pdnState = (unconfirmed: string[]) => ({ stale: false, result: { findings: [], markers: { M1: null }, warnings: [], decaps: [], unconfirmed } }) as never

test('rail reaches Pass when unconfirmed is an empty list', () => {
  expect(railStatus(cls, dcState, pdnState([]))).toEqual({ status: 'Pass' })
  expect(railStatus(cls, dcState, pdnState(['VRM model'])).status).toBe('Not signed off')
})

import { dcTags, pdnTags } from './status'

const w = (severity: string) => [{ severity, text: 'x' }]
describe('provenance tags', () => {
  test('dcTags: STALE, NOT CONVERGED, UNVALIDATED in that order', () => {
    expect(dcTags({ stale: false, result: { converged: true, warnings: [] } } as never)).toEqual([])
    expect(dcTags({ stale: true, result: { converged: false, warnings: w('unvalidated') } } as never)).toEqual(['STALE', 'NOT CONVERGED', 'UNVALIDATED'])
    expect(dcTags({ stale: false, result: { converged: true, warnings: w('info') } } as never)).toEqual([])
    expect(dcTags({ stale: true } as never)).toEqual([])
  })
  test('pdnTags: STALE, UNVALIDATED', () => {
    expect(pdnTags({ stale: false, result: { warnings: [] } } as never)).toEqual([])
    expect(pdnTags({ stale: true, result: { warnings: w('unvalidated') } } as never)).toEqual(['STALE', 'UNVALIDATED'])
    expect(pdnTags({ stale: true } as never)).toEqual([])
  })
})
