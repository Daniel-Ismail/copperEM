import { declutterLabels, layoutRefdes, MIN_LABEL_PX, type LabelBox } from './labels'

const box = (id: string, x: number, y: number, w: number, h: number, area: number, priority = false): LabelBox =>
  ({ id, x, y, w, h, area, priority })
const ids = (b: LabelBox[]) => b.map((x) => x.id).sort()
const overlap = (a: LabelBox, b: LabelBox) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

describe('declutterLabels', () => {
  test('C30–C33 style: two overlap groups keep one label each', () => {
    // a column of 0201 refdes labels 8 px apart, each 10 px high: C30/C31 overlap, C32/C33 overlap, the groups do not
    const out = declutterLabels([
      box('C30', 100, 100, 22, 10, 4), box('C31', 100, 108, 22, 10, 4),
      box('C32', 100, 140, 22, 10, 4), box('C33', 100, 148, 22, 10, 4),
    ])
    expect(out).toHaveLength(2)
    expect(out.some((b) => b.id === 'C30' || b.id === 'C31')).toBe(true)
    expect(out.some((b) => b.id === 'C32' || b.id === 'C33')).toBe(true)
    for (const a of out) for (const b of out) if (a !== b) expect(overlap(a, b)).toBe(false)
  })

  test('the larger footprint wins an overlap', () => {
    expect(ids(declutterLabels([box('C31', 100, 108, 22, 10, 4), box('U1', 95, 104, 14, 10, 400)]))).toEqual(['U1'])
  })

  test('a selected or hovered part wins over a larger one', () => {
    expect(ids(declutterLabels([box('U1', 95, 104, 14, 10, 400), box('C31', 100, 108, 22, 10, 4, true)]))).toEqual(['C31'])
  })

  test('labels that do not overlap are all kept; touching edges do not count as overlap', () => {
    expect(ids(declutterLabels([box('A', 0, 0, 10, 10, 1), box('B', 10, 0, 10, 10, 1), box('C', 0, 10, 10, 10, 1)]))).toEqual(['A', 'B', 'C'])
  })

  test('a dense board keeps the result overlap-free', () => {
    const many = Array.from({ length: 3000 }, (_, i) => box(`R${i}`, (i * 37) % 900, ((i * 53) % 600), 18, 9, (i * 7919) % 97))
    const out = declutterLabels(many)
    expect(out.length).toBeGreaterThan(100)
    let clashes = 0
    for (let i = 0; i < out.length; i++) for (let j = i + 1; j < out.length; j++) if (overlap(out[i], out[j])) clashes++
    expect(clashes).toBe(0)
    // and nothing was dropped that would have fitted: every dropped label overlaps a kept one
    const kept = new Set(out)
    expect(many.filter((b) => !kept.has(b) && !out.some((k) => overlap(k, b)))).toEqual([])
  })
})

describe('layoutRefdes', () => {
  const measure = (text: string, px: number) => text.length * 0.6 * px // 0.6 em per character
  const part = (ref: string, x: number, y: number, w: number, h: number, priority = false) => ({ ref, x, y, w, h, priority })

  test('no labels at all when the font would be under 7 CSS px', () => {
    expect(MIN_LABEL_PX).toBe(7)
    expect(layoutRefdes([part('U1', 0, 50, 200, 100)], 6.9, measure)).toEqual([])
    expect(layoutRefdes([part('U1', 0, 50, 200, 100)], 7, measure)).toHaveLength(1)
  })

  test('a label never runs past its part: it shrinks to the part width, or goes when that is under 7 px', () => {
    const [big] = layoutRefdes([part('U1', 0, 50, 200, 100)], 12, measure)
    expect(big.font).toBe(12)
    const [small] = layoutRefdes([part('C30', 0, 50, 18, 10)], 12, measure) // 'C30' at 12 px is 21.6 px wide
    expect(small.font).toBeCloseTo(10, 6)
    expect(small.w).toBeLessThanOrEqual(18 + 1e-9)
    expect(small.x).toBeGreaterThanOrEqual(0)
    expect(layoutRefdes([part('C30', 0, 50, 12, 10)], 12, measure)).toEqual([]) // fits only at 6.7 px
  })

  test('labels sit above their part and never overlap each other', () => {
    const out = layoutRefdes([
      part('C30', 100, 100, 40, 10), part('C31', 100, 110, 40, 10), part('C32', 100, 120, 40, 10), part('U1', 100, 200, 80, 80),
    ], 12, measure)
    for (const l of out) expect(l.y + l.h).toBeLessThanOrEqual(l.baseline + 0.25 * l.font + 1e-9)
    for (const a of out) for (const b of out) if (a !== b) expect(overlap(a, b)).toBe(false)
    expect(out.map((l) => l.text)).toContain('U1')
    expect(out.length).toBeLessThan(4)
  })
})
