import earcut from 'earcut'
import type { LayerGeometry, Ring } from '../engine/types'
import { viaSpans } from './hit'
import { pourRings } from './pours'

export type LayerMesh = {
  /** x, y in mm per vertex */
  positions: Float32Array
  /** net id per vertex (0 = none) */
  netId: Float32Array
  indices: Uint32Array
  /**
   * The leading `signalCount` indices are the rings without a zone fill (tracks, pads, arcs); the rings that hold a
   * zone fill (pours, planes) follow. Over a heatmap only the leading part is drawn, so other layers' pours never wash
   * out the map.
   */
  signalCount: number
  /**
   * Per signal ring, thickest first (the signal rings are stored in this order): its thickness, 2 x area / perimeter in
   * mm (a trace's width; half the side of a square pad). The renderer skips the over-heat edge of copper under ~1.5 px
   * and draws copper under 1 px as its outline (I10). Absent: treated as one ring of unknown (large) thickness.
   */
  signalWidths?: Float32Array
  /** Per signal ring, the end of its triangles in `indices`: the k thickest rings are `indices[0 .. signalEnds[k-1])`. */
  signalEnds?: Uint32Array
  /** The signal rings' outlines (outer and holes) as line segments, index pairs into `positions`, in the same ring order. */
  outline?: Uint32Array
  /** Per signal ring, the end of its segments in `outline` (in indices, two per segment). */
  outlineEnds?: Uint32Array
  /** x, y, r, netId per via */
  vias: Float32Array
}

function ringArea(r: [number, number][]): number {
  let a = 0
  for (let i = 0; i < r.length; i++) {
    const [x0, y0] = r[i], [x1, y1] = r[(i + 1) % r.length]
    a += x0 * y1 - x1 * y0
  }
  return Math.abs(a) / 2
}
function ringLength(r: [number, number][]): number {
  let l = 0
  for (let i = 0; i < r.length; i++) {
    const [x0, y0] = r[i], [x1, y1] = r[(i + 1) % r.length]
    l += Math.hypot(x1 - x0, y1 - y0)
  }
  return l
}

/** A ring's thickness: 2 x area / perimeter (holes counted in both), mm. A long trace gives its width. */
export function ringThickness(r: Ring): number {
  const area = ringArea(r.outer) - r.holes.reduce((s, h) => s + ringArea(h), 0)
  const perim = ringLength(r.outer) + r.holes.reduce((s, h) => s + ringLength(h), 0)
  return perim > 0 ? (2 * Math.max(0, area)) / perim : 0
}

/** How many leading entries of a thickest-first list are at least `w` (binary search). */
export function ringsAtLeast(widths: ArrayLike<number>, w: number): number {
  let lo = 0, hi = widths.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (widths[mid] >= w) lo = mid + 1
    else hi = mid
  }
  return lo
}

/** Net ids numbered from 1; 0 means no net. */
export function netIdsFor(nets: string[]): Map<string, number> {
  return new Map(nets.map((n, i) => [n, i + 1]))
}

/** Triangulated copper of one layer (the engine's unioned copper per net, holes included) plus its vias. */
export function buildLayerMesh(g: LayerGeometry, netIds: Map<string, number>): LayerMesh {
  const pours = pourRings(g)
  const all = Object.entries(g.nets).flatMap(([net, rings]) => rings.map((r) => ({ id: netIds.get(net) ?? 0, ring: r })))
  const vias: number[] = []
  for (const v of g.vias) {
    if (viaSpans(v.layers, g.layer)) vias.push(v.at[0], v.at[1], v.d / 2, netIds.get(v.net) ?? 0)
  }
  return meshOfRings(all.filter((e) => !pours.has(e.ring)), all.filter((e) => pours.has(e.ring)), vias)
}

/**
 * The mesh of `signal` rings (stored thickest first, with their outlines) followed by `pour` rings; `vias` as x, y, r,
 * net id. Shared by buildLayerMesh and the renderer test harness.
 */
export function meshOfRings(signal: { id: number; ring: Ring }[], pour: { id: number; ring: Ring }[], vias: number[] = []): LayerMesh {
  const pos: number[] = []
  const ids: number[] = []
  const idx: number[] = []
  const lines: number[] = []
  const add = ({ id, ring: r }: { id: number; ring: Ring }, outline: boolean) => {
    const flat: number[] = []
    const holeStarts: number[] = []
    for (const p of r.outer) flat.push(p[0], p[1])
    for (const h of r.holes) {
      holeStarts.push(flat.length / 2)
      for (const p of h) flat.push(p[0], p[1])
    }
    const base = pos.length / 2
    const tri = earcut(flat, holeStarts)
    for (let i = 0; i < flat.length; i += 2) {
      pos.push(flat[i], flat[i + 1])
      ids.push(id)
    }
    for (const t of tri) idx.push(base + t)
    if (!outline) return
    const starts = [0, ...holeStarts, flat.length / 2]
    for (let k = 0; k + 1 < starts.length; k++) {
      const a = starts[k], n = starts[k + 1] - a
      for (let i = 0; i < n; i++) lines.push(base + a + i, base + a + ((i + 1) % n))
    }
  }
  // signal rings thickest first (a stable sort keeps the engine's order among equals)
  const sorted = signal.map((e) => ({ e, w: ringThickness(e.ring) })).sort((a, b) => b.w - a.w)
  const signalWidths = new Float32Array(sorted.length)
  const signalEnds = new Uint32Array(sorted.length)
  const outlineEnds = new Uint32Array(sorted.length)
  sorted.forEach(({ e, w }, k) => {
    add(e, true)
    signalWidths[k] = w
    signalEnds[k] = idx.length
    outlineEnds[k] = lines.length
  })
  const signalCount = idx.length
  for (const e of pour) add(e, false)
  return {
    positions: new Float32Array(pos),
    netId: new Float32Array(ids),
    indices: new Uint32Array(idx),
    signalCount,
    signalWidths, signalEnds,
    outline: new Uint32Array(lines), outlineEnds,
    vias: new Float32Array(vias),
  }
}
