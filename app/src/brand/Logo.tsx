// The CopperEM mark ("Field loop": a copper C trace inside two field arcs) and wordmark. The wordmark font,
// Space Grotesk 500 / 700 (OFL), is bundled from @fontsource/space-grotesk and imported in main.tsx; nothing is fetched.

export const BRAND = 'CopperEM'
/** Copper on dark backgrounds, and on light ones. */
export const COPPER = '#D08A4A'
export const COPPER_LIGHT_BG = '#A35A22'

/** The mark's paths in its 64 x 64 viewBox. */
export const MARK_PATHS = {
  outer: 'M53.21 10.79 A30 30 0 1 0 53.21 53.21',
  middle: 'M48.97 15.03 A24 24 0 1 0 48.97 48.97',
  trace: 'M44.02 19.98 A17 17 0 1 0 44.02 44.02',
} as const

/** At or below this size (px) the field arcs drop out and only the C trace is drawn. */
const SMALL_PX = 16
/** Wordmark sizes at or above this (px) get the tighter letter-spacing. */
const LARGE_TEXT_PX = 20

/**
 * The CopperEM mark at `size` px, optionally followed by the wordmark ("Copper" 500 in the primary text colour, "EM"
 * 700 in copper). `textPx`: the wordmark size (default: the 12 px menu size for small marks, else 0.44 x size).
 */
export function Logo({ size, wordmark = false, tone = 'dark', textPx }: {
  size: number
  wordmark?: boolean
  tone?: 'dark' | 'light'
  textPx?: number
}) {
  const stroke = tone === 'light' ? COPPER_LIGHT_BG : COPPER
  const small = size <= SMALL_PX
  const fs = textPx ?? (small ? 12 : Math.round(size * 0.44))
  const arc = (d: string, opacity: number) => (
    <path d={d} fill="none" stroke={stroke} strokeWidth={1.75} strokeOpacity={opacity} strokeLinecap="round" />
  )
  const mark = (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" style={{ display: 'block', flex: `0 0 ${size}px` }}>
      {!small && arc(MARK_PATHS.outer, 0.35)}
      {!small && arc(MARK_PATHS.middle, 0.65)}
      <path d={MARK_PATHS.trace} fill="none" stroke={stroke} strokeWidth={7} strokeLinecap="round" />
    </svg>
  )
  if (!wordmark) return mark
  return (
    <span role="img" aria-label={BRAND} style={{ display: 'inline-flex', alignItems: 'center', gap: Math.round(size * (small ? 0.4 : 0.22)), flex: '0 0 auto' }}>
      {mark}
      <span style={{
        fontFamily: "'Space Grotesk', var(--font-ui)", fontSize: fs, lineHeight: 1, whiteSpace: 'nowrap',
        letterSpacing: fs >= LARGE_TEXT_PX ? '-0.5px' : undefined,
      }}>
        <span style={{ fontWeight: 500, color: tone === 'light' ? '#1B1D21' : 'var(--text)' }}>Copper</span>
        <span style={{ fontWeight: 700, color: tone === 'light' ? COPPER_LIGHT_BG : COPPER }}>EM</span>
      </span>
    </span>
  )
}
