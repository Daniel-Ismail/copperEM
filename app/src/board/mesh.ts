import earcut from 'earcut'
import type { LayerGeometry } from '../engine/types'
import { viaSpans } from './hit'

export type LayerMesh = {
  /** x, y in mm per vertex */
  positions: Float32Array
  /** net id per vertex (0 = none) */
  netId: Float32Array
  indices: Uint32Array
  /** x, y, r, netId per via */
  vias: Float32Array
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
  for (const [net, rings] of Object.entries(g.nets)) {
    const id = netIds.get(net) ?? 0
    for (const r of rings) {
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
  }
  const vias: number[] = []
  for (const v of g.vias) {
    if (viaSpans(v.layers, g.layer)) vias.push(v.at[0], v.at[1], v.d / 2, netIds.get(v.net) ?? 0)
  }
  return {
    positions: new Float32Array(pos),
    netId: new Float32Array(ids),
    indices: new Uint32Array(idx),
    vias: new Float32Array(vias),
  }
}
