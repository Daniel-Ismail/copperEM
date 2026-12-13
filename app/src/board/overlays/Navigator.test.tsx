import { render } from '@testing-library/react'
import type { Ring } from '../../engine/types'
import { largestRings, Navigator, NAV_RING_CAP } from './Navigator'

/** A 2-D context that records how often each method is called. */
function recorder() {
  const calls: Record<string, number> = {}
  const ctx = new Proxy({} as Record<string, unknown>, {
    get(t, k: string) {
      if (k in t) return t[k]
      return (..._a: unknown[]) => { calls[k] = (calls[k] ?? 0) + 1 }
    },
    set(t, k: string, v) { t[k] = v; return true },
  })
  return { ctx, calls }
}

const sq = (x: number, y: number, s: number): [number, number][] => [[x, y], [x + s, y], [x + s, y + s], [x, y + s]]
/** n rings on a grid over 0..100 x 0..40 mm; ring i has side 0.01 + (i % 97) * 0.002 mm. */
function rings(n: number): Ring[] {
  return Array.from({ length: n }, (_, i) => ({ outer: sq((i % 400) * 0.25, Math.floor(i / 400) * 0.3, 0.01 + (i % 97) * 0.002), holes: [] }))
}

const box = { x0: 0, y0: 0, x1: 100, y1: 40 }
const outline: [number, number][] = [[0, 0], [100, 0], [100, 40], [0, 40]]
const area = { x: 34, y: 18, w: 700, h: 400 }

let rec: ReturnType<typeof recorder>
const saved = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
beforeEach(() => {
  rec = recorder()
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => rec.ctx })
})
afterAll(() => { if (saved) Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', saved) })

test('largestRings keeps the cap largest rings by area', () => {
  const all = rings(5000)
  const top = largestRings(all, 100)
  expect(top).toHaveLength(100)
  const side = (r: Ring) => r.outer[1][0] - r.outer[0][0]
  const minKept = Math.min(...top.map(side))
  expect(all.filter((r) => side(r) > minKept + 1e-12).length).toBeLessThan(100)
  expect(largestRings(all.slice(0, 10), 100)).toHaveLength(10)
})

test('a 50,000-ring board draws at most the cap; a camera move does not redraw the rings', () => {
  const many = rings(50_000)
  const props = { box, outline, rings: many, colour: '#CE7D2C', heat: null, w: 800, h: 500, area, onCentre: () => {} }
  const { rerender } = render(<Navigator {...props} cam={{ cx: 50, cy: 20, zoom: 20 }} />)
  const moves = rec.calls.moveTo ?? 0
  expect(NAV_RING_CAP).toBeLessThanOrEqual(5000)
  expect(moves).toBeGreaterThan(NAV_RING_CAP / 2)
  expect(moves).toBeLessThanOrEqual(NAV_RING_CAP + 2) // + the outline, filled and then stroked
  rerender(<Navigator {...props} cam={{ cx: 60, cy: 25, zoom: 30 }} />)
  expect(rec.calls.moveTo ?? 0).toBe(moves)
  // new rings (another layer) do redraw
  rerender(<Navigator {...props} rings={many.slice(0, 10)} cam={{ cx: 60, cy: 25, zoom: 30 }} />)
  expect(rec.calls.moveTo).toBe(moves + 10 + 2)
})

test('a hidden active layer draws no rings', () => {
  render(<Navigator box={box} outline={outline} rings={rings(10)} colour="#CE7D2C" visible={false} heat={null}
    cam={{ cx: 50, cy: 20, zoom: 20 }} w={800} h={500} area={area} onCentre={() => {}} />)
  expect(rec.calls.moveTo).toBe(2)
})
