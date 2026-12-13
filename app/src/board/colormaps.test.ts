import { budgetToT, COLORMAPS, scaleValues } from './colormaps'

const px = (m: Uint8Array, i: number) => [...m.slice(i * 4, i * 4 + 4)]

describe('COLORMAPS', () => {
  test('every table is 256 x RGBA, opaque', () => {
    for (const k of ['turbo', 'jet', 'viridis', 'cividis'] as const) {
      const m = COLORMAPS[k]
      expect(m.length).toBe(1024)
      for (let i = 0; i < 256; i++) expect(m[i * 4 + 3]).toBe(255)
    }
  })
  test('LUT endpoints', () => {
    const v = COLORMAPS.viridis
    expect([...v.slice(0, 3)]).toEqual([68, 1, 84])
    expect([...v.slice(1020, 1023)]).toEqual([253, 231, 37])
    const c = COLORMAPS.cividis
    expect([...c.slice(0, 3)]).toEqual([0, 34, 78])
    const e = [...c.slice(1020, 1023)]
    expect(Math.abs(e[0] - 254)).toBeLessThanOrEqual(1)
    expect(Math.abs(e[1] - 232)).toBeLessThanOrEqual(1)
    expect(Math.abs(e[2] - 56)).toBeLessThanOrEqual(1)
  })
  test('turbo runs dark to red via blue and green; jet runs dark blue to dark red', () => {
    const t = COLORMAPS.turbo
    expect(px(t, 64)[2]).toBeGreaterThan(px(t, 64)[0])
    expect(px(t, 255)[0]).toBeGreaterThan(px(t, 255)[2])
    expect(px(t, 0).slice(0, 3).every((c) => c < 80)).toBe(true)
    const j = COLORMAPS.jet
    expect(px(j, 0)).toEqual([0, 0, 128, 255])
    expect(px(j, 255)).toEqual([128, 0, 0, 255])
    expect(px(j, 128)[1]).toBeGreaterThan(200)
  })
})

describe('scaleValues', () => {
  test('percentile is monotonic and keeps NaN; ties share the first occurrence rank', () => {
    const r = scaleValues(new Float32Array([5, NaN, 1, 3, 3]), 'percentile')
    expect(Number.isNaN(r.t[1])).toBe(true)
    expect(r.t[2]).toBe(0)
    expect(r.t[0]).toBe(1)
    expect(r.t[3]).toBe(r.t[4])
    expect(r.t[3]).toBeCloseTo(1 / 3, 6)
    expect([r.lo, r.hi]).toEqual([1, 5])
  })
  test('percentile ticks are the values at 0/25/50/75/100 % rank', () => {
    const v = Float32Array.from({ length: 101 }, (_, i) => i)
    const r = scaleValues(v, 'percentile')
    expect(r.ticks.map((t) => t.t)).toEqual([0, 0.25, 0.5, 0.75, 1])
    expect(r.ticks.map((t) => t.label)).toEqual(['0', '25', '50', '75', '100'])
  })
  test('log ticks are decades', () => {
    const r = scaleValues(new Float32Array([0.1, 10, 100]), 'log')
    expect(r.ticks.map((t) => t.label)).toEqual(['0.1', '1', '10', '100'])
    expect(r.ticks[0].t).toBeCloseTo(0, 6)
    expect(r.ticks[3].t).toBeCloseTo(1, 6)
  })
  test('log floors at hi/1000 and clamps non-positive values to t = 0', () => {
    const r = scaleValues(new Float32Array([0, 1e-9, 1, 1000]), 'log')
    expect(r.lo).toBeCloseTo(1, 9)
    expect(r.hi).toBe(1000)
    expect(r.t[0]).toBe(0)
    expect(r.t[1]).toBe(0)
    expect(r.t[2]).toBeCloseTo(0, 6)
    expect(r.t[3]).toBe(1)
  })
  test('linear maps lo..hi to 0..1, clamps to an explicit range, ticks on 1-2-5', () => {
    const r = scaleValues(new Float32Array([0, 5, 10, NaN, 20]), 'linear', [0, 10])
    expect([r.t[0], r.t[1], r.t[2], r.t[4]]).toEqual([0, 0.5, 1, 1])
    expect(Number.isNaN(r.t[3])).toBe(true)
    expect(r.ticks.map((t) => t.label)).toEqual(['0', '2', '4', '6', '8', '10'])
    const s = scaleValues(new Float32Array([0, 35.5]), 'linear')
    expect(s.ticks.length).toBeGreaterThanOrEqual(3)
    expect(s.ticks.every((t) => t.t >= 0 && t.t <= 1)).toBe(true)
  })
  test('all-NaN and constant inputs do not throw', () => {
    expect(() => scaleValues(new Float32Array([NaN, NaN]), 'percentile')).not.toThrow()
    expect(() => scaleValues(new Float32Array([2, 2]), 'log')).not.toThrow()
    expect(() => scaleValues(new Float32Array([2, 2]), 'linear')).not.toThrow()
  })
  test('compact labels carry no units', () => {
    const r = scaleValues(new Float32Array([0, 0.00005, 1.5e7]), 'linear', [0, 2e7])
    for (const t of r.ticks) expect(t.label).toMatch(/^-?[0-9.]+(e-?[0-9]+)?$/)
  })
})

describe('budgetToT', () => {
  const v = Float32Array.from([10, 20, 30, 40, 50, NaN])
  test('linear: the budget maps through the same scale as the map and the legend', () => {
    const sc = scaleValues(v, 'linear')
    expect(budgetToT(25, sc)).toBeCloseTo(0.375, 9) // (25 - 10) / (50 - 10)
    expect(budgetToT(10, sc)).toBe(0)
    expect(budgetToT(50, sc)).toBe(1)
  })
  test('percentile: the budget takes the rank fraction a map value of that size would get', () => {
    const sc = scaleValues(v, 'percentile')
    expect(budgetToT(30, sc)).toBeCloseTo(sc.t[2], 9) // exactly a map value: the same t
    expect(budgetToT(25, sc)).toBeCloseTo(0.5, 9) // 2 of the 4 gaps lie below it
    expect(budgetToT(25, sc)).not.toBeCloseTo(budgetToT(25, scaleValues(v, 'linear'))!, 3)
  })
  test('log: decades', () => {
    const sc = scaleValues(Float32Array.from([1, 10, 100]), 'log')
    expect(budgetToT(10, sc)).toBeCloseTo(0.5, 9)
  })
  test('null without a budget, or when the budget lies outside the map (no crossing to draw)', () => {
    const sc = scaleValues(v, 'linear')
    expect(budgetToT(undefined, sc)).toBeNull()
    expect(budgetToT(null, sc)).toBeNull()
    expect(budgetToT(NaN, sc)).toBeNull()
    expect(budgetToT(0, sc)).toBeNull()
    expect(budgetToT(5, sc)).toBeNull()
    expect(budgetToT(60, sc)).toBeNull()
    expect(budgetToT(25, scaleValues(Float32Array.from([NaN]), 'linear'))).toBeNull()
  })
})
