import type { Footprint, LayerGeometry, Ring, Via } from '../engine/types'
import type { Box } from './camera'
import { inCopper, pourRings } from './pours'

export type Hit =
  | { kind: 'track'; net: string; layer: string; index: number }
  | { kind: 'via'; net: string; index: number }
  | { kind: 'pad'; ref: string; number: string; net: string; layer: string }
  | { kind: 'zone'; id: string; net: string; layer: string }
  | { kind: 'part'; ref: string }

type Pt = [number, number]
const CELL = 2 // mm
const OFF = 1 << 20
const KEY = 1 << 21

/** Stackup position of a KiCad copper layer name: F.Cu first, In<n>.Cu by n, B.Cu last; null if unknown. */
function layerRank(name: string): number | null {
  if (name === 'F.Cu') return 0
  if (name === 'B.Cu') return 1e9
  const m = /^In(\d+)\.Cu$/.exec(name)
  return m ? Number(m[1]) : null
}

/** A via is on its two end layers and every layer between them in stackup order. */
export function viaSpans(ends: readonly [string, string], layer: string): boolean {
  if (ends[0] === layer || ends[1] === layer) return true
  const a = layerRank(ends[0])
  const b = layerRank(ends[1])
  const r = layerRank(layer)
  if (a === null || b === null || r === null) return false
  return r >= Math.min(a, b) && r <= Math.max(a, b)
}

class Grid<T> {
  private cells = new Map<number, T[]>()
  private static c = (v: number) => Math.floor(v / CELL) + OFF
  add(item: T, x0: number, y0: number, x1: number, y1: number): void {
    for (let i = Grid.c(x0); i <= Grid.c(x1); i++) {
      for (let j = Grid.c(y0); j <= Grid.c(y1); j++) {
        const k = i * KEY + j
        const a = this.cells.get(k)
        if (a) a.push(item)
        else this.cells.set(k, [item])
      }
    }
  }
  query(x0: number, y0: number, x1: number, y1: number, fn: (t: T) => void): void {
    for (let i = Grid.c(x0); i <= Grid.c(x1); i++) {
      for (let j = Grid.c(y0); j <= Grid.c(y1); j++) this.cells.get(i * KEY + j)?.forEach(fn)
    }
  }
}

/** The point of segment a-b closest to (px, py). */
function closestOnSeg(px: number, py: number, a: Pt, b: Pt): Pt {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const l2 = dx * dx + dy * dy
  const t = l2 === 0 ? 0 : Math.max(0, Math.min(1, ((px - a[0]) * dx + (py - a[1]) * dy) / l2))
  return [a[0] + t * dx, a[1] + t * dy]
}

/** Even-odd crossing test over any number of rings: a ring nested in another is a hole. */
function insideEvenOdd(rings: Pt[][], x: number, y: number): boolean {
  let inside = false
  for (const r of rings) {
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const [xi, yi] = r[i]
      const [xj, yj] = r[j]
      if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
    }
  }
  return inside
}

function bboxOf(rings: Pt[][]): Box {
  const b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity }
  for (const r of rings) {
    for (const [x, y] of r) {
      if (x < b.x0) b.x0 = x
      if (x > b.x1) b.x1 = x
      if (y < b.y0) b.y0 = y
      if (y > b.y1) b.y1 = y
    }
  }
  return b
}

const grow = (b: Box, o: Box): Box => ({
  x0: Math.min(b.x0, o.x0), y0: Math.min(b.y0, o.y0), x1: Math.max(b.x1, o.x1), y1: Math.max(b.y1, o.y1),
})

type Seg = { a: Pt; b: Pt; hw: number; net: string; index: number }
type PadItem = { ref: string; number: string; net: string; poly: Pt[]; box: Box }
type ZoneItem = { id: string; net: string; rings: Pt[][]; box: Box }
type ViaItem = { v: Via; index: number }
/** How far from a point in a teardrop its track is looked for (KiCad's teardrops are at most 2 mm wide by default). */
const TEARDROP_REACH_MM = 2
type LayerIndex = { teardrops: Grid<ZoneItem>; segs: Grid<Seg>; pads: Grid<PadItem>; zones: Grid<ZoneItem>; zoneList: ZoneItem[] }

export type HitOptions = {
  /** Footprint layers whose parts are hittable. Default: `[layer]` on F.Cu/B.Cu, none on inner layers. */
  partSides?: string[]
  /**
   * Layers drawn above `layer` (traces over the heatmap, R35), front to back. Hits follow the draw order: vias (on
   * `layer` or on any of these), then these layers' tracks and pads, then `layer`'s own copper, parts and zones. Their
   * pours (zone fills and the tracks and pads joined to them) are not drawn above, so they are not hit.
   */
  above?: string[]
  /** Nets the view does not draw (Isolate hides the others): none of their copper, vias or zones is hit (I9). */
  hidden?: (net: string) => boolean
}

