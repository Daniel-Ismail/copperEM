// What CopperEM sends to KiCad from its results: the vias with the most current, and marker labels for findings.
import { decodeF32, encodeF32, type DcResult } from '../engine/decode'
import type { DcVia, Finding, FixWire, LayerMapWire, PlaneMapWire, TraceResult } from '../engine/types'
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

/**
 * What a map in KiCad shows, as one string: a layer name is the rail's voltage drop there, and `kind|layer` the others.
 * `current`: how close copper and vias are to their current limit, on the rail; `return`: the same on its ground; `rise`: the
 * rail's ground above its 0 V. `tree` and `tree-rise`: the same over every net of the power tree and its one ground.
 */
export type MapKind = 'drop' | 'current' | 'return' | 'rise' | 'tree' | 'tree-rise'
export const mapId = (kind: MapKind, layer: string) => (kind === 'drop' ? layer : `${kind}|${layer}`)
export function mapOf(id: string): { kind: MapKind; layer: string } {
  const i = id.indexOf('|')
  return i > 0 ? { kind: id.slice(0, i) as MapKind, layer: id.slice(i + 1) } : { kind: 'drop', layer: id }
}
export const ofTree = (id: string) => id.startsWith('tree')
/** Volts, or a share of a current limit. */
export const isShare = (id: string) => ['current', 'return', 'tree'].includes(mapOf(id).kind)

const CURRENT_RULES = new Set(['VIA-CURRENT', 'COPPER-CURRENT'])
export const isCurrent = (f: Pick<Finding, 'rule'>) => CURRENT_RULES.has(f.rule)
/** The current findings among `list`, each place once: the shared ground's come with every rail. */
export function currentFindings(list: readonly Finding[]): Finding[] {
  const seen = new Set<string>()
  return list.filter((f) => {
    const key = `${f.rule}|${f.net}|${f.layer}|${f.at_mm}`
    return isCurrent(f) && !seen.has(key) && seen.add(key) !== undefined
  })
}

/** A `dc.layer_map` for KiCad. A share is drawn from 0 to the limit, the ground rise from 0 to its highest. */
export function kicadLayerMapOf(w: LayerMapWire, findings: readonly Finding[], sha256: string): KicadMap {
  const { x0_mm, y0_mm, h_mm, nx, ny, values } = w
  const rings = w.kind === 'rise' ? [] : findings.flatMap((f) => (f.at_mm && isCurrent(f) && (f.rule === 'VIA-CURRENT' || f.layer === w.layer) ? [f.at_mm] : []))
  return { x0_mm, y0_mm, h_mm, nx, ny, values, top: w.kind === 'current' ? 1 : w.max > 0 ? w.max : 1, sha256, rings_mm: rings }
}

/** The part of a map within `half_mm` of a place, for a close-up: null when there is no copper in it. */
export function closeUp(m: KicadMap, at: [number, number], half_mm = CLOSE_UP_MM): KicadMap | null {
  const cell = (v: number, n: number) => Math.min(n, Math.max(0, Math.round(v)))
  const i0 = cell((at[0] - half_mm - m.x0_mm) / m.h_mm, m.nx), i1 = cell((at[0] + half_mm - m.x0_mm) / m.h_mm, m.nx)
  const j0 = cell((at[1] - half_mm - m.y0_mm) / m.h_mm, m.ny), j1 = cell((at[1] + half_mm - m.y0_mm) / m.h_mm, m.ny)
  const nx = i1 - i0, ny = j1 - j0
  if (nx < 1 || ny < 1) return null
  const all = decodeF32(m.values, m.nx * m.ny), part = new Float32Array(nx * ny)
  for (let j = 0; j < ny; j++) part.set(all.subarray((j0 + j) * m.nx + i0, (j0 + j) * m.nx + i1), j * nx)
  return part.some(Number.isFinite) ? { ...m, x0_mm: m.x0_mm + i0 * m.h_mm, y0_mm: m.y0_mm + j0 * m.h_mm, nx, ny, values: encodeF32(part) } : null
}
const CLOSE_UP_MM = 8

