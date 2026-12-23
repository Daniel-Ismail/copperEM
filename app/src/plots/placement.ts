// Where the Z(f) plot's legend box goes: the plot corner with the fewest curve points and no marker or line label
// under it. Pure geometry in CSS px, mirroring drawZPlot's scales and label positions.
import type { PdnResult } from '../engine/types'
import { MARGIN, fmtEng, logScale, yRange } from './axes'

export type Rect = { x0: number; y0: number; x1: number; y1: number }
export type Frame = { l: number; r: number; t: number; b: number }
export type Corner = 'tr' | 'tl' | 'br' | 'bl'

/** Legend inset from the plot frame (px): 8 from the side, 6 from the top or bottom. */
const INSET_X = 8
const INSET_Y = 6
/** A label under the legend costs as much as this many curve points: a corner with any label loses. */
const LABEL_COST = 1e6
const CORNERS: Corner[] = ['tr', 'tl', 'br', 'bl']
/** Glyph advance of the plot's 11 px fonts (mono and Inter alike, rounded up). */
const CHAR_PX = 6.8

export const plotFrame = (w: number, h: number): Frame => ({ l: MARGIN.l, r: w - MARGIN.r, t: MARGIN.t, b: h - MARGIN.b })

function scales(r: PdnResult, w: number, h: number, yr: [number, number]) {
  const f = plotFrame(w, h)
  const sx = logScale(r.f[0], r.f[r.f.length - 1], f.l, f.r), sy = logScale(yr[0], yr[1], f.b, f.t)
  return { f, X: (v: number) => sx.toPx(v), Y: (v: number) => sy.toPx(v) }
}

/** The legend's rectangle (px) of `size` in `corner` of the plot frame. */
export function legendRect(f: Frame, size: { w: number; h: number }, corner: Corner): Rect {
  const x0 = corner[1] === 'r' ? f.r - INSET_X - size.w : f.l + INSET_X
  const y0 = corner[0] === 't' ? f.t + INSET_Y : f.b - INSET_Y - size.h
  return { x0, y0, x1: x0 + size.w, y1: y0 + size.h }
}

/**
 * The corner whose legend rectangle covers the fewest curve points, never a label if a corner without one exists.
 * Ties keep the first of top right, top left, bottom right, bottom left.
 */
export function legendCorner(f: Frame, size: { w: number; h: number }, points: [number, number][], labels: Rect[]): Corner {
  let best: Corner = 'tr', bestCost = Infinity
  for (const c of CORNERS) {
    const r = legendRect(f, size, c)
    let cost = 0
    for (const [x, y] of points) if (x >= r.x0 && x <= r.x1 && y >= r.y0 && y <= r.y1) cost++
    for (const l of labels) if (l.x0 < r.x1 && r.x0 < l.x1 && l.y0 < r.y1 && r.y0 < l.y1) cost += LABEL_COST
    if (cost < bestCost) { best = c; bestCost = cost }
  }
  return best
}

/** The box (px) of each marker drawn on the plot: its triangle above the curve and its id above that. */
export function markerLabelBoxes(r: PdnResult, w: number, h: number, yr: [number, number]): Rect[] {
  if (r.f.length < 2) return []
  const { f, X, Y } = scales(r, w, h, yr)
  const out: Rect[] = []
  for (const [id, m] of Object.entries(r.markers ?? {})) {
    if (!m || m[0] < r.f[0] || m[0] > r.f[r.f.length - 1]) continue
    const x = X(m[0]), y = Y(m[1])
    const half = Math.max(5, (CHAR_PX * id.length) / 2) + 2
    const base = Math.max(f.t + 11, y - 17)
    out.push({ x0: x - half, y0: Math.min(base - 10, y - 13), x1: x + half, y1: y - 2 })
  }
  return out
}

/** Boxes (px) of the Z target and f_max line labels. */
export function lineLabelBoxes(r: PdnResult, w: number, h: number, yr: [number, number]): Rect[] {
  if (r.f.length < 2) return []
  const { f, X, Y } = scales(r, w, h, yr)
  const yT = Y(r.z_target)
  const out: Rect[] = [{ x0: f.l + 6, y0: yT - 15, x1: f.l + 6 + CHAR_PX * `Z target ${fmtEng(r.z_target, 'Ω')}`.length, y1: yT - 2 }]
  const xm = Math.min(Math.max(X(r.f_max), f.l), f.r)
  if (xm < f.r) out.push({ x0: xm - 5 - CHAR_PX * `f_max ${fmtEng(r.f_max, 'Hz')}`.length, y0: f.t + 2, x1: xm - 5, y1: f.t + 15 })
  return out
}

/**
 * The samples (px) of |Z| (`main`: the curve drawn for the port shown, the result's own by default), of the per-bank
 * curves when shown, and of `extra` curves on their own frequencies (the legacy and full-wave curves).
 */
export function curvePoints(r: PdnResult, w: number, h: number, yr: [number, number], banks: boolean,
  extra: { f: number[]; z: number[] }[] = [], main: number[] = r.z): [number, number][] {
  if (r.f.length < 2) return []
  const { X, Y } = scales(r, w, h, yr)
  const out: [number, number][] = []
  const add = (f: number[], z: number[]) => { if (z.length === f.length) z.forEach((v, i) => { if (v > 0) out.push([X(f[i]), Y(v)]) }) }
  add(r.f, main)
  if (banks) for (const z of Object.values(r.z_elem ?? {})) add(r.f, z)
  for (const c of extra) add(c.f, c.z)
  return out
}
