import { withoutSlits } from './decor'

test('a fractured zone outline loses its zero-width slits: the outer edge and the hole stay, as separate paths', () => {
  // 0..10 square with a 2..3 hole fractured by a 0.1 um slit from the top edge (y = 0) down to the hole
  const ring: [number, number][] = [
    [0, 0], [1.99995, 0], [1.99995, 2], [2, 2], [2, 3], [3, 3], [3, 2], [2.00005, 2], [2.00005, 0], [10, 0], [10, 10], [0, 10],
  ]
  const paths = withoutSlits(ring)
  const segs = paths.flatMap((p) => p.slice(1).map((q, i) => [p[i], q] as const))
  const vertical = (x: number) => segs.some(([a, b]) => Math.abs(a[0] - x) < 1e-3 && Math.abs(b[0] - x) < 1e-3 && Math.abs(a[1] - b[1]) > 1)
  expect(vertical(2)).toBe(false) // the slit (x = 2, y 0..2) is gone
  expect(vertical(10)).toBe(true) // the outer edge stays
  expect(segs.some(([a, b]) => a[1] === 3 && b[1] === 3)).toBe(true) // the hole's bottom edge stays
  const total = segs.reduce((s, [a, b]) => s + Math.hypot(b[0] - a[0], b[1] - a[1]), 0)
  expect(total).toBeCloseTo(40 + 4, 2) // perimeter of the square and of the hole, nothing else
})

test('a ring without slits is one closed path', () => {
  const sq: [number, number][] = [[0, 0], [1, 0], [1, 1], [0, 1]]
  expect(withoutSlits(sq)).toEqual([[...sq, [0, 0]]])
})
