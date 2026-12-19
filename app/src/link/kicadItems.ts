// What CopperEM sends to KiCad from its results: the vias with the most current, and marker labels for findings.
import type { DcVia, Finding } from '../engine/types'
import type { Marker } from './types'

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
export function markersOf(findings: readonly Finding[]): Marker[] {
  return findings.flatMap(f => (f.at_mm ? [{ label: markerLabel(f), at_mm: [f.at_mm[0], f.at_mm[1]] as [number, number] }] : []))
}
