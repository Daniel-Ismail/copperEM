import { describe, expect, test } from 'vitest'
import { fit, fitZoom, rulerTicks, screenToWorld, worldToScreen, zoomAt, zoomLimits } from './camera'

const B = { x0: 0, y0: 0, x1: 100, y1: 40 }

describe('camera', () => {
  test('fit centres the board', () => {
    const c = fit(B, 1000, 500)
    expect(c.cx).toBe(50)
    expect(c.cy).toBe(20)
  })
  test('fit leaves the margin on the limiting axis', () => {
    const c = fit(B, 1000, 500)
    expect(c.zoom).toBeCloseTo((1000 * 0.92) / 100, 9)
    expect(fitZoom(B, 1000, 500)).toBe(c.zoom)
  })
  test('fit survives a degenerate box', () => {
    const c = fit({ x0: 5, y0: 5, x1: 5, y1: 5 }, 1000, 500)
    expect(Number.isFinite(c.zoom) && c.zoom > 0).toBe(true)
  })
  test('world and screen round trip, y is not flipped', () => {
    const c = fit(B, 1000, 500)
    const [sx, sy] = worldToScreen(c, 1000, 500, 10, 30)
    expect(sy).toBeGreaterThan(250)
    const [x, y] = screenToWorld(c, 1000, 500, sx, sy)
    expect(x).toBeCloseTo(10, 9)
    expect(y).toBeCloseTo(30, 9)
    expect(worldToScreen(c, 1000, 500, 50, 20)).toEqual([500, 250])
  })
  test('zoomAt keeps the cursor point', () => {
    const c = fit(B, 1000, 500)
    const before = screenToWorld(c, 1000, 500, 310, 120)
    const z = zoomAt(c, 310, 120, 3.7, 1000, 500, { min: 0, max: 1e9 })
    const after = screenToWorld(z, 1000, 500, 310, 120)
    expect(after[0]).toBeCloseTo(before[0], 9)
    expect(after[1]).toBeCloseTo(before[1], 9)
    expect(z.zoom).toBeCloseTo(c.zoom * 3.7, 9)
  })
  test('zoom is clamped to 0.5x..120x of fit', () => {
    const c = fit(B, 1000, 500)
    const lim = zoomLimits(B, 1000, 500)
    expect(zoomAt(c, 10, 10, 1e6, 1000, 500, lim).zoom).toBeCloseTo(120 * fitZoom(B, 1000, 500), 9)
    expect(zoomAt(c, 10, 10, 1e-6, 1000, 500, lim).zoom).toBeCloseTo(0.5 * fitZoom(B, 1000, 500), 9)
  })
  test('clamped zoom still keeps the cursor point', () => {
    const c = fit(B, 1000, 500)
    const z = zoomAt(c, 700, 90, 1e6, 1000, 500, zoomLimits(B, 1000, 500))
    const a = screenToWorld(c, 1000, 500, 700, 90)
    const b = screenToWorld(z, 1000, 500, 700, 90)
    expect(b[0]).toBeCloseTo(a[0], 9)
    expect(b[1]).toBeCloseTo(a[1], 9)
  })
  test('ruler ticks use 1-2-5 steps', () => {
    expect(rulerTicks(0, 100, 10).step).toBe(10)
    expect(rulerTicks(0, 100, 3).step).toBe(20)
    expect(rulerTicks(0, 100, 1.5).step).toBe(50)
  })
  test('ruler majors cover the range, minors fill between without repeating majors', () => {
    const t = rulerTicks(3, 47, 10)
    expect(t.major).toEqual([10, 20, 30, 40])
    expect(t.minor).toContain(12)
    expect(t.minor.some((m) => t.major.includes(m))).toBe(false)
    expect(rulerTicks(0, 1, 1000).step).toBeCloseTo(0.1, 12)
  })
})
