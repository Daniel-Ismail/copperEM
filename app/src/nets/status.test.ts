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

describe('R65: the app status and the report verdict agree', () => {
  const f = (severity: string, rule: string) => ({ id: 'x', severity, rule, title: '', why: '', fix: '', layer: '', at_mm: null, f_hz: null, net: null, value: '', limit: '' })
  const dcWith = (findings: unknown[]) => ({ stale: false, result: { converged: true, passed: true, warnings: [], findings } }) as never
  const pdnWith = (findings: unknown[]) => ({ stale: false, result: { findings, markers: { M1: null }, warnings: [], decaps: [], unconfirmed: [] } }) as never

  test('a Pass with warn findings in DC or PDN reads "Pass · N warnings"; info findings do not count', () => {
    const r = railStatus(cls, dcWith([f('warn', 'VIA-CURRENT'), f('info', 'DC-NOTE')]), pdnWith([f('warn', 'DC-BAND')]))
    expect(r.status).toBe('Pass')
    expect(r.label).toBe('Pass · 2 warnings')
    expect(r.reason).toMatch(/2 warn findings/)
    expect(railStatus(cls, dcWith([f('warn', 'VIA-CURRENT')]), pdnWith([])).label).toBe('Pass · 1 warning')
    expect(railStatus(cls, dcWith([]), pdnWith([])).label).toBeUndefined()
  })

  test('an unconfirmed rail net class keeps a clean result Not signed off, as the report does', () => {
    const r = railStatus({ ...(cls as object), confirmed: false } as never, dcWith([f('warn', 'VIA-CURRENT')]), pdnWith([]))
    expect(r.status).toBe('Not signed off')
    expect(r.reason).toMatch(/net class not confirmed/)
    expect(r.label).toBeUndefined()
  })
})

describe('LIVE results (Task 13 fix round 1)', () => {
  const live = { sha256: 'a'.repeat(64), snapshotPath: '/s/x.kicad_pcb.zst', stale: false }
  const dcOk = { stale: false, result: { converged: true, passed: true, warnings: [], findings: [] } }
  const pdnOk = { stale: false, result: { findings: [], markers: { M1: null }, warnings: [], decaps: [], unconfirmed: [] } }

  test('a live result is not shown as Pass', () => {
    expect(railStatus(cls, dcOk as never, pdnOk as never).status).toBe('Pass')
    for (const [d, p] of [[{ ...dcOk, live }, pdnOk], [dcOk, { ...pdnOk, live }]]) {
      const r = railStatus(cls, d as never, p as never)
      expect(r.status).toBe('Not signed off')
      expect(r.reason).toMatch(/solved live from KiCad \(board not saved\)/)
    }
    // a live FAIL stays a FAIL
    const failed = { stale: false, live, result: { converged: true, passed: false, warnings: [], findings: [] } }
    expect(railStatus(cls, failed as never, pdnOk as never).status).toBe('Fail')
  })

  test('tags: LIVE, STALE replaces it for edit-stale and live-stale alike', () => {
    const r = { converged: true, warnings: [] }
    expect(dcTags({ stale: false, live, result: r } as never)).toEqual(['LIVE'])
    expect(dcTags({ stale: false, live: { ...live, stale: true }, result: r } as never)).toEqual(['STALE'])
    expect(dcTags({ stale: true, live, result: r } as never)).toEqual(['STALE'])
    expect(pdnTags({ stale: false, live, result: { warnings: [] } } as never)).toEqual(['LIVE'])
    expect(pdnTags({ stale: false, live: { ...live, stale: true }, result: { warnings: [] } } as never)).toEqual(['STALE'])
  })
})
