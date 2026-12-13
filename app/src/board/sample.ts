import type { GridInfo } from '../engine/types'

/** Nearest-cell lookup of a (ny, nx) map. null outside the grid or on NaN. */
export function sampleGrid(g: GridInfo, data: Float32Array, x: number, y: number): number | null {
  const i = Math.floor((x - g.x0_mm) / g.h_mm)
  const j = Math.floor((y - g.y0_mm) / g.h_mm)
  if (!(i >= 0 && i < g.nx && j >= 0 && j < g.ny)) return null
  const v = data[j * g.nx + i]
  return Number.isNaN(v) ? null : v
}
