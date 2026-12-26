// What CopperEM sends to KiCad from its results: the vias with the most current, and marker labels for findings.
import { decodeF32, encodeF32, type DcResult } from '../engine/decode'
import type { DcVia, Finding, PlaneMapWire } from '../engine/types'
import type { KicadMap, Marker } from './types'

export const TOP_VIAS = 10
const LABEL_MAX = 200 // docs/rpc.md: `label` is at most 200 characters

/** The `n` vias with the largest |current| that KiCad knows (non-empty uuid) and that carry current (not marked unconnected).
 * The engine reports one entry per barrel segment (a through via spans several plane pairs), so a KiCad via is listed once,
 * by its segment with the most current. */
export function topVias(vias: readonly DcVia[], n = TOP_VIAS): DcVia[] {
  const seen = new Set<string>()
  return vias
    .filter(v => v.uuid !== '' && v.connected !== false && Number.isFinite(v.current_a))
    .sort((a, b) => Math.abs(b.current_a) - Math.abs(a.current_a))
    .filter(v => !seen.has(v.uuid) && seen.add(v.uuid) !== undefined)
    .slice(0, n)
}

/** `CopperEM <id> <value>` on one line (the value as the findings dock shows it). */
export function markerLabel(f: Pick<Finding, 'id' | 'value'>): string {
  return `CopperEM ${f.id} ${f.value ?? ''}`.replace(/\s+/g, ' ').trim().slice(0, LABEL_MAX)
}

/** One marker per finding that has a board position. */
/**
 * The drop map of `layer` for KiCad, on one scale for every layer (0 to the rail's largest drop), with a ring at each
 * finding, whatever its layer: the place to look at. Null where the rail has no copper on the layer.
 */
export function kicadMapOf(r: DcResult, layer: string, sha256: string): KicadMap | null {
  const i = r.grid.layers.indexOf(layer), drop = r.drop[i]
  if (!drop || !drop.some(Number.isFinite)) return null
  const { x0_mm, y0_mm, h_mm, nx, ny } = r.grid
  const rings = r.findings.flatMap((f) => (f.at_mm && f.severity !== 'info' ? [f.at_mm] : []))
  return { x0_mm, y0_mm, h_mm, nx, ny, values: encodeF32(drop), top: mapScale(r), sha256, rings_mm: rings }
}

/** The plane impedance map at one frequency, with a ring at the port. Null for a map without copper. */
export function kicadPlaneMapOf(w: PlaneMapWire, sha256: string): KicadMap | null {
  const { x0_mm, y0_mm, h_mm, nx, ny } = w
  let top = 0
  for (const z of decodeF32(w.z_ohm, nx * ny)) if (z > top && Number.isFinite(z)) top = z
  return top > 0 ? { x0_mm, y0_mm, h_mm, nx, ny, values: w.z_ohm, top, sha256, rings_mm: [w.port_mm] } : null
}

/** The top of the maps' scale (mV): the largest drop on any layer. */
export function mapScale(r: DcResult): number {
  let v = 0
  for (const d of r.drop) for (const x of d) if (x > v) v = x
  return v || 1
}

/** The layers the rail has copper on, the one with the most copper first (its map says the most). */
export function mapLayers(r: DcResult): string[] {
  const cells = r.drop.map((d) => d.reduce((n, x) => n + (Number.isFinite(x) ? 1 : 0), 0))
  return r.grid.layers.map((l, i) => ({ l, n: cells[i] ?? 0 })).filter((x) => x.n > 0).sort((a, b) => b.n - a.n).map((x) => x.l)
}

export function markersOf(findings: readonly Finding[]): Marker[] {
  return findings.flatMap(f => (f.at_mm ? [{ label: markerLabel(f), at_mm: [f.at_mm[0], f.at_mm[1]] as [number, number] }] : []))
}
