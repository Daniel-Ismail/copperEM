// The signal integrity colouring of the board view: which colour each piece of a trace gets, and drawing them.
import type { SiPiece, SiResult, SiSpec } from '../engine/types'
import { BROKEN, P, PAD, pieceZ, targetsByNet, type SiColour, type SiPick } from '../store/si'
import { worldToScreen, type Camera } from './camera'

/** Colour-blind safe: blue below, orange above, a light neutral inside the limits. */
export const SI_LOW = '#4C8DFF', SI_IN = '#C9D3DC', SI_HIGH = '#FF8A3D', SI_BROKEN = '#FF4FD8', SI_NONE = '#6A717B'
const BINS = 16
const MIN_PX = 1.6

/** Consecutive pieces of one net, layer, width and colour as one line. */
export interface SiLine { layer: string; width: number; colour: string; pts: [number, number][] }
export interface SiLegend {
  title: string
  /** a colour bar from `lo` to `hi`, or named colours */
  bar?: { lo: number; hi: number; unit: string }
  keys: { colour: string; label: string }[]
}
export interface SiScene { lines: SiLine[]; legend: SiLegend }

const hex = (lut: Uint8Array, t: number) => {
  const i = Math.round(Math.max(0, Math.min(1, t)) * 255) * 4
  return `#${[lut[i], lut[i + 1], lut[i + 2]].map((v) => v.toString(16).padStart(2, '0')).join('')}`
}
/** The colour map without its darkest ends, which do not read on the dark board. */
export function traceLut(lut: Uint8Array): Uint8Array {
  const out = new Uint8Array(lut.length)
  for (let i = 0; i < 256; i++) out.set(lut.subarray(Math.round(28 + (i / 255) * 200) * 4, Math.round(28 + (i / 255) * 200) * 4 + 4), i * 4)
  return out
}
/** Rounded to a bin, so that neighbours of nearly the same value draw as one line. */
const bin = (t: number) => (Math.min(BINS - 1, Math.floor(Math.max(0, Math.min(1, t)) * BINS)) + 0.5) / BINS

/** [lo, hi] holding all but the outer 2 % of `v` by weight, so one odd stub does not flatten the scale. */
function span(v: { x: number; w: number }[]): [number, number] {
  if (!v.length) return [0, 1]
  const s = [...v].sort((a, b) => a.x - b.x), all = s.reduce((n, e) => n + e.w, 0)
  let sum = 0, lo = s[0].x, hi = s[s.length - 1].x
  for (const e of s) { sum += e.w; if (sum >= 0.02 * all) { lo = e.x; break } }
  sum = 0
  for (let i = s.length - 1; i >= 0; i--) { sum += s[i].w; if (sum >= 0.02 * all) { hi = s[i].x; break } }
  return hi - lo > 1e-6 * Math.abs(hi) ? [lo, hi] : [lo - 0.5, hi + 0.5]
}

const len = (p: SiPiece) => Math.hypot(p[P.x1] - p[P.x0], p[P.y1] - p[P.y0])

