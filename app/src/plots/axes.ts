import type { PdnResult } from '../engine/types'
import { eng } from '../format'

/** Plot margins in CSS px: room for the y labels on the left and the x labels below. */
export const MARGIN = { l: 64, r: 16, t: 16, b: 34 }

/** Engineering format (Ruling R32): one formatter, `eng`, with a significant-digit count. */
export const fmtEng = (v: number, unit: string, digits = 3): string => eng(v, unit, digits)

const pow10 = (k: number) => Number(`1e${k}`)

/** Decade major ticks and 2..9 minor ticks inside [lo, hi] (both inclusive, lo > 0). */
export function logTicks(lo: number, hi: number): { major: number[]; minor: number[] } {
  const major: number[] = [], minor: number[] = []
  if (!(lo > 0) || !(hi >= lo)) return { major, minor }
  const eps = 1 + 1e-9
  for (let k = Math.floor(Math.log10(lo)); k <= Math.ceil(Math.log10(hi)); k++) {
    const d = pow10(k)
    if (d >= lo / eps && d <= hi * eps) major.push(d)
    for (let m = 2; m <= 9; m++) {
      const v = Number((m * d).toPrecision(12))
      if (v >= lo / eps && v <= hi * eps) minor.push(v)
    }
  }
  return { major, minor }
}

/** Index of the sample of ascending `f` nearest to `x` in log space (binary search). */
export function nearestIndex(f: number[], x: number): number {
  if (f.length < 2 || !(x > f[0])) return 0
  if (x >= f[f.length - 1]) return f.length - 1
  let lo = 0, hi = f.length - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (f[mid] <= x) lo = mid; else hi = mid
  }
  return Math.log(x / f[lo]) <= Math.log(f[hi] / x) ? lo : hi
}

export interface LogScale { toPx(v: number): number; fromPx(px: number): number }

/** Log axis: value range [lo, hi] onto pixels p0..p1 (p1 < p0 for a y axis that grows upwards). */
export function logScale(lo: number, hi: number, p0: number, p1: number): LogScale {
  const a = Math.log10(lo), b = Math.log10(hi)
  return {
    toPx: (v) => p0 + ((Math.log10(v) - a) / (b - a)) * (p1 - p0),
    fromPx: (px) => Math.pow(10, a + ((px - p0) / (p1 - p0)) * (b - a)),
  }
}

/** y axis range (Ω) of the Z(f) plot: min(z_lo, z_target) / 2 up to max(z_hi) × 2. */
export function yRange(r: PdnResult): [number, number] {
  const fin = (a: number[] | undefined) => (a ?? []).filter((v) => Number.isFinite(v) && v > 0)
  const lo = fin(r.z_lo?.length === r.f.length ? r.z_lo : r.z), hi = fin(r.z_hi?.length === r.f.length ? r.z_hi : r.z)
  return [Math.min(...lo, ...fin(r.z), r.z_target) / 2, Math.max(...hi, ...fin(r.z)) * 2]
}
