type ToScreen = (x: number, y: number) => [number, number]

const R = 15
const AMBER = '#FFC24B'
const FULL: React.CSSProperties = { position: 'absolute', inset: 0, display: 'block', pointerEvents: 'none' }

/** The ring and id of the finding shown on the board, the same size at any zoom. */
export function FindingMark({ mark, toScreen, w, h }: { mark: { x: number; y: number; label: string }; toScreen: ToScreen; w: number; h: number }) {
  const [sx, sy] = toScreen(mark.x, mark.y)
  const flip = sx + R + mark.label.length * 7 + 20 > w
  return (
    <div data-testid="finding-mark" style={{ ...FULL, overflow: 'hidden' }}>
      <svg width={w} height={h} aria-hidden="true" style={FULL}>
        <circle cx={sx} cy={sy} r={R} fill="none" stroke="#000" strokeOpacity={0.7} strokeWidth={5} />
        <circle cx={sx} cy={sy} r={R} fill="none" stroke={AMBER} strokeWidth={2.2} />
      </svg>
      <div className="mono" style={{
        position: 'absolute', top: sy - R - 12, ...(flip ? { right: w - sx + R } : { left: sx + R }), height: 18, boxSizing: 'border-box', padding: '0 5px',
        lineHeight: '16px', fontSize: 11, color: AMBER, whiteSpace: 'nowrap', background: 'rgba(11,12,14,.9)', border: `1px solid ${AMBER}`,
      }}>{mark.label}</div>
    </div>
  )
}
