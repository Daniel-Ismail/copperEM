// The full-wave (openEMS) curve of the Z(f) plot, all in this one file: its style and legend label, which result it is
// (`useFullwaveCurve`, from the store's full-wave slice) and how it is drawn (`drawFullwave`). ZPlot uses these three and
// nothing else of the check, so removing the check removes this file and those calls.
import { useShallow } from 'zustand/react/shallow'
import { useApp } from '../store/context'

export const FULLWAVE = {
  colour: '#A48BE0', width: 1.8, label: 'Full-wave (openEMS)',
  /** the shade over [f_lo, top], where the full-wave result is trusted */
  band: 'rgba(164,139,224,.08)', bandEdge: 'rgba(164,139,224,.35)',
} as const

/** The full-wave curve the plot shows: |Z| on its own frequencies, trusted over [fLo, top] only. */
export interface FullwaveCurve {
  f: number[]
  z: number[]
  fLo: number
  top: number
  /** the board or rail changed since it was solved: hidden, and its legend entry says STALE */
  stale: boolean
}

/** The store's full-wave result when it belongs to the PDN result on screen (its job), else `null`. */
export function useFullwaveCurve(): FullwaveCurve | null {
  return useApp(useShallow((s) => {
    const fw = s.fullwave
    const r = fw.result
    if (!r || !s.pdn.result || !s.pdn.jobId || fw.forPdnJob !== s.pdn.jobId || r.f.length < 2 || r.z_fw.length !== r.f.length) return null
    return { f: r.f, z: r.z_fw, fLo: r.f_lo_hz, top: r.f[r.f.length - 1], stale: fw.stale }
  })) as FullwaveCurve | null
}

/** The values the plot's y range must hold for the curve (none while it is hidden). */
export function fullwaveRange(c: FullwaveCurve | null | undefined): number[] {
  return c && !c.stale ? c.z.filter((_, i) => c.f[i] >= c.fLo) : []
}

/**
 * Shades [f_lo, top] (clipped to the plot's frequency range) and draws |Z| over it; nothing when stale. `X` and `Y` are
 * the plot's scales, `[L, R] x [T, B]` its frame, `[x0, x1]` its frequency range. Called inside the frame's clip.
 */
export function drawFullwave(ctx: CanvasRenderingContext2D, c: FullwaveCurve, X: (f: number) => number, Y: (z: number) => number,
  frame: { L: number; R: number; T: number; B: number }, x0: number, x1: number) {
  if (c.stale) return
  const lo = Math.max(c.fLo, x0), hi = Math.min(c.top, x1)
  if (!(hi > lo)) return
  const a = X(lo), b = X(hi)
  ctx.fillStyle = FULLWAVE.band
  ctx.fillRect(a, frame.T, b - a, frame.B - frame.T)
  ctx.strokeStyle = FULLWAVE.bandEdge; ctx.lineWidth = 1; ctx.setLineDash([2, 3])
  ctx.beginPath(); ctx.moveTo(Math.round(a) + .5, frame.T); ctx.lineTo(Math.round(a) + .5, frame.B); ctx.stroke()
  ctx.setLineDash([])
  ctx.strokeStyle = FULLWAVE.colour; ctx.lineWidth = FULLWAVE.width; ctx.lineJoin = 'round'
  ctx.beginPath()
  let first = true
  c.f.forEach((f, i) => {
    if (f < c.fLo || f > c.top || !(c.z[i] > 0)) return
    if (first) { ctx.moveTo(X(f), Y(c.z[i])); first = false } else ctx.lineTo(X(f), Y(c.z[i]))
  })
  ctx.stroke()
}
