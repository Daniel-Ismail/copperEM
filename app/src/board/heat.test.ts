import { bilinearValid, heatCodes, heatTexels, NAN_CODE, T_MAX, downsampleGrid, heatFactor } from './heat'

// The heat fragment shader's maths, mirrored in TypeScript (renderer.ts HEAT_FS): u, v are 0..1 across the grid,
// texel (i, j) covers [i, i + 1) x [j, j + 1) in texel space; the result is the code (0..T_MAX) or NaN.
const centre = (i: number, n: number) => (i + 0.5) / n

test('heatCodes quantises t to 0..T_MAX (16 bit) and NaN to the NaN code', () => {
  expect(Array.from(heatCodes(Float32Array.from([0, 0.5, 1, NaN, 2, -1])))).toEqual([0, 32767, 65534, NAN_CODE, 65534, 0])
  expect([NAN_CODE, T_MAX]).toEqual([65535, 65534])
  expect(Array.from(heatCodes(Float32Array.from([0.25]), 2))).toEqual([16384, NAN_CODE]) // a short array pads with NaN
})

test('the value at a texel centre equals that texel', () => {
  const codes = Uint16Array.from([10, 200, 30, 90, 120, T_MAX])
  for (let j = 0; j < 2; j++) {
    for (let i = 0; i < 3; i++) expect(bilinearValid(codes, 3, 2, centre(i, 3), centre(j, 2))).toBe(codes[j * 3 + i])
  }
})

test('between two valid texels the value interpolates linearly', () => {
  const codes = Uint16Array.from([0, 200])
  expect(bilinearValid(codes, 2, 1, 0.5, 0.5)).toBeCloseTo(100, 9) // the shared edge, halfway between the centres
  expect(bilinearValid(codes, 2, 1, 0.375, 0.5)).toBeCloseTo(50, 9)
})

test('a fragment between a valid and a NaN texel takes the valid value (no bleed toward 0)', () => {
  const codes = Uint16Array.from([100, NAN_CODE])
  expect(bilinearValid(codes, 2, 1, 0.45, 0.5)).toBe(100)
  expect(bilinearValid(codes, 2, 1, 0.4999, 0.5)).toBe(100)
  // 2 x 2 with one NaN corner: the three valid ones renormalise
  const quad = Uint16Array.from([60, 120, 180, NAN_CODE])
  const v = bilinearValid(quad, 2, 2, 0.45, 0.45)
  expect(v).toBeGreaterThan(60)
  expect(v).toBeLessThan(180)
  expect(Number.isNaN(v)).toBe(false)
})

test('a fragment inside a NaN texel returns NaN, even next to valid ones', () => {
  const codes = Uint16Array.from([100, NAN_CODE])
  expect(bilinearValid(codes, 2, 1, 0.51, 0.5)).toBeNaN()
  expect(bilinearValid(codes, 2, 1, centre(1, 2), 0.5)).toBeNaN()
})

test('grid edges: neighbours outside the grid do not count', () => {
  const codes = Uint16Array.from([40, 80])
  expect(bilinearValid(codes, 2, 1, 0, 0.5)).toBe(40)
  expect(bilinearValid(codes, 2, 1, 1, 0.5)).toBe(80)
  expect(bilinearValid(codes, 2, 1, 0.1, 0)).toBe(40)
})

test('heatTexels: r is the colour code, g the contour values mapped linearly over their finite range', () => {
  const { texels, lo, hi } = heatTexels(Float32Array.from([0, 0.9, NaN]), 3, { values: Float32Array.from([20, 30, NaN]), level: 25.5 })
  expect([lo, hi]).toEqual([20, 30])
  expect(Array.from(texels)).toEqual([0, 0, Math.round(0.9 * T_MAX), T_MAX, NAN_CODE, NAN_CODE])
  // no contour: g carries no data
  expect(Array.from(heatTexels(Float32Array.from([1]), 1, null).texels)).toEqual([T_MAX, NAN_CODE])
})

// ---- Final review fix wave, I13: a map larger than the GPU's texture limit ---------------------------------------------

test('heatFactor: the smallest whole factor that fits the longer side into the texture limit', () => {
  expect(heatFactor(100, 50, 4096)).toBe(1)
  expect(heatFactor(4096, 10, 4096)).toBe(1)
  expect(heatFactor(4097, 10, 4096)).toBe(2)
  expect(heatFactor(10, 20000, 4096)).toBe(5)
})

test('downsampleGrid averages the cells with data in each k x k block; a block without any stays without data', () => {
  // 5 x 2, row-major; k = 2 gives 3 x 1 blocks, the last one 1 cell wide
  const v = [1, 3, NaN, NaN, 10, 5, 7, NaN, NaN, 20]
  const d = Array.from(downsampleGrid(v, 5, 2, 2))
  expect(d).toHaveLength(3)
  expect(d[0]).toBe(4) // (1 + 3 + 5 + 7) / 4
  expect(Number.isNaN(d[1])).toBe(true)
  expect(d[2]).toBe(15)
  expect(Array.from(downsampleGrid([1, 2, 3, 4], 2, 2, 1))).toEqual([1, 2, 3, 4])
})
