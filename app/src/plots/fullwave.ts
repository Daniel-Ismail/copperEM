// The full-wave (openEMS) curves of the Z(f) plot, all in this one file: their styles and legend labels, which results
// they are (`useFullwaveCurve`, `useTwoDCurve`, from the store's full-wave slice) and how they are drawn (`drawFullwave`,
// `drawSignoffFw`). ZPlot uses these and nothing else of the check, so removing the check removes this file and those calls.
import { createElement, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { isRefused } from '../engine/types'
import { eng } from '../format'
import { useApp } from '../store/context'
import { appliedCheck, selectedPreset } from '../store/fullwave'

export const FULLWAVE = {
  colour: '#A48BE0', width: 1.8, label: 'Full-wave (openEMS)',
  /** the shade over [f_lo, top], where the full-wave result is trusted */
  band: 'rgba(164,139,224,.08)', bandEdge: 'rgba(164,139,224,.35)',
} as const

/**
 * The sign-off curve of a full check applied to the result (spec §7.3): the worse of the 2D and the full-wave |Z| from
 * f_lo up, the 2D below. A wide translucent ribbon drawn under the 2D and full-wave curves: it follows whichever of the
 * two signs off at each frequency, so it reads apart from both.
 */
export const SIGNOFF_FW = { colour: 'rgba(238,241,244,.22)', width: 7, label: 'Sign-off: worse of 2D and full-wave' } as const

/** The full-wave curve the plot shows: |Z| on its own frequencies, trusted over [fLo, top] only. */
export interface FullwaveCurve {
  f: number[]
  z: number[]
  fLo: number
  top: number
  /** the board or rail changed since it was solved: hidden, and its legend entry says STALE */
  stale: boolean
}

/**
 * The store's full-wave result when it belongs to the PDN result on screen (its job) and is a full check, else `null`.
 * A quick check is an R_t-terminated response (spec §6.4/§7.3), not Z_in with caps: it is never drawn beside the 2D Z_in
 * (it shows in Run quality only).
 */
export function useFullwaveCurve(): FullwaveCurve | null {
  return useApp(useShallow((s) => {
    const fw = s.fullwave
    const r = fw.result
    if (!r || r.mode !== 'full' || !s.pdn.result || !s.pdn.jobId || fw.forPdnJob !== s.pdn.jobId || r.f.length < 2 || r.z_fw.length !== r.f.length) return null
    return { f: r.f, z: r.z_fw, fLo: r.f_lo_hz, top: r.f[r.f.length - 1], stale: fw.stale }
  })) as FullwaveCurve | null
}

/**
 * The 2D model's |Z| (the PDN result's own, on its own frequencies) while a full check signs off with it (applied, current,
 * compared: the result shown is the worse of the two), else `null`. The plot then draws it as the main curve and the
 * result shown as the sign-off curve (`drawSignoffFw`).
 */
export function useTwoDCurve(): { f: number[]; z: number[] } | null {
  return useApp(useShallow((s) => {
    const a = appliedCheck(s), r = s.pdn.result
    return a?.fullwave?.used && r && r.f.length === r.z.length ? { f: r.f, z: r.z } : null
  })) as { f: number[]; z: number[] } | null
}

/** The sign-off curve's legend entry. */
export function signoffFwLegend(): { key: 'signoff-fw'; label: string; swatch: ReactNode } {
  return {
    key: 'signoff-fw', label: SIGNOFF_FW.label,
    swatch: createElement('span', { style: { flex: '0 0 12px', height: 6, borderRadius: 3, background: SIGNOFF_FW.colour } }),
  }
}

/** Strokes the sign-off curve `z` on `f` (called inside the frame's clip, before the curves drawn over it). */
export function drawSignoffFw(ctx: CanvasRenderingContext2D, f: number[], z: number[], X: (f: number) => number, Y: (z: number) => number) {
  ctx.strokeStyle = SIGNOFF_FW.colour; ctx.lineWidth = SIGNOFF_FW.width; ctx.lineJoin = 'round'; ctx.lineCap = 'round'
  ctx.beginPath()
  f.forEach((x, i) => (i ? ctx.lineTo(X(x), Y(z[i])) : ctx.moveTo(X(x), Y(z[i]))))
  ctx.stroke()
  ctx.lineCap = 'butt'
}

/** The values the plot's y range must hold for the curve (none while it is hidden). */
export function fullwaveRange(c: FullwaveCurve | null | undefined): number[] {
  return c && !c.stale ? fullwavePoints(c).z : []
}

/** The points of the curve that are drawn: [f_lo, top] only. */
export function fullwavePoints(c: FullwaveCurve): { f: number[]; z: number[] } {
  const f: number[] = [], z: number[] = []
  c.f.forEach((x, i) => { if (x >= c.fLo && x <= c.top && c.z[i] > 0) { f.push(x); z.push(c.z[i]) } })
  return { f, z }
}

/** The legend entry of the curve: its label, swatch (line with the band's shade) and STALE state. */
export function fullwaveLegend(c: FullwaveCurve): { key: 'fullwave'; label: string; stale: boolean; swatch: ReactNode } {
  return {
    key: 'fullwave', label: FULLWAVE.label, stale: c.stale,
    swatch: createElement('span', { style: {
      flex: '0 0 12px', height: 0, borderTop: `2px solid ${FULLWAVE.colour}`, boxShadow: `0 0 0 3px ${FULLWAVE.band}`, opacity: c.stale ? .45 : 1,
    } }),
  }
}

/**
 * What Run quality says of the full-wave check, of this PDN job only (an estimate or result of another job shows nothing):
 * the mesh's cells and f_lo (the result's, else those of the preset a run would use: the selected one's estimate row), and
 * whether the result is stale. Quick and full checks both.
 */
export interface FullwaveQuality { cells?: string; fLo?: string; stale: boolean }
export function useFullwaveQuality(): FullwaveQuality | null {
  return useApp(useShallow((s) => {
    const { result, forPdnJob, stale } = s.fullwave
    if (!s.pdn.jobId || (result && forPdnJob !== s.pdn.jobId)) return null
    const estimate = s.fullwave.estimate?.job_id === s.pdn.jobId ? s.fullwave.estimate : undefined
    const preset = estimate && selectedPreset(s.fullwave)
    const row = preset ? estimate.presets.find((r) => r.preset === preset) : undefined
    const sel = row && !isRefused(row) ? row : undefined // a refused row has no mesh
    const cells = result ? result.cells : sel?.cells
    const fLo = result ? result.f_lo_hz : sel?.f_lo_hz ?? undefined
    if (cells === undefined && fLo === undefined) return null
    return {
      ...(cells !== undefined ? { cells: `${eng(cells, '')} cells` } : {}),
      ...(fLo !== undefined ? { fLo: `f_lo ${eng(fLo, 'Hz')}` } : {}),
      stale: stale && !!result,
    }
  })) as FullwaveQuality | null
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
  const pts = fullwavePoints(c)
  pts.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(pts.z[i])) : ctx.moveTo(X(f), Y(pts.z[i]))))
  ctx.stroke()
}
