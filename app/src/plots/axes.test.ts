import type { PdnResult } from '../engine/types'
import { fmtEng, logScale, logTicks, nearestIndex, yRange } from './axes'

test('log ticks are decades', () => expect(logTicks(1e5, 1e9).major).toEqual([1e5, 1e6, 1e7, 1e8, 1e9]))

test('log minor ticks are 2..9 times each decade, inside the range only', () => {
  const t = logTicks(1e5, 1e6)
  expect(t.major).toEqual([1e5, 1e6])
  expect(t.minor).toEqual([2e5, 3e5, 4e5, 5e5, 6e5, 7e5, 8e5, 9e5])
  expect(logTicks(3e5, 4e6).minor).toEqual([3e5, 4e5, 5e5, 6e5, 7e5, 8e5, 9e5, 2e6, 3e6, 4e6])
})

test('log ticks cover fractional decades (milliohms)', () => {
  expect(logTicks(2e-3, 3).major).toEqual([0.01, 0.1, 1])
})

test('engineering format', () => {
  expect(fmtEng(0.0085, 'Ω')).toBe('8.50 mΩ')
  expect(fmtEng(990e3, 'Hz')).toBe('990 kHz')
  expect(fmtEng(0.0355, 'V')).toBe('35.5 mV')
})

test('engineering format takes the number of significant digits, for compact axis labels', () => {
  expect(fmtEng(0.01, 'Ω', 1)).toBe('10 mΩ')
  expect(fmtEng(1e6, 'Hz', 1)).toBe('1 MHz')
  expect(fmtEng(0.0123456, 'Ω', 4)).toBe('12.35 mΩ')
})

test('nearestIndex snaps in log space', () => {
  expect(nearestIndex([1e5, 1e6, 1e7], 2.9e5)).toBe(0) // 2.9e5 is nearer 1e5 in log space (3.16e5 is the midpoint)
  expect(nearestIndex([1e5, 1e6, 1e7], 3.3e5)).toBe(1)
  expect(nearestIndex([1e5, 1e6, 1e7], 1e3)).toBe(0)
  expect(nearestIndex([1e5, 1e6, 1e7], 1e9)).toBe(2)
  expect(nearestIndex([5], 7)).toBe(0)
})

test('logScale maps the range ends to the pixel ends and back', () => {
  const s = logScale(1e5, 1e9, 64, 784)
  expect(s.toPx(1e5)).toBeCloseTo(64)
  expect(s.toPx(1e9)).toBeCloseTo(784)
  expect(s.toPx(1e6)).toBeCloseTo(244)
  expect(s.fromPx(244)).toBeCloseTo(1e6, 0)
})

test('yRange spans every curve the result can show: legacy, other load ports and extra (full-wave) values', () => {
  const r = { f: [1e5, 1e9], z: [0.01, 0.1], z_lo: [0.008, 0.09], z_hi: [0.012, 0.11], z_target: 0.02 } as unknown as PdnResult
  expect(yRange(r)).toEqual([0.004, 0.22])
  expect(yRange({ ...r, legacy_z: [0.002, 0.5], other_loads: { U5: [0.001, 0.2] } })).toEqual([0.0005, 1])
  expect(yRange({ ...r, legacy_z: null }, [3])).toEqual([0.004, 6])
  expect(yRange({ ...r, legacy_z: [1, 2, 3] })).toEqual([0.004, 0.22]) // not on the result's f: not drawn, not ranged
})
