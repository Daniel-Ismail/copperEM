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

test('with the GND return in the budget and no solved return the rail is not signed off, naming why (never a silent pass)', () => {
  const dc = { stale: false, result: { converged: true, passed: null, warnings: [], findings: [], budget_mode: 'rail+return', return_error: "return net 'GND': sink U5 pad 3 is on copper of 'GND' not connected to source U3" } } as never
  const r = railStatus(cls, dc, pdnState([]))
  expect(r.status).toBe('Not signed off'); expect(r.reason).toContain('GND return not solved: return net')
})

test('a failing rail whose GND return was not solved names that too (FAIL with that reason added)', () => {
  const dc = { stale: false, result: { converged: true, passed: null, warnings: [], findings: [], budget_mode: 'rail+return', return_error: "return net 'GND': no pad of U5" } } as never
  const pdn = { stale: false, result: { findings: [{ severity: 'fail' }], markers: { M1: null }, warnings: [], decaps: [], unconfirmed: [] } } as never
  const r = railStatus(cls, dc, pdn)
  expect(r.status).toBe('Fail')
  expect(r.reason).toBe("PDN impedance exceeds its target; GND return not solved: return net 'GND': no pad of U5")
})

describe('the engine holds a rail on its own reasons (docs/rpc.md `hold`)', () => {
  const relief = 'C1 reaches its plate through a thermal relief, a form the 2D model reads low against FastHenry (path_mixed_rail_spokes -31.4 %)'
  const port = { name: 'C1', kind: 'decap', ref: 'C1', at_mm: [3, 2], layer: 'F.Cu', n_vias: 2, connection: 'vias' }
  const pdnHeld = (hold: string[] | undefined, reliefPads: string[]) => ({
    stale: false,
    result: { findings: [], markers: { M1: null }, warnings: [], decaps: [], unconfirmed: [], ports: [{ ...port, relief: reliefPads }], ...(hold && { hold }) },
  }) as never

  test('a rail with a port in the relief form that would pass reads Not signed off, with the engine\'s reason', () => {
    expect(railStatus(cls, dcState, pdnHeld([], []))).toEqual({ status: 'Pass' })
    expect(railStatus(cls, dcState, pdnHeld(undefined, []))).toEqual({ status: 'Pass' })  // an older engine: no `hold`
    expect(railStatus(cls, dcState, pdnHeld([relief], ['1']))).toEqual({ status: 'Not signed off', reason: relief })
  })

  test('every engine reason is shown once, after the app\'s own, and a FAIL stays a FAIL', () => {
    const live = { sha256: 'a'.repeat(64), snapshotPath: '/s/x.kicad_pcb.zst', stale: false }
    const r = railStatus({ ...(cls as object), confirmed: false } as never, dcState, { ...(pdnHeld([relief, 'solved live from KiCad (board not saved)'], ['1']) as object), live } as never)
    expect(r).toEqual({ status: 'Not signed off', reason: `${relief}; solved live from KiCad (board not saved); net class not confirmed` })
    const over = { stale: false, result: { ...(pdnHeld([relief], ['1']) as { result: object }).result, markers: { M1: [1e7, 0.05] } } } as never
    expect(railStatus(cls, dcState, over)).toEqual({ status: 'Fail', reason: 'PDN impedance exceeds its target' })
  })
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

describe('GND-RISE counts like the other fails', () => {
  const gndRise = (ref: string) => ({ id: 'IR-002', severity: 'fail', rule: 'GND-RISE', title: `IR drop + GND rise at ${ref} exceeds budget`, why: '', fix: '', net: 'GND', layer: null, at_mm: null, f_hz: null, value: null, limit: null })
  const pdnOk = { stale: false, result: { findings: [], markers: { M1: null }, warnings: [], decaps: [], unconfirmed: [] } } as never

  test('a load that fails only with its own GND rise makes the rail Fail, naming the GND rise', () => {
    const dc = { stale: false, result: { converged: true, passed: false, warnings: [], findings: [gndRise('U5')], budget_mode: 'rail+return', return_error: null, budget_v: 0.025, load_drops: { U1: 0.02, U5: 0.022 }, load_total_v: { U1: 0.024, U5: 0.027 } } } as never
    const r = railStatus(cls, dc, pdnOk)
    expect(r.status).toBe('Fail')
    expect(r.reason).toBe('DC IR drop + GND rise is over budget at U5 (GND-RISE)')
  })

  test('a GND-RISE fail finding is a Fail even if passed were not false', () => {
    const dc = { stale: false, result: { converged: true, passed: true, warnings: [], findings: [gndRise('U1'), gndRise('U5')], budget_mode: 'rail+return', return_error: null, budget_v: 0.025, load_drops: { U1: 0.02, U5: 0.022 }, load_total_v: { U1: 0.026, U5: 0.027 } } } as never
    const r = railStatus(cls, dc, pdnOk)
    expect(r.status).toBe('Fail')
    expect(r.reason).toBe('DC IR drop + GND rise is over budget at U1, U5 (GND-RISE)')
  })

  test('without the per-load totals the GND-RISE findings are counted', () => {
    const dc = { stale: false, result: { converged: true, passed: false, warnings: [], findings: [gndRise('U1'), gndRise('U5')], budget_mode: 'rail+return', return_error: null } } as never
    expect(railStatus(cls, dc, pdnOk).reason).toBe('DC IR drop + GND rise is over budget at 2 loads (GND-RISE)')
  })

  test('a rail drop over budget alone keeps its own reason', () => {
    const dc = { stale: false, result: { converged: true, passed: false, warnings: [], findings: [{ ...gndRise('U1'), rule: 'DC-DROP' }], budget_mode: 'rail+return', return_error: null } } as never
    expect(railStatus(cls, dc, pdnOk).reason).toBe('DC IR drop is over budget')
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
