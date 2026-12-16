// |J| grid lookups of the 3D view, free of three.js so the panels (which load with the main bundle) can use them too.
import type { JMap } from './scene'

/** What a grid holds under a board point: a value, a cell without copper (NaN), or nothing (off the grid). */
export type JLookup = { kind: 'value'; v: number } | { kind: 'nocopper' } | { kind: 'off' }

export function jLookup(j: JMap, x: number, y: number): JLookup {
  const g = j.grid
  const i = Math.floor((x - g.x0_mm) / g.h_mm), k = Math.floor((y - g.y0_mm) / g.h_mm)
  if (i < 0 || k < 0 || i >= g.nx || k >= g.ny) return { kind: 'off' }
  const v = j.a_per_mm[k * g.nx + i]
  return Number.isFinite(v) ? { kind: 'value', v } : { kind: 'nocopper' }
}

/** |J| of the grid cell under board point (x, y) mm; `null` off the grid or on a cell without copper (NaN). */
export function jAt(j: JMap, x: number, y: number): number | null {
  const r = jLookup(j, x, y)
  return r.kind === 'value' ? r.v : null
}

/** The largest finite |J| of a grid (0 for none). */
export function maxJ(j: JMap): number {
  let m = 0
  for (const v of j.a_per_mm) if (v > m) m = v
  return m
}