/** Every trace of the result coloured by `by`; `spec` is the settings it was solved with. */
export function siScene(r: SiResult, spec: SiSpec | undefined, by: SiColour, lut: Uint8Array): SiScene {
  const targets = targetsByNet(spec)
  const delays = new Map<string, number>()
  if (by === 'delay') for (const c of r.checks) if (c.delay_ps !== null) for (const n of c.nets) delays.set(n, c.delay_ps)
  if (by === 'delay') for (const c of r.checks) for (const row of c.rows) if (row.delay_ps !== null) for (const n of row.nets) delays.set(n, row.delay_ps)
  const values = by === 'z' ? r.nets.flatMap((n) => n.pieces.flatMap((p) => { const z = pieceZ(p, targets.get(n.net)); return z === null ? [] : [{ x: z, w: len(p) }] }))
    : by === 'delay' ? [...delays.values()].map((x) => ({ x, w: 1 })) : []
  const [lo, hi] = span(values)
  let broken = false, none = false
  const colour = (net: string, p: SiPiece): string => {
    if (p[P.flags] & BROKEN) { broken = true; return SI_BROKEN }
    if (by === 'delay') {
      const d = delays.get(net)
      if (d === undefined) { none = true; return SI_NONE }
      return hex(lut, bin((d - lo) / (hi - lo)))
    }
    const t = targets.get(net), z = pieceZ(p, t)
    if (z === null || (by === 'target' && !t)) { none = true; return SI_NONE }
    if (by === 'z') return hex(lut, bin((z - lo) / (hi - lo)))
    const off = z / t!.ohm - 1, tol = t!.tol_pct / 100 + 1e-9
    return off < -tol ? SI_LOW : off > tol ? SI_HIGH : SI_IN
  }
  const lines: SiLine[] = []
  for (const n of r.nets) {
    let cur: SiLine | null = null
    for (const p of n.pieces) {
      const c = colour(n.net, p), layer = r.layers[p[P.layer]], last = cur?.pts[cur.pts.length - 1]
      if (cur && last && cur.colour === c && cur.layer === layer && cur.width === p[P.width] && last[0] === p[P.x0] && last[1] === p[P.y0]) cur.pts.push([p[P.x1], p[P.y1]])
      else lines.push(cur = { layer, width: p[P.width], colour: c, pts: [[p[P.x0], p[P.y0]], [p[P.x1], p[P.y1]]] })
    }
  }
  const keys = [
    ...(by === 'target' ? [{ colour: SI_HIGH, label: 'above the limit' }, { colour: SI_IN, label: 'within tolerance' }, { colour: SI_LOW, label: 'below the limit' }] : []),
    ...(broken ? [{ colour: SI_BROKEN, label: 'no plane beside it' }] : []),
    ...(none ? [{ colour: SI_NONE, label: by === 'target' ? 'no target, or in a pad' : by === 'z' ? 'in a pad' : 'no path found' }] : []),
  ]
  return {
    lines,
    legend: by === 'target' ? { title: 'Against the target', keys }
      : by === 'z' ? { title: 'Impedance', bar: { lo, hi, unit: 'Ω' }, keys } : { title: 'Delay, pin to pin', bar: { lo, hi, unit: 'ps' }, keys },
  }
}

/** Draws the scene over the copper: the layers shown, back to front, the active one last and full. */
export function drawSi(ctx: CanvasRenderingContext2D, scene: SiScene, o: {
  cam: Camera; w: number; h: number; layers: string[]; visible: Record<string, boolean>; active: string; pick: SiPiece | null
}): void {
  const S = (p: [number, number]) => worldToScreen(o.cam, o.w, o.h, p[0], p[1])
  ctx.save()
  ctx.fillStyle = 'rgba(0,16,35,.5)' // the copper steps back, the coloured traces read
  ctx.fillRect(0, 0, o.w, o.h)
  ctx.lineJoin = ctx.lineCap = 'round'
  const order = [...o.layers].reverse().filter((l) => l !== o.active && o.visible[l] !== false)
  if (o.visible[o.active] !== false) order.push(o.active)
  for (const layer of order) {
    ctx.globalAlpha = layer === o.active ? 1 : 0.5
    for (const l of scene.lines) {
      if (l.layer !== layer) continue
      const pts = l.pts.map(S), px = Math.max(MIN_PX, l.width * o.cam.zoom)
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity
      for (const [x, y] of pts) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y) }
      if (x1 < -px || x0 > o.w + px || y1 < -px || y0 > o.h + px) continue
      ctx.beginPath()
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
      ctx.strokeStyle = l.colour
      ctx.lineWidth = px
      ctx.stroke()
    }
  }
  ctx.globalAlpha = 1
  if (o.pick) {
    // where the cross-section shown was cut: a line across the trace
    const p = o.pick, a = S([p[P.x0], p[P.y0]]), b = S([p[P.x1], p[P.y1]])
    const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, d = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1
    const r = Math.max(9, p[P.width] * o.cam.zoom * 1.5), nx = -(b[1] - a[1]) / d * r, ny = (b[0] - a[0]) / d * r
    for (const [c, w] of [['rgba(0,0,0,.8)', 5], ['#FFFFFF', 2]] as const) {
      ctx.beginPath(); ctx.moveTo(mx - nx, my - ny); ctx.lineTo(mx + nx, my + ny)
      ctx.strokeStyle = c; ctx.lineWidth = w; ctx.stroke()
    }
  }
  ctx.restore()
}

export const inPad = (p: SiPiece) => (p[P.flags] & PAD) !== 0
