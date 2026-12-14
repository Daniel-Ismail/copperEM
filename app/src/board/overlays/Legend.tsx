const STOPS = 16
const TICK_LINE_PX = 13
/** Height the title, caption and padding take from the legend; the rest is the colour bar. */
const CHROME_PX = 62
/** The budget label: two lines of this height; tick labels keep this gap from it or are left out. */
const MARK_LINE_PX = 12
const MARK_GAP_PX = 1

/** CSS gradient of a 256 x RGBA lookup table, low end at the bottom. */
export function lutGradient(lut: Uint8Array): string {
  const stops: string[] = []
  for (let i = 0; i <= STOPS; i++) {
    const k = Math.round((i / STOPS) * 255) * 4
    stops.push(`rgb(${lut[k]},${lut[k + 1]},${lut[k + 2]}) ${((i / STOPS) * 100).toFixed(2)}%`)
  }
  return `linear-gradient(to top, ${stops.join(', ')})`
}

/**
 * Heatmap legend at the top right (mockup): unit title, vertical gradient, tick labels, scale-mode caption. `mark`: the
 * threshold contour's value (t in the same scale, and its label, e.g. `25.5 mV budget`), drawn as a light line across
 * the bar with the label beside it in two lines (value, then the word after it).
 */
export function Legend({ title, lut, ticks, caption, stale, live, height, mark }: {
  title: string
  lut: Uint8Array
  ticks: { t: number; label: string }[]
  caption: string
  stale: boolean
  /** The result was solved on a live board (KiCad's open board): LIVE, replaced by STALE once stale. */
  live?: boolean
  height: number
  mark?: { t: number; label: string } | null
}) {
  const split = mark ? mark.label.lastIndexOf(' ') : -1
  const markLines = mark ? (split > 0 ? [mark.label.slice(0, split), mark.label.slice(split + 1)] : [mark.label]) : []
  // tick labels whose line would overlap the budget label (estimated in px over the bar height) are left out
  const barPx = Math.max(1, height - CHROME_PX)
  const markH = markLines.length * MARK_LINE_PX
  const markTop = mark ? Math.min(Math.max(0, (1 - mark.t) * barPx - MARK_LINE_PX / 2), barPx - markH) : 0
  const shown = mark ? ticks.filter((t) => {
    const y = (1 - t.t) * (barPx - TICK_LINE_PX)
    return y + TICK_LINE_PX + MARK_GAP_PX <= markTop || y >= markTop + markH + MARK_GAP_PX
  }) : ticks
  const chars = Math.max(3, ...shown.map((t) => t.label.length), ...markLines.map((l) => l.length))
  const top = (t: number, lineH: number) => `calc(${((1 - t) * 100).toFixed(2)}% - ${((1 - t) * lineH).toFixed(2)}px)`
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
        {!stale && live && (
          <span title="Solved live from KiCad's open board (not saved)"
            style={{ font: '600 9.5px var(--font-ui)', letterSpacing: '.04em', color: '#0E1620', background: 'var(--warn)', padding: '0 4px', borderRadius: 2 }}>
            LIVE
          </span>
        )}
      </div>
      <div style={{ flex: '1 1 auto', display: 'flex', gap: 6, minHeight: 0 }}>
        <div style={{ position: 'relative', width: 12, border: '1px solid #2B2F36', background: lutGradient(lut) }}>
          {mark && (
            <div data-testid="legend-mark-line" style={{
              position: 'absolute', left: -3, right: -4, height: 2, top: `calc(${((1 - mark.t) * 100).toFixed(2)}% - 1px)`,
              background: '#F5F7FA', boxShadow: '0 0 0 1px rgba(0,0,0,.55)',
            }} />
          )}
        </div>
        <div className="mono" style={{ position: 'relative', width: `${chars}ch`, fontSize: 10.5, color: '#B8BEC7' }}>
          {shown.map((t, i) => (
            <span key={i} style={{ position: 'absolute', left: 0, lineHeight: `${TICK_LINE_PX}px`, whiteSpace: 'nowrap', top: top(t.t, TICK_LINE_PX) }}>
              {t.label}
            </span>
          ))}
          {mark && (
            <span data-testid="legend-mark" aria-label={mark.label} style={{
              // the value line centred on the mark, the block kept inside the column
              position: 'absolute', left: 0, lineHeight: `${MARK_LINE_PX}px`, whiteSpace: 'nowrap',
              top: `clamp(0px, calc(${((1 - mark.t) * 100).toFixed(2)}% - ${MARK_LINE_PX / 2}px), calc(100% - ${markLines.length * MARK_LINE_PX}px))`,
            }}>
              {markLines.map((l, i) => (
                <span key={i} style={i ? { display: 'block', color: '#9AA2AD', fontSize: 9.5 } : { display: 'block', color: '#F5F7FA', fontWeight: 600 }}>
                  {i ? ` ${l}` : l}
                </span>
              ))}
            </span>
          )}
        </div>
      </div>
      <span style={{ fontSize: 10.5, color: '#7C848F', marginTop: 6, whiteSpace: 'nowrap' }}>{caption}</span>
    </div>
  )
}
