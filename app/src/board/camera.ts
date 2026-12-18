export type Box = { x0: number; y0: number; x1: number; y1: number }
export type Camera = { cx: number; cy: number; zoom: number }

const MIN_REL = 0.5
const MAX_REL = 120
/** Wheel zoom: this factor per pixel of wheel delta (lines count 16 px, pages a view height). */
export const WHEEL_BASE = 1.0015
/** Zoom in / out buttons and keys: one step. */
export const STEP_ZOOM = 1.5

/** Camera showing box `b` centred in a vw x vh viewport; `margin` is the fraction left free on each side. */
export function fit(b: Box, vw: number, vh: number, margin = 0.04): Camera {
  const w = Math.max(b.x1 - b.x0, 1e-6)
  const h = Math.max(b.y1 - b.y0, 1e-6)
  const k = 1 - 2 * margin
  const zoom = Math.min((vw * k) / w, (vh * k) / h)
  return { cx: (b.x0 + b.x1) / 2, cy: (b.y0 + b.y1) / 2, zoom }
}

export function fitZoom(b: Box, vw: number, vh: number): number {
  return fit(b, vw, vh).zoom
}

/** Absolute zoom limits: 0.5x to 120x of the fit zoom. */
export function zoomLimits(b: Box, vw: number, vh: number): { min: number; max: number } {
  const z = fitZoom(b, vw, vh)
  return { min: z * MIN_REL, max: z * MAX_REL }
}

export function worldToScreen(c: Camera, vw: number, vh: number, x: number, y: number): [number, number] {
  return [(x - c.cx) * c.zoom + vw / 2, (y - c.cy) * c.zoom + vh / 2]
}

export function screenToWorld(c: Camera, vw: number, vh: number, sx: number, sy: number): [number, number] {
  return [(sx - vw / 2) / c.zoom + c.cx, (sy - vh / 2) / c.zoom + c.cy]
}

/** Scale the zoom by `factor` (clamped to lim) keeping the world point under (sx, sy) fixed. */
export function zoomAt(
  c: Camera, sx: number, sy: number, factor: number, vw: number, vh: number, lim: { min: number; max: number },
): Camera {
  const zoom = Math.min(lim.max, Math.max(lim.min, c.zoom * factor))
  const [wx, wy] = screenToWorld(c, vw, vh, sx, sy)
  return { cx: wx - (sx - vw / 2) / zoom, cy: wy - (sy - vh / 2) / zoom, zoom }
}

/** Ruler ticks over [lo, hi] mm: 1-2-5 major step at least minPx apart, minors between (never on a major). */
export function rulerTicks(lo: number, hi: number, pxPerMm: number, minPx = 60): { step: number; major: number[]; minor: number[] } {
  const want = minPx / pxPerMm
  const pow = Math.pow(10, Math.floor(Math.log10(want)))
  const mant = [1, 2, 5, 10].find((m) => m * pow * (1 + 1e-9) >= want) as number
  const step = mant * pow
  const sub = mant === 2 ? 4 : 5
  const digits = Math.max(0, 12 - Math.floor(Math.log10(step)))
  const round = (v: number) => Number(v.toFixed(digits))
  const major: number[] = []
  const minor: number[] = []
  const subStep = step / sub
  const first = Math.ceil(lo / subStep - 1e-9)
  const last = Math.floor(hi / subStep + 1e-9)
  for (let i = first; i <= last; i++) (i % sub === 0 ? major : minor).push(round(i * subStep))
  return { step: round(step), major, minor }
}
