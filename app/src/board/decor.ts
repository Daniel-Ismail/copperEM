// 2-D canvas layer drawn over the WebGL copper: board edge, footprint silkscreen boxes with refdes, and the
// outlines of selected / hovered parts and pours. Line widths stay in CSS px at any zoom.
import type { Footprint } from '../engine/types'
import { SILKSCREEN } from '../theme/layers'
import { worldToScreen, type Box, type Camera } from './camera'
import { fpBox } from './view'

const EDGE = '#D0D2CD' // KiCad default theme Edge.Cuts
const HOVER = '#6CB6FF'
const MIN_BOX_PX = 3
const MIN_LABEL_BOX_PX = 14

export type DecorInput = {
  cam: Camera
  w: number
  h: number
  dpr: number
  outline: [number, number][]
  footprints: Footprint[]
  silk: boolean
  /** something is selected and the rest is dimmed */
  dim: boolean
  selParts: Box[]
  selZones: [number, number][][][]
  hoverBox: Box | null
  hoverRings: [number, number][][] | null
}


export function drawDecor(ctx: CanvasRenderingContext2D, d: DecorInput): void {
  const { cam, w, h } = d
  const S = (x: number, y: number) => worldToScreen(cam, w, h, x, y)
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height)
  ctx.setTransform(d.dpr, 0, 0, d.dpr, 0, 0)
  ctx.lineJoin = 'round'

  const ring = (r: [number, number][]) => {
    r.forEach(([x, y], i) => { const [sx, sy] = S(x, y); if (i) ctx.lineTo(sx, sy); else ctx.moveTo(sx, sy) })
    ctx.closePath()
  }
  const rect = (b: Box) => {
    const [x0, y0] = S(b.x0, b.y0)
    const [x1, y1] = S(b.x1, b.y1)
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 }
  }
  const halo = (path: () => void, colour: string, width: number, dash: number[] = []) => {
    ctx.beginPath(); path()
    ctx.setLineDash([])
    ctx.strokeStyle = 'rgba(0,0,0,.7)'; ctx.lineWidth = width + 2.7; ctx.stroke()
    ctx.setLineDash(dash)
    ctx.strokeStyle = colour; ctx.lineWidth = width; ctx.stroke()
    ctx.setLineDash([])
  }

  if (d.outline.length > 2) {
    ctx.beginPath(); ring(d.outline)
    ctx.strokeStyle = EDGE; ctx.lineWidth = 1.2; ctx.stroke()
  }

  if (d.silk) {
    const fs = Math.max(8, Math.min(13, 1.35 * cam.zoom))
    ctx.font = `600 ${fs.toFixed(1)}px Inter, system-ui, sans-serif`
    ctx.textBaseline = 'alphabetic'
    ctx.strokeStyle = SILKSCREEN
    ctx.fillStyle = SILKSCREEN
    ctx.lineWidth = 1
    for (const f of d.footprints) {
      const r = rect(fpBox(f))
      if (r.x > w || r.y > h || r.x + r.w < 0 || r.y + r.h < 0 || (r.w < MIN_BOX_PX && r.h < MIN_BOX_PX)) continue
      ctx.globalAlpha = (f.layer === 'B.Cu' ? 0.35 : 0.75) * (d.dim ? 0.45 : 1)
      ctx.strokeRect(Math.round(r.x) + 0.5, Math.round(r.y) + 0.5, Math.round(r.w), Math.round(r.h))
      if (r.w >= MIN_LABEL_BOX_PX) {
        ctx.globalAlpha = (f.layer === 'B.Cu' ? 0.5 : 1) * (d.dim ? 0.45 : 1)
        ctx.fillText(f.ref, r.x + 1, r.y - 3)
      }
    }
    ctx.globalAlpha = 1
  }

  for (const z of d.selZones) halo(() => z.forEach(ring), '#FFFFFF', 1.8)
  for (const b of d.selParts) {
    const r = rect(b)
    ctx.fillStyle = 'rgba(255,255,255,.07)'; ctx.fillRect(r.x, r.y, r.w, r.h)
    halo(() => ctx.rect(r.x, r.y, r.w, r.h), '#FFFFFF', 1.8)
  }
  if (d.hoverRings) halo(() => d.hoverRings!.forEach(ring), HOVER, 1.3, [5, 3])
  if (d.hoverBox) { const r = rect(d.hoverBox); halo(() => ctx.rect(r.x, r.y, r.w, r.h), HOVER, 1.3, [5, 3]) }
}
