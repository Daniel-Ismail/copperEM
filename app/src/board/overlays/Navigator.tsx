import { useEffect, useMemo, useRef } from 'react'
import type { GridInfo, Ring } from '../../engine/types'
import { screenToWorld, type Box, type Camera } from '../camera'
import { RULER_L, type Area } from '../view'

const NAV_W = 156
const MARGIN_MM = 2
/** At most this many copper rings (the largest by area) are drawn into the thumbnail; the rest are below a pixel. */
export const NAV_RING_CAP = 4000
export type NavHeat = { grid: GridInfo; t: Float32Array; lut: Uint8Array; opacity: number }

function outerArea(r: Ring): number {
  const o = r.outer
  let a = 0
  for (let i = 0, j = o.length - 1; i < o.length; j = i++) a += o[j][0] * o[i][1] - o[i][0] * o[j][1]
  return Math.abs(a) / 2
}

/** The `cap` largest rings by outline area (all of them when there are no more than `cap`). */
export function largestRings(rings: Ring[], cap = NAV_RING_CAP): Ring[] {
  if (rings.length <= cap) return rings
  const areas = rings.map(outerArea)
  const idx = Array.from(rings.keys()).sort((a, b) => areas[b] - areas[a])
  return idx.slice(0, cap).map((i) => rings[i])
}

/** The heatmap as a small canvas, one pixel per cell (NaN cells transparent). */
function heatImage(heat: NavHeat): HTMLCanvasElement | null {
  const { grid: g, t, lut } = heat
  if (typeof ImageData === 'undefined') return null
  const img = new ImageData(g.nx, g.ny)
  const px = img.data
  for (let i = 0; i < t.length && i < g.nx * g.ny; i++) {
    const v = t[i]
    if (Number.isNaN(v)) continue
    const k = Math.round(Math.max(0, Math.min(1, v)) * 255) * 4
    px[i * 4] = lut[k]; px[i * 4 + 1] = lut[k + 1]; px[i * 4 + 2] = lut[k + 2]; px[i * 4 + 3] = 255
  }
  const off = document.createElement('canvas')
  off.width = g.nx; off.height = g.ny
  off.getContext('2d')?.putImageData(img, 0, 0)
  return off
}

/**
 * Mini-map at the bottom left (mockup): board thumbnail with the active layer and heatmap, viewport rectangle; click
 * recentres. The thumbnail canvas is drawn once per change of geometry, heat or layer visibility (at most NAV_RING_CAP
 * rings); a camera move only moves the SVG viewport rectangle over it.
 */
export function Navigator({ box, outline, rings, colour, visible = true, heat, cam, w, h, area, onCentre }: {
  box: Box
  outline: [number, number][]
  rings: Ring[]
  colour: string
  /** false when the active layer is hidden: the thumbnail shows no copper */
  visible?: boolean
  heat: NavHeat | null
  cam: Camera
  w: number
  h: number
  area: Area
  onCentre: (x: number, y: number) => void
}) {
  const nb = { x0: box.x0 - MARGIN_MM, y0: box.y0 - MARGIN_MM, x1: box.x1 + MARGIN_MM, y1: box.y1 + MARGIN_MM }
  const bw = nb.x1 - nb.x0, bh = nb.y1 - nb.y0
  const H = Math.round(Math.min(110, Math.max(30, (NAV_W * bh) / bw)))
  const s = Math.min(NAV_W / bw, H / bh)
  const ox = (NAV_W - bw * s) / 2, oy = (H - bh * s) / 2
  const nx = (x: number) => ox + (x - nb.x0) * s
  const ny = (y: number) => oy + (y - nb.y0) * s

  const canvas = useRef<HTMLCanvasElement>(null)
  const shown = useMemo(() => largestRings(rings), [rings])
  const heatImg = useMemo(() => (heat ? heatImage(heat) : null), [heat])
  useEffect(() => {
    const c = canvas.current
    const ctx = c?.getContext('2d')
    if (!c || !ctx) return
    const dpr = window.devicePixelRatio || 1
    c.width = Math.round(NAV_W * dpr)
    c.height = Math.round(H * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, NAV_W, H)
    const ring = (r: [number, number][]) => r.forEach(([x, y], i) => (i ? ctx.lineTo(nx(x), ny(y)) : ctx.moveTo(nx(x), ny(y))))
    if (outline.length > 2) {
      ctx.beginPath(); ring(outline); ctx.closePath()
      ctx.fillStyle = '#03182E'; ctx.fill()
    }
    if (visible) {
      ctx.beginPath()
      for (const r of shown) { ring(r.outer); ctx.closePath(); for (const hole of r.holes) { ring(hole); ctx.closePath() } }
      ctx.globalAlpha = 0.35; ctx.fillStyle = colour; ctx.fill('evenodd'); ctx.globalAlpha = 1
    }
    if (heat && heatImg) {
      const g = heat.grid
      ctx.globalAlpha = heat.opacity
      ctx.drawImage(heatImg, nx(g.x0_mm), ny(g.y0_mm), g.nx * g.h_mm * s, g.ny * g.h_mm * s)
      ctx.globalAlpha = 1
    }
    if (outline.length > 2) {
      ctx.beginPath(); ring(outline); ctx.closePath()
      ctx.strokeStyle = '#6A717B'; ctx.lineWidth = 1; ctx.stroke()
    }
    // nx / ny depend only on `box` and H: the thumbnail redraws on new data, not on camera moves.
  }, [box, H, outline, shown, colour, visible, heat, heatImg])

  const [vx0, vy0] = screenToWorld(cam, w, h, area.x, area.y)
  const [vx1, vy1] = screenToWorld(cam, w, h, area.x + area.w, area.y + area.h)
  const rx0 = Math.max(0, nx(vx0)), ry0 = Math.max(0, ny(vy0))
  const rx1 = Math.min(NAV_W, nx(vx1)), ry1 = Math.min(H, ny(vy1))

  return (
    <div data-ui style={{
      position: 'absolute', left: RULER_L + 10, bottom: 10, padding: 4, lineHeight: 0,
      background: 'rgba(27,29,33,.92)', border: '1px solid #2B2F36', borderRadius: 4,
    }}>
      <div style={{ position: 'relative', width: NAV_W, height: H }}>
        <canvas ref={canvas} style={{ position: 'absolute', inset: 0, width: NAV_W, height: H }} />
        <svg role="img" aria-label="Navigator. Click to move the view there." width={NAV_W} height={H}
          style={{ position: 'absolute', inset: 0, display: 'block', cursor: 'pointer' }}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect()
            onCentre(nb.x0 + (e.clientX - r.left - ox) / s, nb.y0 + (e.clientY - r.top - oy) / s)
          }}>
          {rx1 > rx0 && ry1 > ry0 && (
            <rect x={rx0} y={ry0} width={rx1 - rx0} height={ry1 - ry0} fill="#6CB6FF" fillOpacity={0.14} stroke="#6CB6FF" strokeWidth={1.5} />
          )}
        </svg>
      </div>
    </div>
  )
}