/**
 * Click-hit index over a board's per-layer geometry (uniform 2 mm bucket grid over bounding boxes).
 * Track hits carry the index into the layer's `tracks`; arcs follow after them (index = tracks.length + arc).
 * Vias come from the first layer that lists them (the engine sends every via on every layer) and are hit on
 * the layers they span in stackup order (F.Cu, In1.Cu..In<n>.Cu, B.Cu).
 */
export class HitIndex {
  private layers = new Map<string, LayerIndex>()
  private vias = new Grid<ViaItem>()
  private viaList: ViaItem[] = []
  private parts: { fp: Footprint; area: number }[] = []
  private nets = new Map<string, Box>()
  /** Per layer, the pour rings of each net (built on first use by a hit with `above`). */
  private pours = new Map<string, Map<string, Ring[]>>()

  constructor(private geom: Record<string, LayerGeometry>, footprints: Footprint[]) {
    const addNet = (net: string, b: Box) => this.nets.set(net, grow(this.nets.get(net) ?? b, b))
    let viasDone = false
    for (const [layer, g] of Object.entries(geom)) {
      const li: LayerIndex = { teardrops: new Grid(), segs: new Grid(), pads: new Grid(), zones: new Grid(), zoneList: [] }
      const addSeg = (a: Pt, b: Pt, w: number, net: string, index: number) => {
        const hw = w / 2
        const s: Seg = { a, b, hw, net, index }
        const x0 = Math.min(a[0], b[0]) - hw, x1 = Math.max(a[0], b[0]) + hw
        const y0 = Math.min(a[1], b[1]) - hw, y1 = Math.max(a[1], b[1]) + hw
        li.segs.add(s, x0, y0, x1, y1)
        addNet(net, { x0, y0, x1, y1 })
      }
      g.tracks.forEach((t, i) => addSeg(t.start, t.end, t.width, t.net, i))
      g.arcs.forEach((a, i) => {
        for (let k = 1; k < a.points.length; k++) addSeg(a.points[k - 1], a.points[k], a.width, a.net, g.tracks.length + i)
      })
      for (const p of g.pads) {
        const box = bboxOf([p.poly])
        li.pads.add({ ...p, box }, box.x0, box.y0, box.x1, box.y1)
        addNet(p.net, box)
      }
      g.zones.forEach((z, i) => {
        const box = bboxOf(z.rings)
        const item: ZoneItem = { id: `${layer}#${i}`, net: z.net, rings: z.rings, box }
        li.zoneList.push(item)
        li.zones.add(item, box.x0, box.y0, box.x1, box.y1)
        addNet(z.net, box)
      })
      for (const z of g.teardrops ?? []) {
        for (const r of z.rings) { // one item per teardrop: together they reach across the board
          const box = bboxOf([r])
          li.teardrops.add({ id: '', net: z.net, rings: [r], box }, box.x0, box.y0, box.x1, box.y1)
        }
      }
      for (const [net, rings] of Object.entries(g.nets)) {
        for (const r of rings) addNet(net, bboxOf([r.outer]))
      }
      if (!viasDone && g.vias.length) {
        viasDone = true
        g.vias.forEach((v, index) => {
          const item = { v, index }
          const r = v.d / 2
          this.viaList.push(item)
          this.vias.add(item, v.at[0] - r, v.at[1] - r, v.at[0] + r, v.at[1] + r)
          addNet(v.net, { x0: v.at[0] - r, y0: v.at[1] - r, x1: v.at[0] + r, y1: v.at[1] + r })
        })
      }
      this.layers.set(layer, li)
    }
    for (const fp of footprints) {
      const [x0, y0, x1, y1] = fp.bbox_mm
      this.parts.push({ fp, area: (x1 - x0) * (y1 - y0) })
    }
  }

  /** What is on top at (x, y) with `layer` active: via, track (within `tolMm`), pad, part, zone; see HitOptions. */
  hit(layer: string, x: number, y: number, tolMm: number, opts?: HitOptions): Hit | null {
    const li = this.layers.get(layer)
    if (!li) return null
    const t = Math.max(0, tolMm)
    const above = (opts?.above ?? []).filter((l) => l !== layer && this.layers.has(l))
    const hidden = opts?.hidden ?? (() => false)

    let via: Hit | null = null
    let best = Infinity
    this.vias.query(x - t, y - t, x + t, y + t, ({ v, index }) => {
      if (hidden(v.net) || (!viaSpans(v.layers, layer) && !above.some((l) => viaSpans(v.layers, l)))) return
      const d = Math.hypot(x - v.at[0], y - v.at[1]) - v.d / 2
      if (d <= t && d < best) { best = d; via = { kind: 'via', net: v.net, index } }
    })
    if (via) return via

    for (const l of above) {
      const h = this.copperHit(l, x, y, t, true, hidden)
      if (h) return h
    }
    const own = this.copperHit(layer, x, y, t, false, hidden)
    if (own) return own

    const sides = opts?.partSides ?? (layer === 'F.Cu' || layer === 'B.Cu' ? [layer] : [])
    if (sides.length) {
      let part: { ref: string; area: number } | null = null
      for (const { fp, area } of this.parts) {
        if (!sides.includes(fp.layer)) continue
        const [x0, y0, x1, y1] = fp.bbox_mm
        if (x >= x0 && x <= x1 && y >= y0 && y <= y1 && (!part || area < part.area)) part = { ref: fp.ref, area }
      }
      if (part) return { kind: 'part', ref: part.ref }
    }

    let zone: ZoneItem | null = null
    li.zones.query(x, y, x, y, (z) => {
      if (!hidden(z.net) && x >= z.box.x0 && x <= z.box.x1 && y >= z.box.y0 && y <= z.box.y1 && insideEvenOdd(z.rings, x, y)) {
        if (!zone || z.id < zone.id) zone = z
      }
    })
    if (zone) {
      const z: ZoneItem = zone
      return { kind: 'zone', id: z.id, net: z.net, layer }
    }
    return null
  }

