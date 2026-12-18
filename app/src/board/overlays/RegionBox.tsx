import { Tag } from './Tag'

type ToScreen = (x: number, y: number) => [number, number]

/**
 * The Region tool's dashed box (board mm in, screen out). Once released (`onOpen` given) a tag "Open in 3D" sits under
 * its bottom-right corner; while dragging there is none.
 */
export function RegionBox({ a, b, toScreen, w, h, onOpen }: {
  a: readonly [number, number]; b: readonly [number, number]; toScreen: ToScreen; w: number; h: number; onOpen?: () => void
}) {
  const [ax, ay] = toScreen(a[0], a[1]), [bx, by] = toScreen(b[0], b[1])
  const x = Math.min(ax, bx), y = Math.min(ay, by), bw = Math.abs(bx - ax), bh = Math.abs(by - ay)
  return (
    <div data-testid="region-box" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
      <svg width={w} height={h} aria-hidden="true" style={{ position: 'absolute', inset: 0, display: 'block' }}>
        <rect x={x} y={y} width={bw} height={bh} fill="#4FA3FF" fillOpacity={0.08} />
        <rect x={x} y={y} width={bw} height={bh} fill="none" stroke="#000" strokeOpacity={0.6} strokeWidth={3} strokeDasharray="6 4" />
        <rect x={x} y={y} width={bw} height={bh} fill="none" stroke="#7FC1FF" strokeWidth={1.4} strokeDasharray="6 4" />
      </svg>
      {onOpen && (
        <button data-ui type="button" aria-label="Open in 3D" onClick={onOpen} style={{
          position: 'absolute', left: Math.min(Math.max(0, x + bw - 64), w - 70), top: Math.min(y + bh + 6, h - 20), padding: 0, border: 'none',
          background: 'none', cursor: 'pointer', pointerEvents: 'auto',
        }}><Tag text="Open in 3D" /></button>
      )}
    </div>
  )
}
