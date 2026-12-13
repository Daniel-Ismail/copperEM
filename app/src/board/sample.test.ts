import { sampleGrid } from './sample'

const g = { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2 }
const data = new Float32Array([1, NaN, 3, 4])
test('nearest cell, null on NaN and outside', () => {
  expect(sampleGrid(g, data, 0.4, 0.4)).toBe(1)
  expect(sampleGrid(g, data, 1.2, 0.2)).toBeNull()
  expect(sampleGrid(g, data, 5, 5)).toBeNull()
  expect(sampleGrid(g, data, -0.1, 0.5)).toBeNull()
  expect(sampleGrid(g, data, 1.6, 1.6)).toBe(4)
  expect(sampleGrid(g, data, 0.5, 1.5)).toBe(3)
})