  /**
   * The nearest track within `t`, else the pad under (x, y), on `layer`; `noPours`: skip copper that is part of a pour;
   * `hidden` nets are skipped.
   */
  private copperHit(layer: string, x: number, y: number, t: number, noPours: boolean, hidden: (net: string) => boolean): Hit | null {
    const li = this.layers.get(layer)!
    let track: Hit | null = null
    let best = Infinity
    li.segs.query(x - t, y - t, x + t, y + t, (s) => {
      const c = closestOnSeg(x, y, s.a, s.b)
      const d = Math.hypot(x - c[0], y - c[1]) - s.hw
      if (d <= t && d < best && !hidden(s.net) && !(noPours && this.inPour(layer, s.net, c[0], c[1]))) {
        best = d
        track = { kind: 'track', net: s.net, layer, index: s.index }
      }
    })
    if (track) return track
    const end = this.teardropHit(layer, x, y, noPours, hidden)
    if (end) return end

    let pad: Hit | null = null
    li.pads.query(x, y, x, y, (p) => {
      if (!pad && !hidden(p.net) && x >= p.box.x0 && x <= p.box.x1 && y >= p.box.y0 && y <= p.box.y1 && insideEvenOdd([p.poly], x, y)
        && !(noPours && this.inPour(layer, p.net, x, y))) {
        pad = { kind: 'pad', ref: p.ref, number: p.number, net: p.net, layer }
      }
    })
    return pad
  }

  /** A teardrop is the widened end of a track: a hit on it is a hit on the nearest track of its net. */
  private teardropHit(layer: string, x: number, y: number, noPours: boolean, hidden: (net: string) => boolean): Hit | null {
    const li = this.layers.get(layer)!
    let net: string | null = null
    li.teardrops.query(x, y, x, y, (z) => {
      if (net === null && !hidden(z.net) && x >= z.box.x0 && x <= z.box.x1 && y >= z.box.y0 && y <= z.box.y1
        && z.rings.some((r) => insideEvenOdd([r], x, y)) && !(noPours && this.inPour(layer, z.net, x, y))) net = z.net
    })
    if (net === null) return null
    let track: Hit | null = null
    let best = Infinity
    li.segs.query(x - TEARDROP_REACH_MM, y - TEARDROP_REACH_MM, x + TEARDROP_REACH_MM, y + TEARDROP_REACH_MM, (s) => {
      if (s.net !== net) return
      const c = closestOnSeg(x, y, s.a, s.b)
      const d = Math.hypot(x - c[0], y - c[1])
      if (d < best) { best = d; track = { kind: 'track', net: s.net, layer, index: s.index } }
    })
    return track
  }

  /** (x, y) lies in a pour of `net` on `layer`. */
  private inPour(layer: string, net: string, x: number, y: number): boolean {
    let byNet = this.pours.get(layer)
    if (!byNet) {
      byNet = new Map()
      const g = this.geom[layer]
      const pours = pourRings(g)
      for (const [n, rings] of Object.entries(g.nets)) {
        const p = pours.size ? rings.filter((r) => pours.has(r)) : []
        if (p.length) byNet.set(n, p)
      }
      this.pours.set(layer, byNet)
    }
    return (byNet.get(net) ?? []).some((r) => inCopper(r, x, y))
  }

  /** Bounding box of everything on `net` (copper, tracks, pads, zones, vias), or null. */
  netBox(net: string): Box | null {
    return this.nets.get(net) ?? null
  }

  /** Bounding box of zone `"<layer>#<index>"`, or null. */
  zoneBox(id: string): Box | null {
    const k = id.lastIndexOf('#')
    if (k < 0) return null
    const z = this.layers.get(id.slice(0, k))?.zoneList[Number(id.slice(k + 1))]
    return z ? { ...z.box } : null
  }
}

const memo = new WeakMap<object, HitIndex>()

/** One index per loaded board: memoised on the identity of the geometry object. */
export function hitIndexFor(geom: Record<string, LayerGeometry>, footprints: Footprint[]): HitIndex {
  let idx = memo.get(geom)
  if (!idx) {
    idx = new HitIndex(geom, footprints)
    memo.set(geom, idx)
  }
  return idx
}
