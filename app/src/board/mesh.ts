import earcut from 'earcut'
import type { LayerGeometry, Ring } from '../engine/types'
import { viaSpans } from './hit'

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
  /** x, y, r, netId per via */
  vias: Float32Array
}

function inRing(r: [number, number][], x: number, y: number): boolean {
  let inside = false
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
    const [xi, yi] = r[i], [xj, yj] = r[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

/** A point strictly inside a polygon ring: the centroid of its largest triangle (fractured fills have slit slivers). */
function interiorPoint(ring: [number, number][]): [number, number] | null {
  const flat = ring.flatMap((p) => [p[0], p[1]])
  const tri = earcut(flat)
  let best = 0, at: [number, number] | null = null
  for (let i = 0; i < tri.length; i += 3) {
    const [a, b, c] = [tri[i] * 2, tri[i + 1] * 2, tri[i + 2] * 2]
    const area = Math.abs((flat[b] - flat[a]) * (flat[c + 1] - flat[a + 1]) - (flat[c] - flat[a]) * (flat[b + 1] - flat[a + 1]))
    if (area > best) { best = area; at = [(flat[a] + flat[b] + flat[c]) / 3, (flat[a + 1] + flat[b + 1] + flat[c + 1]) / 3] }
  }
  return at
}

/** The rings of each net that hold one of the layer's zone fills (the engine unions fills with the net's other copper). */
function pourRings(g: LayerGeometry): Set<Ring> {
  const out = new Set<Ring>()
  for (const z of g.zones) {
    const rings = g.nets[z.net]
    if (!rings?.length) continue
    for (const fill of z.rings) {
      const p = interiorPoint(fill)
      if (!p) continue
      const r = rings.find((x) => inRing(x.outer, p[0], p[1]) && !x.holes.some((h) => inRing(h, p[0], p[1])))
      if (r) out.add(r)
    }
  }
  return out
}

/** Net ids numbered from 1; 0 means no net. */
export function netIdsFor(nets: string[]): Map<string, number> {
  return new Map(nets.map((n, i) => [n, i + 1]))
}

/** Triangulated copper of one layer (the engine's unioned copper per net, holes included) plus its vias. */
export function buildLayerMesh(g: LayerGeometry, netIds: Map<string, number>): LayerMesh {
  const pos: number[] = []
  const ids: number[] = []
  const idx: number[] = []
  const pours = pourRings(g)
  const all = Object.entries(g.nets).flatMap(([net, rings]) => rings.map((r) => [net, r] as const))
  const add = ([net, r]: readonly [string, Ring]) => {
    const id = netIds.get(net) ?? 0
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
  }
  for (const e of all) if (!pours.has(e[1])) add(e)
  const signalCount = idx.length
  for (const e of all) if (pours.has(e[1])) add(e)
  const vias: number[] = []
  for (const v of g.vias) {
    if (viaSpans(v.layers, g.layer)) vias.push(v.at[0], v.at[1], v.d / 2, netIds.get(v.net) ?? 0)
  }
  return {
    positions: new Float32Array(pos),
    netId: new Float32Array(ids),
    indices: new Uint32Array(idx),
    signalCount,
    vias: new Float32Array(vias),
  }
}
