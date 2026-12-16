import { decodeF32 } from './decode'

test('decodeF32 keeps NaN and checks length', () => {
  const f = new Float32Array([1.5, NaN, -2]); const b64 = Buffer.from(f.buffer).toString('base64')
  const out = decodeF32(b64, 3); expect(out[0]).toBe(1.5); expect(Number.isNaN(out[1])).toBe(true)
  expect(out[2]).toBe(-2)
  expect(() => decodeF32(b64, 4)).toThrow(RangeError)
})

import { decodeDcResult, decodeGndCombined, decodeScene } from './decode'
import { fakeDcResult, fakeGndCombined, fakeScene, FAKE_RAIL } from './fakeTransport'

test('decodeScene decodes each net\'s J to a Float32Array of nx * ny and keeps the rest as sent', () => {
  const w = fakeScene({ board_id: 'b1', rail: FAKE_RAIL, dc_job_id: 'j1' })
  const s = decodeScene(w)
  const f = s.layers.find(l => l.name === 'In2.Cu')!.nets.VDD.j!
  expect(f.a_per_mm).toBeInstanceOf(Float32Array)
  expect(f.a_per_mm).toHaveLength(f.grid.nx * f.grid.ny)
  // round trip: the same floats the fixture encoded
  const raw = w.layers.find(l => l.name === 'In2.Cu')!.nets.VDD.j!.a_per_mm
  expect(Array.from(f.a_per_mm)).toEqual(Array.from(new Float32Array(Uint8Array.from(atob(raw), c => c.charCodeAt(0)).buffer)))
  expect(s.vias).toEqual(w.vias); expect(s.decaps).toEqual(w.decaps); expect(s.stackup).toEqual(w.stackup)
  expect(s.stale_keys).toEqual({ dc_job_id: 'j1' }); expect(s.region_mm).toEqual(w.region_mm)
})

test('decodeScene keeps a null J (no solve) null', () => {
  const s = decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL }))
  expect(s.layers.every(l => Object.values(l.nets).every(n => n.j === null))).toBe(true)
  expect(s.dc_status).toBeNull()
})

test('decodeDcResult decodes the rail maps and the return block J on the return grid', () => {
  const w = fakeDcResult()
  const r = decodeDcResult(w)
  expect(r.drop).toHaveLength(w.grid.layers.length); expect(r.j[0]).toHaveLength(w.grid.nx * w.grid.ny)
  expect(r.return!.j).toHaveLength(w.return!.grid.layers.length)
  expect(r.return!.j[0]).toHaveLength(w.return!.grid.nx * w.return!.grid.ny)
  expect('j_a_per_mm' in r.return!).toBe(false)
  expect(r.budget_mode).toBe('rail+return'); expect(r.load_total_v).toEqual(w.load_total_v); expect(r.return_error).toBeNull()
})

test('fakeGndCombined maps job ids to rails: two rails are both included and add up; an unmapped id is skipped', () => {
  const one = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['a'] }, { a: 'VDD', b: 'VDDQ' }))
  const two = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['a', 'b', 'z'] }, { a: 'VDD', b: 'VDDQ' }))
  expect(two.included).toEqual(['VDD', 'VDDQ']); expect(two.skipped).toEqual([{ rail: 'z', reason: 'unknown job id' }])
  expect(two.rise[0][1]).toBeCloseTo(2 * one.rise[0][1])
  const sup = fakeGndCombined({ board_id: 'b1', job_ids: ['a', 'c'] }, { a: 'VDD', c: 'VDD' })
  expect(sup.included).toEqual(['VDD']); expect(sup.skipped).toEqual([{ rail: 'VDD', reason: 'superseded by a more recent job of this rail' }])
})

test('decodeDcResult of a result without the return fields reads as rail-only, return not solved', () => {
  const { return: _r, return_error: _e, budget_mode: _b, load_total_v: _l, ...old } = fakeDcResult()
  const r = decodeDcResult(old as never)
  expect(r.return).toBeNull(); expect(r.return_error).toBeNull(); expect(r.budget_mode).toBe('rail'); expect(r.load_total_v).toBeNull()
})

test('decodeGndCombined decodes j and rise; nothing combined gives empty maps', () => {
  const g = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1'] }))
  expect(g.included).toEqual(['VDD']); expect(g.j[0]).toBeInstanceOf(Float32Array); expect(g.rise[0]).toHaveLength(g.grid!.nx * g.grid!.ny)
  const none = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: [] }))
  expect(none.grid).toBeNull(); expect(none.j).toEqual([]); expect(none.rise).toEqual([])
})
