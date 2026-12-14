/**
 * Compact provenance pill (same style as the legend's STALE pill) beside a solved number. It never shrinks or wraps, so a
 * row that runs out of room cuts free text, never the provenance (R34).
 */
export function Tag({ text, title, ariaLabel }: { text: string; title?: string; ariaLabel?: string }) {
  return (
    <span title={title} aria-label={ariaLabel} role={ariaLabel ? 'note' : undefined} style={{
      font: '600 9.5px var(--font-ui)', letterSpacing: '.04em', color: '#0E1620', background: 'var(--warn)',
      padding: '0 4px', borderRadius: 2, marginLeft: 6, whiteSpace: 'nowrap', flexShrink: 0,
    }}>{text}</span>
  )
}

/** `pending confirmation` beside a value that rests on an unconfirmed model; never shrinks (R34). */
export function Pending({ marginLeft = 6 }: { marginLeft?: number }) {
  return <span style={{ color: 'var(--warn)', marginLeft, font: '11px var(--font-ui)', whiteSpace: 'nowrap', flexShrink: 0 }}>pending confirmation</span>
}
