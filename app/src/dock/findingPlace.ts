// Where a finding is on the board: what to select, which layer, what to frame and which point to ring.
import type { BoardInfo, Finding, LayerGeometry, Rail } from '../engine/types'
import type { Box } from '../board/camera'
import { boxOfPoints, fpBox, unionBox } from '../board/view'

/** A finding is framed with at least this much board around it (mm), so the place is recognisable and not one bare pad. */
export const MIN_VIEW_MM = 20
/** Board kept around framed parts (mm). */
export const PART_MARGIN_MM = 3

export interface FindingPlace {
  nets: string[]
  /** reference designators outlined on the board, all of them on it */
  parts: string[]
  /** the finding's copper layer; null: it has none */
  layer: string | null
  /** the outer layers the outlined parts sit on, the ringed part's first */
  sides: string[]
  /** what to frame; null: everything selected (the net) */
  box: Box | null
  /** the point ringed with the finding's id */
  mark: { x: number; y: number; label: string } | null
}

/** `b` grown about its middle to MIN_VIEW_MM in both directions. */
function atLeast(b: Box): Box {
  const gx = Math.max(0, MIN_VIEW_MM - (b.x1 - b.x0)) / 2, gy = Math.max(0, MIN_VIEW_MM - (b.y1 - b.y0)) / 2
  return { x0: b.x0 - gx, y0: b.y0 - gy, x1: b.x1 + gx, y1: b.y1 + gy }
}

/** The part whose |Z| a PDN result judges (the engine's `_port`). */
export const signoffPort = (r: Rail | undefined): string | null => r?.port?.ref ?? r?.sinks[0]?.ref ?? null

/**
 * The place of `f` on the board, or null when nothing of it is there. A finding with a position is there. One at a
 * frequency is a property of the rail as `port` (the sign-off load of the result) sees it, so it is at that load, with the
 * capacitors it names; a plane resonance belongs to the whole rail. Any other finding is at the parts it names, else on its net.
 */
export function findingPlace(f: Finding, board: BoardInfo | undefined, geometry: Record<string, LayerGeometry>, port: string | null): FindingPlace | null {
  if (!board) return null
  const byRef = new Map(board.footprints.map((x) => [x.ref, x]))
  const atPort = !f.at_mm && f.f_hz !== null && f.rule !== 'PDN-CAVITY' && port !== null && byRef.has(port)
  const parts = [...new Set([...(atPort ? [port] : []), ...f.parts])].filter((r) => byRef.has(r))
  const shapes = parts.map((r) => byRef.get(r)!)
  const nets = f.net && board.nets.includes(f.net) ? [f.net] : []
  const base = { nets, parts, layer: f.layer, sides: [...new Set(shapes.map((x) => x.layer))] }
  if (f.at_mm) {
    const [x, y] = f.at_mm
    return { ...base, box: atLeast({ x0: x, y0: y, x1: x, y1: y }), mark: { x, y, label: f.id } }
  }
  if (shapes.length) {
    const b = shapes.reduce<Box | null>((a, x) => unionBox(a, fpBox(x)), null)!
    const m = PART_MARGIN_MM
    // ringed at the load's pads on the net: a connector's other pins may be far from them
    const pads = atPort ? Object.values(geometry).flatMap((g) => g.pads.filter((q) => q.ref === port && q.net === f.net).flatMap((q) => q.poly)) : []
    const p = atPort ? boxOfPoints(pads) ?? fpBox(byRef.get(port)!) : null
    return {
      ...base, box: atLeast({ x0: b.x0 - m, y0: b.y0 - m, x1: b.x1 + m, y1: b.y1 + m }),
      mark: p ? { x: (p.x0 + p.x1) / 2, y: (p.y0 + p.y1) / 2, label: f.id } : null,
    }
  }
  return nets.length ? { ...base, box: null, mark: null } : null
}
