import { rulerTicks, screenToWorld, type Camera } from '../camera'
import { RULER_L, RULER_T } from '../view'

const BG = '#1B1D21'
const LINE = '#2B2F36'
const TICK = '#6A717B'
const LABEL = '#8A929C'
const MARK = '#6CB6FF'
const MAJOR_PX = 9
const MINOR_PX = 3.5
/** Major ticks at least this far apart (1-2-5 steps); 40 px gives the mockup's 10 mm labels at fit. */
const MIN_MAJOR_PX = 40
const mono = { fontFamily: 'var(--font-mono)' }
// Not fully opaque on purpose: Chromium's occlusion culling of the WebGL canvas under a fully opaque ruler layer
// dropped the bottom 18 px of the canvas from captured frames (seen in headless Chrome screenshots).
const LAYER: React.CSSProperties = { position: 'absolute', left: 0, top: 0, display: 'block', pointerEvents: 'none', opacity: 0.999 }

function fmtMm(v: number, step: number): string {
  const d = step >= 1 ? 0 : step >= 0.1 ? 1 : 2
  return (Math.abs(v) < 1e-9 ? 0 : v).toFixed(d)
}
const crisp = (v: number) => Math.round(v) + 0.5

/** Top (18 px) and left (34 px) rulers in mm with a cursor mark, and the `mm` corner box (mockup placement). */
export function Rulers({ cam, w, h, cursor }: { cam: Camera; w: number; h: number; cursor: { sx: number; sy: number } | null }) {
  const [x0, y0] = screenToWorld(cam, w, h, 0, 0)
  const [x1, y1] = screenToWorld(cam, w, h, w, h)
  const tx = rulerTicks(x0, x1, cam.zoom, MIN_MAJOR_PX)
  const ty = rulerTicks(y0, y1, cam.zoom, MIN_MAJOR_PX)
  const sx = (x: number) => (x - cam.cx) * cam.zoom + w / 2
  const sy = (y: number) => (y - cam.cy) * cam.zoom + h / 2

  let topD = ''
  for (const v of tx.major) topD += `M${crisp(sx(v))} ${RULER_T - 1}v${-MAJOR_PX}`
  for (const v of tx.minor) topD += `M${crisp(sx(v))} ${RULER_T - 1}v${-MINOR_PX}`
  let leftD = ''
  for (const v of ty.major) leftD += `M${RULER_L - 1} ${crisp(sy(v))}h${-MAJOR_PX}`
  for (const v of ty.minor) leftD += `M${RULER_L - 1} ${crisp(sy(v))}h${-MINOR_PX}`
  const topLabels = tx.major.filter((v) => sx(v) > RULER_L + 4 && sx(v) < w - 8)
  const leftLabels = ty.major.filter((v) => sy(v) > RULER_T + 8 && sy(v) < h - 4)

  return (
    <>
      <svg data-testid="ruler-top" width={w} height={RULER_T} aria-hidden="true" style={LAYER}>
        <rect x={0} y={0} width={w} height={RULER_T} fill={BG} />
        <rect x={0} y={RULER_T - 1} width={w} height={1} fill={LINE} />
        <path d={topD} stroke={TICK} strokeWidth={1} />
        <g style={mono} fontSize={10} fill={LABEL}>
          {topLabels.map((v) => <text key={v} x={sx(v) + 3} y={10}>{fmtMm(v, tx.step)}</text>)}
        </g>
        {cursor && <path data-testid="ruler-top-mark" d={`M${crisp(cursor.sx)} 0v${RULER_T - 1}`} stroke={MARK} strokeWidth={1.5} />}
      </svg>
      <svg data-testid="ruler-left" width={RULER_L} height={h} aria-hidden="true" style={LAYER}>
        <rect x={0} y={0} width={RULER_L} height={h} fill={BG} />
        <rect x={RULER_L - 1} y={0} width={1} height={h} fill={LINE} />
        <path d={leftD} stroke={TICK} strokeWidth={1} />
        <g style={mono} fontSize={9} fill={LABEL}>
          {leftLabels.map((v) => <text key={v} x={23} y={sy(v) + 3.2} textAnchor="end">{fmtMm(v, ty.step)}</text>)}
        </g>
        {cursor && <path data-testid="ruler-left-mark" d={`M0 ${crisp(cursor.sy)}h${RULER_L - 1}`} stroke={MARK} strokeWidth={1.5} />}
      </svg>
      <div aria-hidden="true" style={{
        position: 'absolute', left: 0, top: 0, width: RULER_L, height: RULER_T, boxSizing: 'border-box',
        borderRight: `1px solid ${LINE}`, borderBottom: `1px solid ${LINE}`, background: BG, color: TICK,
        font: '10px var(--font-mono)', display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none',
      }}>mm</div>
    </>
  )
}

/** Full-view crosshair through the cursor. */
export function Crosshair({ sx, sy, w, h }: { sx: number; sy: number; w: number; h: number }) {
  return (
    <svg width={w} height={h} aria-hidden="true" style={{ position: 'absolute', inset: 0, display: 'block', pointerEvents: 'none' }}>
      <path d={`M0 ${crisp(sy)}H${w}M${crisp(sx)} 0V${h}`} stroke="#FFFFFF" strokeOpacity={0.38} strokeWidth={1} />
    </svg>
  )
}
