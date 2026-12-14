import type { PdnResult } from '../engine/types'
import { legendCorner, legendRect, markerLabelBoxes, type Rect } from './placement'

const frame = { l: 64, r: 784, t: 16, b: 366 } // plot frame in CSS px (800 x 400 canvas)
const size = { w: 200, h: 70 }

test('the legend goes to the corner with nothing under it', () => {
  // a curve along the bottom edge: the top-right corner is free
  const pts: [number, number][] = Array.from({ length: 100 }, (_, i) => [64 + i * 7.2, 350])
  expect(legendCorner(frame, size, pts, [])).toBe('tr')
})

test('a marker label in the top-right corner moves the legend elsewhere', () => {
  const pts: [number, number][] = Array.from({ length: 100 }, (_, i) => [64 + i * 7.2, 350])
  const m3: Rect = { x0: 740, y0: 20, x1: 760, y1: 40 } // the M3 label under the default (top-right) legend
  const c = legendCorner(frame, size, pts, [m3])
  expect(c).not.toBe('tr')
  const r = legendRect(frame, size, c)
  expect(r.x1 <= m3.x0 || r.x0 >= m3.x1 || r.y1 <= m3.y0 || r.y0 >= m3.y1).toBe(true)
  expect(c).toBe('tl') // the curve runs along the bottom, so the top left is next best
})

test('a marker label outweighs any number of curve points', () => {
  const dense: [number, number][] = Array.from({ length: 400 }, (_, i) => [70 + (i % 20) * 9, 20 + Math.floor(i / 20) * 3]) // top left
  const marks: Rect[] = [{ x0: 740, y0: 20, x1: 760, y1: 40 }, { x0: 740, y0: 340, x1: 760, y1: 360 }, { x0: 70, y0: 340, x1: 90, y1: 360 }]
  expect(legendCorner(frame, size, dense, marks)).toBe('tl')
})

test('legendRect keeps an 8 px inset from the frame', () => {
  expect(legendRect(frame, size, 'tr')).toEqual({ x0: 784 - 8 - 200, y0: 16 + 6, x1: 784 - 8, y1: 16 + 6 + 70 })
  expect(legendRect(frame, size, 'bl')).toEqual({ x0: 64 + 8, y0: 366 - 6 - 70, x1: 64 + 8 + 200, y1: 366 - 6 })
})

test('markerLabelBoxes: one box per marker in range, around its triangle and id', () => {
  const r = { f: [1e5, 1e9], z: [1e-3, 1], markers: { M1: [1e6, 0.01], M2: null, M3: [1e10, 1] } } as unknown as PdnResult
  const boxes = markerLabelBoxes(r, 800, 400, [1e-3, 10])
  expect(boxes).toHaveLength(1)
  const b = boxes[0]
  expect(b.x1 - b.x0).toBeGreaterThan(10)
  expect(b.y1 - b.y0).toBeGreaterThan(15)
})
