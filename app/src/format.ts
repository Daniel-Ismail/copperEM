const PREFIXES: [number, string][] = [[1e9, 'G'], [1e6, 'M'], [1e3, 'k'], [1, ''], [1e-3, 'm'], [1e-6, 'µ'], [1e-9, 'n'], [1e-12, 'p']]

/** Engineering notation with 3 significant digits: `eng(8.5e-3, 'Ω')` is `8.50 mΩ`, `eng(990e3, 'Hz')` is `990 kHz`. */
export function eng(value: number, unit: string): string {
  if (!Number.isFinite(value)) return '—'
  if (value === 0) return `0 ${unit}`
  const a = Math.abs(value)
  let i = PREFIXES.findIndex(([f]) => a >= f * 0.9995)
  if (i < 0) i = PREFIXES.length - 1
  const [f, p] = PREFIXES[i]
  const scaled = value / f
  const digits = Math.abs(scaled) >= 99.95 ? 0 : Math.abs(scaled) >= 9.995 ? 1 : 2
  return `${scaled.toFixed(digits)} ${p}${unit}`
}
