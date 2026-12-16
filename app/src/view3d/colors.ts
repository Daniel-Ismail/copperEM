// Colours of the 3D view: existing theme tokens only (theme/tokens.css), the shared board colormaps and their
// nonlinear (percentile) % mapping (board/colormaps.ts scaleValues, the Board tab's default scale).
import { scaleValues, type ScaleMode, type ScaleResult } from '../board/colormaps'

/** tokens.css values (three.js needs the colours themselves, not CSS variables); colors.test.ts checks they match. */
export const THEME = {
  ok: '#7EC88A',
  warn: '#E3B341',
  fail: '#E5534B',
  failText: '#FF8F87',
  muted: '#8A929C',
  text: '#EEF1F4',
} as const

/** "No result": copper and barrels without a (current, connected) solve, stale currents, or Current off. */
export const NEUTRAL = THEME.muted

/**
 * A via barrel segment by |I| / limit (a fraction, 0.95 = 95 %): under 50 % ok, 50-80 % warn, 80-100 % the light
 * fail tone, over 100 % the FAIL finding colour. Not a number (no current or no limit): neutral.
 */
export function viaColor(pct: number): string {
  if (!Number.isFinite(pct)) return NEUTRAL
  if (pct < 0.5) return THEME.ok
  if (pct < 0.8) return THEME.warn
  if (pct <= 1) return THEME.failText
  return THEME.fail
}

export type LoopGrade = 'good' | 'warn' | 'bad'
export const LOOP_COLOURS: Record<LoopGrade, string> = { good: THEME.ok, warn: THEME.warn, bad: THEME.fail }

/** A decap's mounting L against the best (lowest) of its group: within 25 % good, within 2x warn, above bad. */
export function loopColor(l: number, groupBest: number): LoopGrade {
  const r = l / groupBest
  if (!Number.isFinite(r)) return 'warn' // nothing to compare against
  return r <= 1.25 ? 'good' : r <= 2 ? 'warn' : 'bad'
}

/**
 * One |J| scale for every drawn map (rail and return together, so they compare directly): the Board tab's `mode`
 * mapping (percentile by default) of the pooled finite values capped at `jMax` (A/mm), with `jMax` itself the top
 * (t = 1, values above it too). `null` when no map has a value.
 */
export function jScale(maps: ArrayLike<number>[], jMax: number, mode: ScaleMode = 'percentile'): ScaleResult | null {
  if (!(jMax > 0) || !Number.isFinite(jMax)) return null
  let n = 0
  for (const m of maps) for (let i = 0; i < m.length; i++) if (Number.isFinite(m[i])) n++
  if (!n) return null
  const pooled = new Float32Array(n + 1)
  let k = 0
  for (const m of maps) for (let i = 0; i < m.length; i++) if (Number.isFinite(m[i])) pooled[k++] = Math.min(m[i], jMax)
  pooled[k] = jMax
  const base = scaleValues(pooled, mode)
  const toT = (x: number) => (!Number.isFinite(x) ? NaN : x >= jMax ? 1 : base.toT(x))
  return { ...base, hi: jMax, toT }
}

const NEUTRAL_RGB = [1, 3, 5].map(i => parseInt(NEUTRAL.slice(i, i + 2), 16))

/** RGBA8 texels of a |J| map through `toT` and a 256-entry colormap; cells without data (NaN) neutral grey. */
export function jTexels(v: ArrayLike<number>, toT: (x: number) => number, lut: Uint8Array): Uint8Array {
  const out = new Uint8Array(4 * v.length)
  for (let i = 0; i < v.length; i++) {
    const t = toT(v[i])
    if (Number.isNaN(t)) {
      out[4 * i] = NEUTRAL_RGB[0]; out[4 * i + 1] = NEUTRAL_RGB[1]; out[4 * i + 2] = NEUTRAL_RGB[2]; out[4 * i + 3] = 255
      continue
    }
    const c = 4 * Math.min(255, Math.max(0, Math.round(t * 255)))
    out[4 * i] = lut[c]; out[4 * i + 1] = lut[c + 1]; out[4 * i + 2] = lut[c + 2]; out[4 * i + 3] = 255
  }
  return out
}
