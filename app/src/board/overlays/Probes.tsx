import { Tag } from './Tag'

type ToScreen = (x: number, y: number) => [number, number]
export type ProbeMark = { id: number; x: number; y: number; label: string; tags?: string[] }

const CHAR_PX = 6.7
const FULL: React.CSSProperties = { position: 'absolute', inset: 0, display: 'block', pointerEvents: 'none' }

/** Probe markers (mockup): a white cross and a label box `P1 30.2 mV`, flipped left near the right edge. */
export function Probes({ probes, toScreen, w, h }: { probes: ProbeMark[]; toScreen: ToScreen; w: number; h: number }) {
  if (!probes.length) return null
  const marks = probes.map((p) => ({ ...p, s: toScreen(p.x, p.y) }))
  return (
    <div data-testid="probes" style={FULL}>
      <svg width={w} height={h} aria-hidden="true" style={FULL}>
        {marks.map(({ id, s: [sx, sy] }) => (
          <g key={id}>
            <path d={`M${sx - 7} ${sy}h14M${sx} ${sy - 7}v14`} stroke="#000" strokeOpacity={0.6} strokeWidth={3.5} />
            <path d={`M${sx - 7} ${sy}h14M${sx} ${sy - 7}v14`} stroke="#FFFFFF" strokeWidth={1.6} />
          </g>
        ))}
      </svg>
      {marks.map(({ id, label, tags = [], s: [sx, sy] }) => {
        const flip = sx + 10 + (label.length + tags.reduce((n, t) => n + t.length + 1, 0)) * CHAR_PX + 9 > w - 12
        return (
          <div key={id} className="mono" style={{
            position: 'absolute', top: sy - 9, ...(flip ? { right: w - (sx - 10) } : { left: sx + 10 }), height: 18,
            boxSizing: 'border-box', padding: '0 4px', lineHeight: '16px', fontSize: 11, color: '#FFFFFF', whiteSpace: 'nowrap',
            background: 'rgba(11,12,14,.88)', border: '1px solid rgba(255,255,255,.45)',
          }}>{label}{tags.map((t) => <Tag key={t} text={t} />)}</div>
        )
      })}
    </div>
  )
}
