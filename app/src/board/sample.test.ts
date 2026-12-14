import { budgetToT, scaleValues } from './colormaps'
import { bilinearValid, heatCodes, T_MAX } from './heat'
import { sampleGrid } from './sample'

const g = { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2 }
const data = new Float32Array([1, NaN, 3, 4])
test('cell centres give the cell value; null inside an off-copper (NaN) cell and outside the grid', () => {
  expect(sampleGrid(g, data, 0.4, 0.4)).toBe(1)
  expect(sampleGrid(g, data, 1.2, 0.2)).toBeNull()
  expect(sampleGrid(g, data, 5, 5)).toBeNull()
  expect(sampleGrid(g, data, -0.1, 0.5)).toBeNull()
  expect(sampleGrid(g, data, 1.6, 1.6)).toBe(4)
  expect(sampleGrid(g, data, 0.5, 1.5)).toBe(3)
})

// R39: the value under the cursor is weighted like the heat colour (heat.ts bilinearValid), so it reads the side of the
// budget that the colour and the contour show.
test('between two cells on either side of the budget the value reads the same side as its colour', () => {
  const grid = { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 1 }
  const drop = new Float32Array([20, 30]) // budget 25.5 mV: crossed 55 % of the way from the first centre to the second
  const sc = scaleValues(drop, 'linear')
  const codes = heatCodes(sc.t)
  const contourT = budgetToT(25.5, sc)!
  for (const x of [0.9, 1.02, 1.04, 1.06, 1.1]) {
    const v = sampleGrid(grid, drop, x, 0.5)!
    const t = bilinearValid(codes, 2, 1, x / 2, 0.5) / T_MAX
    expect(v > 25.5, `x ${x}: ${v} mV, colour t ${t} vs ${contourT}`).toBe(t > contourT)
  }
  expect(sampleGrid(grid, drop, 1.02, 0.5)).toBeCloseTo(25.2, 5) // in the second cell, yet under the budget
})

test('next to an off-copper cell the value is its valid neighbour (no bleed toward 0)', () => {
  const grid = { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 1 }
  expect(sampleGrid(grid, new Float32Array([10, NaN]), 0.9, 0.5)).toBe(10)
  expect(sampleGrid(grid, new Float32Array([10, NaN]), 1.1, 0.5)).toBeNull()
  expect(sampleGrid(grid, new Float32Array([10, Infinity]), 1.1, 0.5)).toBeNull() // not finite is no data, as in the map
})

test('it is the colour filter itself: on a linear scale value and colour agree everywhere, NaN cells included', () => {
  let s = 7
  const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32)
  const grid = { x0_mm: -3, y0_mm: 2, h_mm: 0.5, nx: 7, ny: 5 }
  const v = Float32Array.from({ length: 35 }, () => (rnd() < 0.2 ? NaN : 10 + 20 * rnd()))
  const sc = scaleValues(v, 'linear')
  const codes = heatCodes(sc.t)
  for (let k = 0; k < 500; k++) {
    const u = rnd(), w = rnd()
    const got = sampleGrid(grid, v, grid.x0_mm + u * 3.5, grid.y0_mm + w * 2.5)
    const c = bilinearValid(codes, 7, 5, u, w)
    if (Number.isNaN(c)) expect(got).toBeNull()
    else expect(got!).toBeCloseTo(sc.lo + ((sc.hi - sc.lo) * c) / T_MAX, 3)
  }
})
