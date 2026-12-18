const PREFIXES: [number, string][] = [[1e9, 'G'], [1e6, 'M'], [1e3, 'k'], [1, ''], [1e-3, 'm'], [1e-6, 'µ'], [1e-9, 'n'], [1e-12, 'p']]

/**
 * Engineering notation with `digits` significant digits (default 3): `eng(8.5e-3, 'Ω')` is `8.50 mΩ`, `eng(990e3, 'Hz')` is
 * `990 kHz`, `eng(0.01, 'Ω', 1)` is `10 mΩ` (compact axis labels).
 */
export function eng(value: number, unit: string, digits = 3): string {
  const { num, unit: u } = engParts(value, unit, digits)
  return u ? `${num} ${u}` : num
}

/** `eng` as its number and its unit (with the prefix) apart: `{ num: '320', unit: 'pH' }`; `—` and no unit when not finite. */
export function engParts(value: number, unit: string, digits = 3): { num: string; unit: string } {
  if (!Number.isFinite(value)) return { num: '—', unit: '' }
  if (value === 0) return { num: '0', unit }
  const a = Math.abs(value)
  let i = PREFIXES.findIndex(([f]) => a >= f * 0.9995)
  if (i < 0) i = PREFIXES.length - 1
  const [f, p] = PREFIXES[i]
  const scaled = value / f
  const mag = Math.abs(scaled) >= 99.95 ? 2 : Math.abs(scaled) >= 9.995 ? 1 : 0 // integer digits - 1
  return { num: scaled.toFixed(Math.max(0, digits - 1 - mag)), unit: `${p}${unit}` }
}
