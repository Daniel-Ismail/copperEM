type Pt = readonly [number, number]
type ToScreen = (x: number, y: number) => [number, number]

const COLOUR = '#FFD166'
const FULL: React.CSSProperties = { position: 'absolute', inset: 0, display: 'block', pointerEvents: 'none' }

/** Measure line between two world points (or to the cursor while the second is pending), with distance, Δx, Δy in mm. */
export function Measure({ a, b, toScreen, w, h }: { a: Pt; b: Pt | null; toScreen: ToScreen; w: number; h: number }) {
  const [ax, ay] = toScreen(a[0], a[1])
  if (!b) {
    return (
      <div data-testid="measure" style={FULL}>
        <svg width={w} height={h} aria-hidden="true" style={FULL}>
          <circle cx={ax} cy={ay} r={3} fill="none" stroke="#000" strokeOpacity={0.6} strokeWidth={3} />
          <circle cx={ax} cy={ay} r={3} fill="none" stroke={COLOUR} strokeWidth={1.4} />
        </svg>
      </div>
    )
  }
  const [bx, by] = toScreen(b[0], b[1])
  const dx = b[0] - a[0], dy = b[1] - a[1]
  const L = Math.hypot(bx - ax, by - ay) || 1
  const nx = (-(by - ay) / L) * 5, ny = ((bx - ax) / L) * 5
  const d = `M${ax} ${ay}L${bx} ${by}M${ax + nx} ${ay + ny}L${ax - nx} ${ay - ny}M${bx + nx} ${by + ny}L${bx - nx} ${by - ny}`
  return (
    <div data-testid="measure" style={FULL}>
      <svg width={w} height={h} aria-hidden="true" style={FULL}>
        <path d={d} stroke="#000" strokeOpacity={0.6} strokeWidth={4} />
        <path d={d} stroke={COLOUR} strokeWidth={1.6} />
      </svg>
      <div className="mono" style={{
        position: 'absolute', left: (ax + bx) / 2 + 8, top: (ay + by) / 2 - 24, height: 18, boxSizing: 'border-box',
        padding: '0 5px', lineHeight: '16px', fontSize: 11, color: '#FFE7A8', whiteSpace: 'pre',
        background: 'rgba(11,12,14,.9)', border: '1px solid rgba(255,209,102,.6)',
      }}>{`${Math.hypot(dx, dy).toFixed(3)} mm  Δx ${dx.toFixed(2)}  Δy ${dy.toFixed(2)}`}</div>
    </div>
  )
}
