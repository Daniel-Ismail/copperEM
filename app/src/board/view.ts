// Pure helpers of the board view: viewport insets, fitting, renderer net state and colours, selection bounds.
import type { BoardInfo, ClassifiedNet, Footprint, LayerGeometry } from '../engine/types'
import type { Selection } from '../store/store'
import { CLASS_COLOURS } from '../theme/classes'
import { fit, worldToScreen, type Box, type Camera } from './camera'
import type { HitIndex } from './hit'
import { NET_DIM, NET_HIDDEN, NET_HIGHLIGHT, NET_NORMAL } from './renderer'

/** Ruler sizes (mockup): the top ruler is 18 px high, the left one 34 px wide. */
export const RULER_T = 18
export const RULER_L = 34
/** Width the legend takes from the right edge (mockup `legW`), so a fit keeps the board clear of it. */
export const LEGEND_W = 92
/** The navigator's width (px) and the board margin in it (mm). */
export const NAV_W = 156
export const NAV_MARGIN_MM = 2

export type Area = { x: number; y: number; w: number; h: number }

/** The part of a w x h view not covered by the rulers (and the legend when shown), in CSS px. */
export function viewArea(w: number, h: number, legend: boolean): Area {
  return { x: RULER_L, y: RULER_T, w: Math.max(1, w - RULER_L - (legend ? LEGEND_W : 0)), h: Math.max(1, h - RULER_T) }
}

/**
 * Camera that fits box `b` into `area` of a w x h view: camera.fit's zoom (clamped to `lim` when given), shifted so
 * the box centre sits in the middle of the area.
 */
export function fitInArea(b: Box, w: number, h: number, a: Area, lim?: { min: number; max: number }): Camera {
  let zoom = fit(b, a.w, a.h).zoom
  if (lim) zoom = Math.min(lim.max, Math.max(lim.min, zoom))
  return {
    zoom,
    cx: (b.x0 + b.x1) / 2 - (a.x + a.w / 2 - w / 2) / zoom,
    cy: (b.y0 + b.y1) / 2 - (a.y + a.h / 2 - h / 2) / zoom,
  }
}

/** The navigator's height (px) for a board. */
export const navHeight = (b: Box): number =>
  Math.round(Math.min(110, Math.max(30, (NAV_W * (b.y1 - b.y0 + 2 * NAV_MARGIN_MM)) / (b.x1 - b.x0 + 2 * NAV_MARGIN_MM))))

/** Space the navigator takes in the bottom left corner of the view area (CSS px), its gap to the edges included. */
export const navSpace = (board: Box): { w: number; h: number } => ({ w: NAV_W + 20, h: navHeight(board) + 20 })

/**
 * `fitInArea`, moved clear of the navigator (`nav`, its space) when it would cover one of `keep`: the box then fits the
 * part of the area above it or right of it, whichever shows it larger.
 */
export function fitClear(b: Box, keep: Box[], w: number, h: number, a: Area, lim: { min: number; max: number }, nav: { w: number; h: number }): Camera {
  const cam = fitInArea(b, w, h, a, lim)
  const covered = keep.some((k) => {
    const [x0] = worldToScreen(cam, w, h, k.x0, k.y0), [, y1] = worldToScreen(cam, w, h, k.x1, k.y1)
    return x0 < a.x + nav.w && y1 > a.y + a.h - nav.h
  })
  if (!covered || a.w <= 2 * nav.w || a.h <= 2 * nav.h) return cam
  const above = fitInArea(b, w, h, { ...a, h: a.h - nav.h }, lim), right = fitInArea(b, w, h, { ...a, x: a.x + nav.w, w: a.w - nav.w }, lim)
  return above.zoom >= right.zoom ? above : right
}

export function fitInView(b: Box, w: number, h: number, legend: boolean): Camera {
  return fitInArea(b, w, h, viewArea(w, h, legend))
}

export const fpBox = (f: Footprint): Box => ({ x0: f.bbox_mm[0], y0: f.bbox_mm[1], x1: f.bbox_mm[2], y1: f.bbox_mm[3] })

export function boxOfPoints(pts: readonly (readonly [number, number])[]): Box | null {
  if (!pts.length) return null
  const b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity }
  for (const [x, y] of pts) {
    if (x < b.x0) b.x0 = x
    if (x > b.x1) b.x1 = x
    if (y < b.y0) b.y0 = y
    if (y > b.y1) b.y1 = y
  }
  return b
}

export function unionBox(a: Box | null, b: Box | null): Box | null {
  if (!a) return b
  if (!b) return a
  return { x0: Math.min(a.x0, b.x0), y0: Math.min(a.y0, b.y0), x1: Math.max(a.x1, b.x1), y1: Math.max(a.y1, b.y1) }
}

