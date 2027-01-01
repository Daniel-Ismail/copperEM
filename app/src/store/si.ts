import type { LayerGeometry, LiveProvenance, SiPiece, SiProgress, SiResult, SiSpec, SiTarget } from '../engine/types'
import type { Finding } from '../engine/types'

/** The latest signal integrity run. */
export interface SiRunState {
  jobId?: string; progress?: SiProgress; result?: SiResult; error?: string; stale: boolean; durationMs?: number
  /** the `geometry` and the settings the result belongs to */
  forGeometry?: Record<string, LayerGeometry>; forSpec?: SiSpec
  live?: LiveProvenance
}
/** What the traces are coloured by. */
export type SiColour = 'target' | 'z' | 'delay'
/** The piece of a net whose cross-section is shown: an index into its `pieces`. */
export interface SiPick { net: string; piece: number }

export const PAD = 1, COUPLED = 2, BROKEN = 4
/** Fields of a piece (`SiResult.fields`). */
export const P = { x0: 0, y0: 1, x1: 2, y1: 3, width: 4, layer: 5, z: 6, zDiff: 7, delay: 8, section: 9, own: 10, flags: 11 } as const

export const EMPTY_SI: SiSpec = { targets: [], groups: [], accepted: [] }

/** The target of every net of `spec`. */
export function targetsByNet(spec: SiSpec | undefined): Map<string, SiTarget> {
  const m = new Map<string, SiTarget>()
  for (const t of spec?.targets ?? []) for (const n of [...(t.nets ?? []), ...(t.pairs ?? []).flat()]) m.set(n, t)
  return m
}

/** The impedance a piece is judged by: against its partner for a pair, else against the planes. Null where it has none of its own. */
export function pieceZ(p: SiPiece, t: SiTarget | undefined): number | null {
  if (p[P.flags] & (PAD | BROKEN)) return null
  if (t?.kind === 'diff') return p[P.zDiff] ?? (p[P.z] === null ? null : 2 * p[P.z]!)
  return p[P.z]
}

function distance(p: SiPiece, x: number, y: number): number {
  const dx = p[P.x1] - p[P.x0], dy = p[P.y1] - p[P.y0], l2 = dx * dx + dy * dy
  const t = l2 ? Math.max(0, Math.min(1, ((x - p[P.x0]) * dx + (y - p[P.y0]) * dy) / l2)) : 0
  return Math.hypot(x - p[P.x0] - t * dx, y - p[P.y0] - t * dy)
}

/** The piece of `net` nearest to (x, y), on `layer` when it has one there; without a point its longest one with a cross-section. */
export function pickPiece(r: SiResult, net: string, at?: { x: number; y: number; layer?: string }): SiPick | null {
  const pieces = r.nets.find((n) => n.net === net)?.pieces
  if (!pieces?.length) return null
  const li = at?.layer === undefined ? -1 : r.layers.indexOf(at.layer)
  const onLayer = pieces.some((p) => p[P.layer] === li)
  let best = -1, score = Infinity
  pieces.forEach((p, i) => {
    if (p[P.section] < 0 || (onLayer && p[P.layer] !== li)) return
    const s = at ? distance(p, at.x, at.y) : -Math.hypot(p[P.x1] - p[P.x0], p[P.y1] - p[P.y0])
    if (s < score) { score = s; best = i }
  })
  return best < 0 ? null : { net, piece: best }
}

/** The findings of the shown result; none without one. */
export const siFindings = (s: { siRun: SiRunState }): Finding[] => s.siRun.result?.findings ?? []

const STEP: Record<SiProgress['step'], string> = {
  copper: 'Reading the copper', cuts: 'Cutting cross-sections', fields: 'Solving cross-sections', spread: 'Checking the fab variation', neighbours: 'Solving its neighbours',
}
export const progressText = (p: SiProgress | undefined): string =>
  !p ? 'Starting…' : p.total > 1 ? `${STEP[p.step]} ${p.done}/${p.total}` : `${STEP[p.step]}…`

/** The piece whose cross-section is shown: the one picked, else the longest one of the first selected net. */
export function shownPick(r: SiResult | undefined, pick: SiPick | null, nets: readonly string[]): SiPick | null {
  if (!r) return null
  if (pick && (!nets.length || nets.includes(pick.net))) return pick
  return nets.length ? pickPiece(r, nets[0]) : null
}