/**
 * A trace for KiCad: 1 where its reference plane is missing, TRACE_WHOLE where it is whole, with a ring at each break. All its
 * layers are drawn together. Null without tracks. `mark`: 1 on these pieces instead, with one ring.
 */
export function kicadTraceMapOf(r: Pick<TraceResult, 'drawing' | 'breaks'>, sha256: string, mark?: { pieces: number[]; at_mm: [number, number] }): KicadMap | null {
  if (!r.drawing.length) return null
  const marked = mark && new Set(mark.pieces)
  const reach = (k: 0 | 1, sign: 1 | -1) => r.drawing.reduce((v, p) => Math.max(v, sign * p[k] + p[4] / 2, sign * p[k + 2] + p[4] / 2), -Infinity)
  const x0 = -reach(0, -1) - TRACE_EDGE_MM, y0 = -reach(1, -1) - TRACE_EDGE_MM, w = reach(0, 1) + TRACE_EDGE_MM - x0, h = reach(1, 1) + TRACE_EDGE_MM - y0
  const h_mm = Math.max(0.05, Math.max(w, h) / TRACE_CELLS), nx = Math.ceil(w / h_mm), ny = Math.ceil(h / h_mm)
  const v = new Float32Array(nx * ny).fill(NaN)
  for (const [n, [ax, ay, bx, by, width, , broken]] of r.drawing.entries()) {
    const red = marked ? marked.has(n) : !!broken
    const half = Math.max(width / 2, h_mm), dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy
    const cell = (c: number, o: number, n: number) => Math.min(n - 1, Math.max(0, Math.floor((c - o) / h_mm)))
    for (let j = cell(Math.min(ay, by) - half, y0, ny); j <= cell(Math.max(ay, by) + half, y0, ny); j++) {
      for (let i = cell(Math.min(ax, bx) - half, x0, nx); i <= cell(Math.max(ax, bx) + half, x0, nx); i++) {
        const x = x0 + (i + 0.5) * h_mm - ax, y = y0 + (j + 0.5) * h_mm - ay, t = l2 ? Math.min(1, Math.max(0, (x * dx + y * dy) / l2)) : 0
        // a break is drawn over whole trace, never under it
        if (Math.hypot(x - t * dx, y - t * dy) <= half && v[j * nx + i] !== 1) v[j * nx + i] = red ? 1 : TRACE_WHOLE
      }
    }
  }
  return { x0_mm: x0, y0_mm: y0, h_mm, nx, ny, values: encodeF32(v), top: 1, sha256, rings_mm: mark ? [mark.at_mm] : r.breaks.map((b) => b.at_mm) }
}
const TRACE_WHOLE = 0.15, TRACE_CELLS = 1500, TRACE_EDGE_MM = 1

/** The new vias and the new copper on `layer` of a suggestion, as closed lines. */
export function fixOutlines(f: Pick<FixWire, 'vias' | 'copper'>, layer: string): [number, number][][] {
  const circle = (v: { at_mm: [number, number]; diameter_mm: number }) => Array.from({ length: 24 }, (_, k): [number, number] => {
    const a = (k * Math.PI) / 12
    return [v.at_mm[0] + (v.diameter_mm / 2) * Math.cos(a), v.at_mm[1] + (v.diameter_mm / 2) * Math.sin(a)]
  })
  return [...f.vias.map(circle), ...f.copper.filter((c) => c.layer === layer).map((c) => c.ring_mm)]
}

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

/** One marker per finding that has a board position. */
export function markersOf(findings: readonly Finding[]): Marker[] {
  return findings.flatMap(f => (f.at_mm ? [{ label: markerLabel(f), at_mm: [f.at_mm[0], f.at_mm[1]] as [number, number] }] : []))
}
