import earcut from 'earcut'
import type { LayerGeometry, Ring } from '../engine/types'

/** Even-odd crossing test of one polygon ring. */
export function inRing(r: [number, number][], x: number, y: number): boolean {
  let inside = false
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
    const [xi, yi] = r[i], [xj, yj] = r[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

/** (x, y) lies in the ring's copper: inside its outer boundary and in none of its holes. */
export function inCopper(r: Ring, x: number, y: number): boolean {
  return inRing(r.outer, x, y) && !r.holes.some((h) => inRing(h, x, y))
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

/**
 * The rings of each net that hold one of the layer's zone fills (the engine unions fills with the net's other copper,
 * so a track or pad that touches a pour is part of the pour's ring). These are the layer's pours: never drawn over a
 * heatmap, and so never hit there either.
 */
export function pourRings(g: LayerGeometry): Set<Ring> {
  const out = new Set<Ring>()
  for (const z of g.zones) {
    const rings = g.nets[z.net]
    if (!rings?.length) continue
    for (const fill of z.rings) {
      const p = interiorPoint(fill)
      if (!p) continue
      const r = rings.find((x) => inCopper(x, p[0], p[1]))
      if (r) out.add(r)
    }
  }
  return out
}
