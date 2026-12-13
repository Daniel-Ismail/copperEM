/** Compact provenance pill (same style as the legend's STALE pill) beside a solved number. */
export function Tag({ text }: { text: string }) {
  return (
    <span style={{
      font: '600 9.5px var(--font-ui)', letterSpacing: '.04em', color: '#0E1620', background: 'var(--warn)',
      padding: '0 4px', borderRadius: 2, marginLeft: 6, whiteSpace: 'nowrap',
    }}>{text}</span>
  )
}
