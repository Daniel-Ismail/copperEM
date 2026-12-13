const STOPS = 16
const TICK_LINE_PX = 13

/** CSS gradient of a 256 x RGBA lookup table, low end at the bottom. */
export function lutGradient(lut: Uint8Array): string {
  const stops: string[] = []
  for (let i = 0; i <= STOPS; i++) {
    const k = Math.round((i / STOPS) * 255) * 4
    stops.push(`rgb(${lut[k]},${lut[k + 1]},${lut[k + 2]}) ${((i / STOPS) * 100).toFixed(2)}%`)
  }
  return `linear-gradient(to top, ${stops.join(', ')})`
}

/** Heatmap legend at the top right (mockup): unit title, vertical gradient, tick labels, scale-mode caption. */
export function Legend({ title, lut, ticks, caption, stale, height }: {
  title: string
  lut: Uint8Array
  ticks: { t: number; label: string }[]
  caption: string
  stale: boolean
  height: number
}) {
  const chars = Math.max(3, ...ticks.map((t) => t.label.length))
  return (
    <div data-testid="legend" style={{
      position: 'absolute', right: 10, top: 28, height, boxSizing: 'border-box', display: 'flex', flexDirection: 'column',
      padding: '8px 10px', background: 'rgba(19,21,24,.86)', border: '1px solid #2B2F36', borderRadius: 4, pointerEvents: 'none',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6, whiteSpace: 'nowrap' }}>
        <span style={{ fontSize: 11, color: '#9AA2AD' }}>{title}</span>
        {stale && (
          <span title="The board or the rail changed since this result was solved"
            style={{ font: '600 9.5px var(--font-ui)', letterSpacing: '.04em', color: '#0E1620', background: 'var(--warn)', padding: '0 4px', borderRadius: 2 }}>
            STALE
          </span>
        )}
      </div>
      <div style={{ flex: '1 1 auto', display: 'flex', gap: 6, minHeight: 0 }}>
        <div style={{ width: 12, border: '1px solid #2B2F36', background: lutGradient(lut) }} />
        <div className="mono" style={{ position: 'relative', width: `${chars}ch`, fontSize: 10.5, color: '#B8BEC7' }}>
          {ticks.map((t, i) => (
            <span key={i} style={{
              position: 'absolute', left: 0, lineHeight: `${TICK_LINE_PX}px`, whiteSpace: 'nowrap',
              top: `calc(${(1 - t.t) * 100}% - ${((1 - t.t) * TICK_LINE_PX).toFixed(2)}px)`,
            }}>{t.label}</span>
          ))}
        </div>
      </div>
      <span style={{ fontSize: 10.5, color: '#7C848F', marginTop: 6, whiteSpace: 'nowrap' }}>{caption}</span>
    </div>
  )
}