/** Board bounds: the Edge.Cuts outline, else everything on every net. */
export function boardBox(board: BoardInfo | undefined, index: HitIndex | null): Box | null {
  if (!board) return null
  const o = boxOfPoints(board.outline_mm)
  if (o) return o
  let b: Box | null = null
  if (index) for (const n of board.nets) b = unionBox(b, index.netBox(n))
  for (const f of board.footprints) b = unionBox(b, fpBox(f))
  return b
}

/** Zone id `"<layer>#<index>"` -> its net, over every layer. */
export function zoneNets(geometry: Record<string, LayerGeometry>): Map<string, string> {
  const m = new Map<string, string>()
  for (const [layer, g] of Object.entries(geometry)) g.zones.forEach((z, i) => m.set(`${layer}#${i}`, z.net))
  return m
}

/**
 * Renderer net state, indexed by net id (`netIdsFor` numbering: nets[i] has id i + 1, id 0 = no net).
 * Selected nets highlight. Once anything on a net is selected (nets, or zones whose net stays normal), the other
 * nets hide when the selection is isolated, else dim when `dimUnselected`, else stay normal.
 */
export function buildNetState(nets: string[], sel: Selection, zoneNet: Map<string, string>, dimUnselected: boolean): Uint8Array {
  const out = new Uint8Array(nets.length + 1)
  const hi = new Set(sel.nets)
  const keep = new Set<string>()
  for (const z of sel.zones) {
    const n = zoneNet.get(z)
    if (n !== undefined) keep.add(n)
  }
  if (hi.size === 0 && keep.size === 0) return out
  const others = sel.isolate ? NET_HIDDEN : dimUnselected ? NET_DIM : NET_NORMAL
  nets.forEach((n, i) => { out[i + 1] = hi.has(n) ? NET_HIGHLIGHT : keep.has(n) ? NET_NORMAL : others })
  return out
}

function rgb(hex: string): [number, number, number] {
  return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)]
}

/** RGBA per net id from the classifier's classes (alpha 0 = unclassified, keeps the layer colour). */
export function buildNetColours(nets: string[], classes: ClassifiedNet[]): Uint8Array {
  const out = new Uint8Array((nets.length + 1) * 4)
  const cls = new Map(classes.map((c) => [c.net, c.cls]))
  nets.forEach((n, i) => {
    const c = cls.get(n)
    const hex = c ? CLASS_COLOURS[c] : undefined
    if (!hex) return
    out.set([...rgb(hex), 255], (i + 1) * 4)
  })
  return out
}

/** Bounds of everything selected: nets, zones and parts. */
export function selectionBox(sel: Selection, index: HitIndex | null, footprints: Footprint[]): Box | null {
  let b: Box | null = null
  if (index) {
    for (const n of sel.nets) b = unionBox(b, index.netBox(n))
    for (const z of sel.zones) b = unionBox(b, index.zoneBox(z))
  }
  for (const r of sel.parts) {
    const f = footprints.find((x) => x.ref === r)
    if (f) b = unionBox(b, fpBox(f))
  }
  return b
}

/** Margin around a selection shown by "3D view of selection" (mm). */
export const REGION_MARGIN_MM = 2

/** A box from two corners in any order; null when it has no area. */
export function normalisedBox(a: readonly [number, number], b: readonly [number, number]): Box | null {
  const box = { x0: Math.min(a[0], b[0]), y0: Math.min(a[1], b[1]), x1: Math.max(a[0], b[0]), y1: Math.max(a[1], b[1]) }
  return box.x1 > box.x0 && box.y1 > box.y0 ? box : null
}

/**
 * The 3D view's region for a selection: the bounds of everything selected (as zoom-to-selection, plus the selected vias,
 * which Z leaves to their net) grown by 2 mm; null when nothing selected has a position.
 */
export function regionOfSelection(sel: Selection, index: HitIndex | null, footprints: Footprint[], geometry: Record<string, LayerGeometry>): Box | null {
  let b = selectionBox(sel, index, footprints)
  if (sel.vias.length) {
    // R29: a via index is its position in the first layer that lists vias
    const vias = Object.values(geometry).find((g) => g.vias.length)?.vias ?? []
    for (const i of sel.vias) {
      const v = vias[Number(i)]
      if (v) b = unionBox(b, { x0: v.at[0] - v.d / 2, y0: v.at[1] - v.d / 2, x1: v.at[0] + v.d / 2, y1: v.at[1] + v.d / 2 })
    }
  }
  const m = REGION_MARGIN_MM
  return b && { x0: b.x0 - m, y0: b.y0 - m, x1: b.x1 + m, y1: b.y1 + m }
}
