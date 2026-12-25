import type { PdnPort } from '../engine/types'
import { eng, engParts } from '../format'

/** One decimal below 100 of its prefixed unit, none from 100: `22.1 mΩ`, `9.4 nH`, `320 pH`. */
const oneDecimal = (v: number, unit: string) => eng(v, unit, Number(engParts(v, unit).num) < 10 ? 2 : 3)

const length = (p: PdnPort) => oneDecimal(p.path_mm! * 1e-3, 'm')

/** How a port reaches the planes, short: `vias`, `on plate`, `path 20.0 mm`. */
export function connectionShort(p: PdnPort): string {
  return p.connection === 'vias' ? 'vias' : p.connection === 'on_plate' ? 'on plate' : `path ${length(p)}`
}

/** How a port of the local correction set reads (`local` present): its ΔL when corrected, else the engine's reason. */
function localClause(p: PdnPort): string {
  if (p.local === undefined) return ''
  if (p.local !== 'corrected') return `; ${p.local}`
  const dl = p.local_h ?? 0
  return `; corrected by a local field solve: ${dl < 0 ? '-' : '+'}${oneDecimal(Math.abs(dl), 'H')}`
}

/**
 * How a port reaches the planes, in full: a path with its length, R, L and the parts that share its copper; then, on a
 * port of the local correction set, whether its pad on the plate is corrected and by how much.
 */
export function connectionText(p: PdnPort): string {
  if (p.connection === 'vias') return `through vias${localClause(p)}`
  if (p.connection === 'on_plate') return `on its pad${localClause(p)}`
  const shared = p.shared_with?.length ? `, shared with ${p.shared_with.join(', ')}` : ''
  return `through ${length(p)} of copper (${oneDecimal(p.path_r_ohm!, 'Ω')}, ${oneDecimal(p.path_l_h!, 'H')})${shared}${localClause(p)}`
}
