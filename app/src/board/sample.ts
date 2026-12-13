import type { GridInfo } from '../engine/types'
import { filterValid } from './heat'

/**
 * The value of a (ny, nx) map at (x, y) mm, weighted exactly like the heat colour drawn there (heat.ts filterValid:
 * NaN-aware bilinear), so a readout sits on the same side of the budget as the colour and the contour (R39).
 * null outside the grid and inside a cell without data (off copper: NaN or not finite).
 */
export function sampleGrid(g: GridInfo, data: Float32Array, x: number, y: number): number | null {
  const px = (x - g.x0_mm) / g.h_mm
  const py = (y - g.y0_mm) / g.h_mm
  if (!(px >= 0 && px < g.nx && py >= 0 && py < g.ny)) return null
  const v = filterValid(g.nx, g.ny, px, py, (k) => (Number.isFinite(data[k]) ? data[k] : NaN))
  return Number.isNaN(v) ? null : v
}
