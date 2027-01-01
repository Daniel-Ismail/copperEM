// 2-D canvas layer drawn over the WebGL copper: board edge, footprint silkscreen boxes with refdes, and the
// outlines of selected / hovered parts and pours. Line widths stay in CSS px at any zoom.
import type { Footprint, SiPiece } from '../engine/types'
import { SILKSCREEN } from '../theme/layers'
import { worldToScreen, type Box, type Camera } from './camera'
import { layoutRefdes, MAX_LABEL_PX, type LabelPart } from './labels'
import { drawSi, type SiScene } from './siDraw'
import { fpBox } from './view'

const EDGE = '#D0D2CD' // KiCad default theme Edge.Cuts
const HOVER = '#6CB6FF'
const MIN_BOX_PX = 3
/** Refdes size in CSS px per px/mm of zoom (a world-size label), capped at MAX_LABEL_PX. */
const LABEL_PX_PER_ZOOM = 1.35
const LABEL_FONT = 'Inter, system-ui, sans-serif'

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
  /** refs of the selected and hovered parts: their labels win any overlap */
  priorityRefs: string[]
  selZones: [number, number][][][]
  hoverBox: Box | null
  hoverRings: [number, number][][] | null
  /** the signal integrity colouring, drawn over the copper and under the silkscreen */
  si?: { scene: SiScene; layers: string[]; visible: Record<string, boolean>; active: string; pick: SiPiece | null } | null
}


/**
 * A zone outline as open paths without its fracture slits: KiCad fills turn holes into notches joined to the edge by
 * zero-width slits, which would stroke as lines from the edge to every hole. A slit is a pair of opposite edges whose
 * ends coincide within `eps` mm; edges shorter than `eps` are dropped. A ring without slits is one closed path.
 */
export function withoutSlits(ring: [number, number][], eps = 1e-3): [number, number][][] {
  const n = ring.length
  if (n < 2) return []
  const cell = (v: number) => Math.round(v / eps)
  const starts = new Map<string, number[]>()
  ring.forEach((p, i) => {
    const k = `${cell(p[0])},${cell(p[1])}`
    const l = starts.get(k)
    if (l) l.push(i); else starts.set(k, [i])
  })
  const near = (a: [number, number], b: [number, number]) => Math.abs(a[0] - b[0]) < eps && Math.abs(a[1] - b[1]) < eps
  const slit = new Uint8Array(n)
  for (let i = 0; i < n; i++) {
    const a = ring[i], b = ring[(i + 1) % n]
    if (slit[i] || near(a, b)) continue
    search: for (let dx = -1; dx <= 1; dx++) {
      for (let dy = -1; dy <= 1; dy++) {
        for (const j of starts.get(`${cell(b[0]) + dx},${cell(b[1]) + dy}`) ?? []) {
          if (j !== i && near(ring[j], b) && near(ring[(j + 1) % n], a)) { slit[i] = slit[j] = 1; break search }
        }
      }
    }
  }
  const first = slit.indexOf(1)
  if (first < 0) return [[...ring, ring[0]]]
  const paths: [number, number][][] = []
  let cur: [number, number][] | null = null
  for (let k = 1; k <= n; k++) {
    const i = (first + k) % n
    if (slit[i]) { if (cur && cur.length > 1) paths.push(cur); cur = null; continue }
    const a = ring[i], b = ring[(i + 1) % n]
    cur ??= [a]
    if (!near(a, b)) cur.push(b)
  }
  if (cur && cur.length > 1) paths.push(cur)
  return paths
}

const slitFree = new WeakMap<[number, number][], [number, number][][]>()
const zonePaths = (r: [number, number][]) => {
  let p = slitFree.get(r)
  if (!p) { p = withoutSlits(r); slitFree.set(r, p) }
  return p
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
  const zone = (r: [number, number][]) => {
    for (const p of zonePaths(r)) p.forEach(([x, y], i) => { const [sx, sy] = S(x, y); if (i) ctx.lineTo(sx, sy); else ctx.moveTo(sx, sy) })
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

  if (d.si) drawSi(ctx, d.si.scene, { cam, w, h, ...d.si })

  if (d.outline.length > 2) {
    ctx.beginPath(); ring(d.outline)
    ctx.strokeStyle = EDGE; ctx.lineWidth = 1.2; ctx.stroke()
  }

  if (d.silk) {
    ctx.strokeStyle = SILKSCREEN
    ctx.lineWidth = 1
    const parts: LabelPart[] = []
    const back = new Set<string>()
    const prio = new Set(d.priorityRefs)
    for (const f of d.footprints) {
      const r = rect(fpBox(f))
      if (r.x > w || r.y > h || r.x + r.w < 0 || r.y + r.h < 0 || (r.w < MIN_BOX_PX && r.h < MIN_BOX_PX)) continue
      ctx.globalAlpha = (f.layer === 'B.Cu' ? 0.35 : 0.75) * (d.dim ? 0.45 : 1)
      ctx.strokeRect(Math.round(r.x) + 0.5, Math.round(r.y) + 0.5, Math.round(r.w), Math.round(r.h))
      parts.push({ ref: f.ref, ...r, priority: prio.has(f.ref) })
      if (f.layer === 'B.Cu') back.add(f.ref)
    }
    // Refdes: never overlapping, never wider than a small part, hidden below 7 px; a dark halo keeps them readable on
    // any heat colour.
    const fs = Math.min(MAX_LABEL_PX, LABEL_PX_PER_ZOOM * cam.zoom)
    ctx.font = `600 ${fs}px ${LABEL_FONT}`
    const labels = layoutRefdes(parts, fs, (text, px) => (ctx.measureText(text).width * px) / fs)
    ctx.textBaseline = 'alphabetic'
    ctx.fillStyle = SILKSCREEN
    ctx.strokeStyle = 'rgba(0,0,0,.72)'
    for (const l of labels) {
      ctx.font = `600 ${l.font.toFixed(2)}px ${LABEL_FONT}`
      ctx.lineWidth = Math.max(2, l.font * 0.3)
      ctx.globalAlpha = (back.has(l.text) ? 0.55 : 1) * (d.dim && !l.priority ? 0.45 : 1)
      ctx.strokeText(l.text, l.x, l.baseline)
      ctx.fillText(l.text, l.x, l.baseline)
    }
    ctx.globalAlpha = 1
  }

  for (const z of d.selZones) halo(() => z.forEach(zone), '#FFFFFF', 1.8)
  for (const b of d.selParts) {
    const r = rect(b)
    ctx.fillStyle = 'rgba(255,255,255,.07)'; ctx.fillRect(r.x, r.y, r.w, r.h)
    halo(() => ctx.rect(r.x, r.y, r.w, r.h), '#FFFFFF', 1.8)
  }
  if (d.hoverRings) halo(() => d.hoverRings!.forEach(zone), HOVER, 1.3, [5, 3])
  if (d.hoverBox) { const r = rect(d.hoverBox); halo(() => ctx.rect(r.x, r.y, r.w, r.h), HOVER, 1.3, [5, 3]) }
}
