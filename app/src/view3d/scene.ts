// The focused 3D scene: a decoded `view3d.scene` payload to three.js objects. Pure (no renderer, no GPU), so the
// geometry, colours and counts are unit-testable; the 3D tab mounts `root` and raycasts `pickables`.
//
// World axes: x = board x (mm), y = -board y (KiCad's y points down), z = up = -depth x zScale (the payload's z values
// are depths below the top of F.Cu, positive down). Only z is exaggerated.
import earcut from 'earcut'
import * as THREE from 'three'
import { COLORMAPS, type ColormapName, type ScaleMode, type ScaleResult } from '../board/colormaps'
import { downsampleGrid } from '../board/heat'
import type { GndCombined, Scene3D, SceneNet } from '../engine/decode'
import type { MountRecord, Ring, SceneGrid, SceneVia, SceneViaSegment } from '../engine/types'
import type { View3dShow } from '../store/store'
import { layerColor } from '../theme/layers'
import { jScale, jTexels, LOOP_COLOURS, loopColor, NEUTRAL, THEME, viaColor } from './colors'
import { combinedReturnVias } from './labels'

export interface BuildOptions {
  /** the rail net; every other net in the scene is its reference (the return) */
  rail: string
  /** z exaggeration, 1..50 (`defaultZScale` when the store has none) */
  zScale: number
  show: View3dShow
  /** 'rail': the scene's own return J; 'all': `combinedJ` (decoded `dc.gnd_combined`) when given */
  returnMode: 'rail' | 'all'
  /** layers whose sheets are hidden */
  peeled: string[]
  /** top of the shared rail + return |J| scale, A/mm (`sceneJMax`) */
  jMax: number
  /** the least drawn copper thickness in world units at build time (the tab keeps it at about 2 px per frame instead: `applyMinThickness`) */
  minThickness?: number
  /** the DC result no longer matches the settings: currents in neutral grey, geometry kept */
  staleCurrents?: boolean
  combinedJ?: GndCombined | null
  colormap?: ColormapName
  /** the Board tab's scale mode for |J|; default 'percentile' (the nonlinear % legend) */
  scaleMode?: ScaleMode
  /** decap loop tube radius, mm */
  loopRadius?: number
}

export type JMap = { grid: SceneGrid; a_per_mm: Float32Array }
export type Pickable =
  | { kind: 'sheet'; object: THREE.Mesh; edges: THREE.LineSegments; layer: string; net: string; role: 'rail' | 'return'; j: JMap | null; coloured: boolean }
  | { kind: 'via'; object: THREE.InstancedMesh; instances: { via: SceneVia; segment: SceneViaSegment; pct: number | null }[] }
  | { kind: 'decap'; object: THREE.Mesh; ref: string; side: 'rail' | 'ret'; mount: MountRecord }

export interface BuiltScene {
  root: THREE.Group
  stats: { triangles: number; viaInstances: number; arrows: number; sheets: string[] }
  pickables: Pickable[]
  /** the shared |J| scale (legend ticks, `toT`); `null` when currents are not coloured */
  scale: ScaleResult | null
  /** which return the GND sheets show: 'all' when every return layer comes from the combined map (mode 'all' with a
   * map given), 'rail' when none does, 'mixed' when the combined grid lacks some layers (those show the rail's own) */
  returnSource: ReturnSource
  /** where the return vias' currents come from: 'all' (combined via currents, mode 'all') or 'rail' (this rail's own) */
  viaSource: 'rail' | 'all'
  dispose(): void
}

export type ReturnSource = 'rail' | 'all' | 'mixed'

export const SHEET_OPACITY = 0.8
/** Sheets without colour (not solved, Current off, stale): a faint fill under the layer-coloured outline, so they never
 * hide the coloured copper; coloured sheets also draw after them (`renderOrder`). */
export const UNCOLOURED_OPACITY = 0.14
const ORDER_UNCOLOURED = 0, ORDER_COLOURED = 1
const MAX_CELLS = 512

/** A board point (mm, depth positive down) in world space. */
export function toWorld(x: number, y: number, depthMm: number, zScale: number): THREE.Vector3 {
  return new THREE.Vector3(x, -y, -depthMm * zScale)
}

/** The z exaggeration that makes the stack about a quarter of the region's width, rounded, clamped to 1..50. */
export function defaultZScale(s: Scene3D): number {
  const [x0, y0, x1, y1] = s.region_mm
  const width = Math.max(x1 - x0, y1 - y0)
  const last = s.stackup.copper[s.stackup.copper.length - 1]
  const stack = last ? last.z_top_mm + last.thickness_mm : 0
  if (!(width > 0) || !(stack > 0)) return 1
  return Math.min(50, Math.max(1, Math.round(width / 4 / stack)))
}

/**
 * Cell range [lo, hi) of an axis of n cells widened to a whole number of k-cell blocks where the grid has the cells:
 * first past hi, then before lo (as the engine's view3d._whole_blocks, docs/rpc.md "J grid"). Short only when the grid
 * itself is narrower than the blocks.
 */
function wholeBlocks(lo: number, hi: number, n: number, k: number): [number, number] {
  const d = (k - ((hi - lo) % k)) % k
  const up = Math.min(d, n - hi)
  const down = Math.min(d - up, lo)
  return [lo - down, hi + up]
}

/**
 * The combined return of one layer cropped to the region's cells, widened to whole blocks and block-averaged to at
 * most 512 per axis; `undefined` when the combined grid has no such layer (the caller then shows the rail's own).
 */
function combinedFor(c: GndCombined, layer: string, region: Scene3D['region_mm']): JMap | null | undefined {
  const g = c.grid
  const li = g ? g.layers.indexOf(layer) : -1
  if (!g || li < 0 || !c.j[li]) return undefined
  const [rx0, ry0, rx1, ry1] = region
  let i0 = Math.max(0, Math.floor((rx0 - g.x0_mm) / g.h_mm + 1e-9)), i1 = Math.min(g.nx, Math.ceil((rx1 - g.x0_mm) / g.h_mm - 1e-9))
  let j0 = Math.max(0, Math.floor((ry0 - g.y0_mm) / g.h_mm + 1e-9)), j1 = Math.min(g.ny, Math.ceil((ry1 - g.y0_mm) / g.h_mm - 1e-9))
  if (i1 <= i0 || j1 <= j0) return null
  const k = Math.max(1, Math.ceil(Math.max(i1 - i0, j1 - j0) / MAX_CELLS))
  ;[i0, i1] = wholeBlocks(i0, i1, g.nx, k)
  ;[j0, j1] = wholeBlocks(j0, j1, g.ny, k)
  const nx = i1 - i0, ny = j1 - j0
  const src = c.j[li]
  let v: Float32Array = new Float32Array(nx * ny)
  for (let j = 0; j < ny; j++) v.set(src.subarray((j0 + j) * g.nx + i0, (j0 + j) * g.nx + i1), j * nx)
  if (k > 1) v = downsampleGrid(v, nx, ny, k)
  return {
    grid: { x0_mm: g.x0_mm + i0 * g.h_mm, y0_mm: g.y0_mm + j0 * g.h_mm, h_mm: g.h_mm * k, nx: Math.ceil(nx / k), ny: Math.ceil(ny / k) },
    a_per_mm: v,
  }
}

type SheetMap = { layer: string; net: string; role: 'rail' | 'return'; rings: Ring[]; j: JMap | null }
type Maps = { maps: SheetMap[]; source: ReturnSource; scales: Map<string, ScaleResult | null> }

// Scenes and combined maps are never changed once decoded, so their sheet maps (with the combined crop) and J scales
// are kept per (scene, combined map, rail) while both live: a rebuild for zScale, peel or a show toggle reuses them.
const NO_COMBINED = {}
const mapsCache = new WeakMap<Scene3D, WeakMap<object, Map<string, Maps>>>()

/** Every sheet's |J| as drawn: the rail's from the scene, the return's from the scene or the combined map. */
function sheetMaps(s: Scene3D, rail: string, combined: GndCombined | null | undefined): Maps {
  const c = combined?.grid ? combined : null
  let byComb = mapsCache.get(s)
  if (!byComb) mapsCache.set(s, (byComb = new WeakMap()))
  let byRail = byComb.get(c ?? NO_COMBINED)
  if (!byRail) byComb.set(c ?? NO_COMBINED, (byRail = new Map()))
  const hit = byRail.get(rail)
  if (hit) return hit
  let fromAll = 0, own = 0
  const maps = s.layers.flatMap(l => Object.entries(l.nets).map(([net, n]: [string, SceneNet]): SheetMap => {
    const role: 'rail' | 'return' = net === rail ? 'rail' : 'return'
    let j = n.j
    if (role === 'return' && c) {
      const cj = combinedFor(c, l.name, s.region_mm)
      if (cj === undefined) own++
      else { j = cj; fromAll++ }
    }
    return { layer: l.name, net, role, rings: n.rings, j }
  }))
  const source: ReturnSource = !c ? 'rail' : own === 0 ? 'all' : fromAll === 0 ? 'rail' : 'mixed'
  const out: Maps = { maps, source, scales: new Map() }
  byRail.set(rail, out)
  return out
}

/** The largest |J| (A/mm) of the rail and its return (the combined return when given) in the scene; 0 without any. */
export function sceneJMax(s: Scene3D, rail: string, combined?: GndCombined | null): number {
  let m = 0
  for (const { j } of sheetMaps(s, rail, combined).maps) {
    if (!j) continue
    for (const x of j.a_per_mm) if (x > m) m = x
  }
  return m
}

/** A straight-segment polyline for TubeGeometry: tubular segment k runs exactly along edge k (no cut corners). */
class Polyline3 extends THREE.Curve<THREE.Vector3> {
  constructor(private readonly pts: THREE.Vector3[]) { super() }
  private at(t: number): [number, number] {
    const n = this.pts.length - 1
    const s = Math.min(n - 1, Math.max(0, Math.floor(t * n)))
    return [s, t * n - s]
  }
  override getPoint(t: number, target = new THREE.Vector3()): THREE.Vector3 {
    const [s, f] = this.at(t)
    return target.copy(this.pts[s]).lerp(this.pts[s + 1], f)
  }
  override getPointAt(u: number, target?: THREE.Vector3): THREE.Vector3 { return this.getPoint(u, target) }
  override getTangent(t: number, target = new THREE.Vector3()): THREE.Vector3 {
    const [s] = this.at(t)
    return target.subVectors(this.pts[s + 1], this.pts[s]).normalize()
  }
  override getTangentAt(u: number, target?: THREE.Vector3): THREE.Vector3 { return this.getTangent(u, target) }
}

/** A copper slab of the rings, centred on z = 0 (local), `t` thick: earcut caps top and bottom, two triangles per edge. */
function slabGeometry(rings: Ring[], t: number, grid: SceneGrid | null): { mesh: THREE.BufferGeometry; edges: THREE.BufferGeometry } {
  const xy: number[] = [], caps: number[] = [], loops: [number, number][] = [] // loops: [first vertex, length]
  for (const r of rings) {
    const base = xy.length / 2, flat: number[] = [], holes: number[] = []
    for (const [x, y] of r.outer) flat.push(x, y)
    loops.push([base, r.outer.length])
    for (const h of r.holes) {
      holes.push(flat.length / 2)
      loops.push([base + flat.length / 2, h.length])
      for (const [x, y] of h) flat.push(x, y)
    }
    for (const i of earcut(flat, holes)) caps.push(base + i)
    for (const v of flat) xy.push(v)
  }
  const nv = xy.length / 2
  const pos = new Float32Array(6 * nv)
  for (let i = 0; i < nv; i++) {
    pos[3 * i] = xy[2 * i]; pos[3 * i + 1] = -xy[2 * i + 1]; pos[3 * i + 2] = t / 2
    pos[3 * (nv + i)] = xy[2 * i]; pos[3 * (nv + i) + 1] = -xy[2 * i + 1]; pos[3 * (nv + i) + 2] = -t / 2
  }
  const index: number[] = [...caps]
  for (const c of caps) index.push(nv + c)
  const line: number[] = []
  for (const [first, n] of loops) {
    for (let k = 0; k < n; k++) {
      const a = first + k, b = first + ((k + 1) % n)
      index.push(a, b, nv + b, a, nv + b, nv + a)
      line.push(a, b, nv + a, nv + b)
    }
  }
  const mesh = new THREE.BufferGeometry()
  const p = new THREE.BufferAttribute(pos, 3)
  mesh.setAttribute('position', p)
  mesh.setIndex(index)
  if (grid) {
    const uv = new Float32Array(4 * nv), w = grid.nx * grid.h_mm, h = grid.ny * grid.h_mm
    for (let i = 0; i < nv; i++) {
      const u = (xy[2 * i] - grid.x0_mm) / w, v = (xy[2 * i + 1] - grid.y0_mm) / h
      uv[2 * i] = u; uv[2 * i + 1] = v; uv[2 * (nv + i)] = u; uv[2 * (nv + i) + 1] = v
    }
    mesh.setAttribute('uv', new THREE.BufferAttribute(uv, 2))
  }
  const edges = new THREE.BufferGeometry()
  edges.setAttribute('position', p)
  edges.setIndex(line)
  return { mesh, edges }
}

const trianglesOf = (g: THREE.BufferGeometry) => (g.index ? g.index.count : g.getAttribute('position').count) / 3

/**
 * Keeps every sheet at least `minThickness` world units thick (the tab passes about 2 px at the current zoom and size):
 * a scale along z of the built slab, never below its real thickness. Cheap enough for every frame (no rebuild).
 */
export function applyMinThickness(b: BuiltScene, minThickness: number): void {
  for (const p of b.pickables) {
    if (p.kind !== 'sheet') continue
    const t = p.object.userData.thickness as number
    p.object.scale.z = t > 0 && minThickness > t ? minThickness / t : 1
  }
}

export function buildScene(s: Scene3D, o: BuildOptions): BuiltScene {
  const root = new THREE.Group()
  root.name = 'view3d'
  const owned: { dispose(): void }[] = []
  const pickables: Pickable[] = []
  const stats: BuiltScene['stats'] = { triangles: 0, viaInstances: 0, arrows: 0, sheets: [] }
  const z = (depth: number) => -depth * o.zScale
  const colourCurrents = o.show.current && !o.staleCurrents
  const lut = COLORMAPS[o.colormap ?? 'turbo']

  // ---- sheets: translucent, rail and return on one scale, top to bottom ----------------------------------------------
  const cached = sheetMaps(s, o.rail, o.returnMode === 'all' ? o.combinedJ : null)
  const { maps, source: returnSource } = cached
  let scale: ScaleResult | null = null
  if (colourCurrents) {
    const mode = o.scaleMode ?? 'percentile', key = `${mode} ${o.jMax}`
    if (!cached.scales.has(key)) cached.scales.set(key, jScale(maps.flatMap(m => (m.j ? [m.j.a_per_mm] : [])), o.jMax, mode))
    scale = cached.scales.get(key)!
  }
  const copper = new Map(s.stackup.copper.map(c => [c.name, c]))
  const drawn = maps
    .filter(m => !o.peeled.includes(m.layer) && (m.role === 'rail' || o.show.return) && copper.has(m.layer))
    .map(m => {
      const c = copper.get(m.layer)!
      return { ...m, zMid: z(c.z_top_mm + c.thickness_mm / 2), t: Math.max(c.thickness_mm * o.zScale, o.minThickness ?? 0) }
    })
    .sort((a, b) => b.zMid - a.zMid) // stable: stackup order, rail before return within a layer
  for (const m of drawn) {
    const coloured = !!(scale && m.j)
    const { mesh: geo, edges: egeo } = slabGeometry(m.rings, m.t, coloured ? m.j!.grid : null)
    let map: THREE.DataTexture | null = null
    if (coloured) {
      map = new THREE.DataTexture(jTexels(m.j!.a_per_mm, scale!.toT, lut), m.j!.grid.nx, m.j!.grid.ny, THREE.RGBAFormat, THREE.UnsignedByteType)
      map.magFilter = THREE.NearestFilter
      map.minFilter = THREE.NearestFilter
      map.colorSpace = THREE.SRGBColorSpace
      map.needsUpdate = true
      owned.push(map)
    }
    const mat = new THREE.MeshBasicMaterial({
      color: coloured ? 0xffffff : NEUTRAL, map, transparent: true, opacity: coloured ? SHEET_OPACITY : UNCOLOURED_OPACITY,
      depthWrite: false, side: THREE.DoubleSide,
    })
    const mesh = new THREE.Mesh(geo, mat)
    mesh.name = `${m.layer}/${m.net}`
    mesh.position.z = m.zMid
    mesh.renderOrder = coloured ? ORDER_COLOURED : ORDER_UNCOLOURED
    mesh.userData.thickness = m.t // as built: `applyMinThickness` scales from it
    const emat = new THREE.LineBasicMaterial({ color: layerColor(m.layer) })
    const edges = new THREE.LineSegments(egeo, emat)
    edges.renderOrder = mesh.renderOrder
    mesh.add(edges)
    root.add(mesh)
    owned.push(geo, egeo, mat, emat)
    stats.triangles += trianglesOf(geo)
    stats.sheets.push(mesh.name)
    pickables.push({ kind: 'sheet', object: mesh, edges, layer: m.layer, net: m.net, role: m.role, j: m.j, coloured })
  }

  // ---- vias: one instanced barrel per segment, coloured by |I| / limit; arrows in the current's direction ------------
  const viaSrc = o.returnMode === 'all' ? combinedReturnVias(s.vias, o.rail, o.combinedJ) : { vias: s.vias, source: 'rail' as const }
  const segs = viaSrc.vias
    .filter(v => v.net === o.rail || o.show.return)
    .flatMap(via => via.segments.map(segment => {
      const solvedSeg = colourCurrents && segment.current_a !== null && segment.connected !== false && segment.limit_a !== null && segment.limit_a > 0
      return { via, segment, pct: solvedSeg ? Math.abs(segment.current_a!) / segment.limit_a! : null }
    }))
  if (segs.length) {
    const geo = new THREE.CylinderGeometry(1, 1, 1, 12, 1, true).rotateX(Math.PI / 2) // unit barrel along z
    const mat = new THREE.MeshBasicMaterial()
    const inst = new THREE.InstancedMesh(geo, mat, segs.length)
    inst.name = 'vias'
    const arrows: THREE.Matrix4[] = []
    const m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), flip = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI)
    const col = new THREE.Color()
    segs.forEach(({ via, segment, pct }, k) => {
      const za = z(segment.z0_mm), zb = z(segment.z1_mm), r = via.drill_mm / 2
      const len = Math.max(Math.abs(za - zb), 1e-6)
      const at = new THREE.Vector3(via.at_mm[0], -via.at_mm[1], (za + zb) / 2)
      inst.setMatrixAt(k, m4.compose(at, q.identity(), new THREE.Vector3(r, r, len)))
      inst.setColorAt(k, col.set(pct === null ? NEUTRAL : viaColor(pct)))
      if (pct !== null && segment.current_a !== 0) {
        // current_a > 0 flows from `from` (z0) to `to` (z1)
        const up = (zb - za) * Math.sign(segment.current_a!) > 0
        const h = Math.min(len * 0.5, 4 * r), ar = 1.6 * r
        arrows.push(new THREE.Matrix4().compose(at, up ? new THREE.Quaternion() : flip, new THREE.Vector3(ar, ar, h)))
      }
    })
    inst.instanceMatrix.needsUpdate = true
    if (inst.instanceColor) inst.instanceColor.needsUpdate = true
    root.add(inst)
    owned.push(geo, mat, inst)
    stats.viaInstances = segs.length
    stats.triangles += trianglesOf(geo) * segs.length
    pickables.push({ kind: 'via', object: inst, instances: segs })
    if (arrows.length) {
      const ageo = new THREE.ConeGeometry(1, 1, 8).rotateX(Math.PI / 2) // apex toward +z
      const amat = new THREE.MeshBasicMaterial({ color: THEME.text })
      const ainst = new THREE.InstancedMesh(ageo, amat, arrows.length)
      ainst.name = 'via arrows'
      arrows.forEach((a, k) => ainst.setMatrixAt(k, a))
      ainst.instanceMatrix.needsUpdate = true
      root.add(ainst)
      owned.push(ageo, amat, ainst)
      stats.arrows = arrows.length
      stats.triangles += trianglesOf(ageo) * arrows.length
    }
  }

  // ---- decap loops: a thin tube along each mount path, graded against the best decap of its group over the whole rail
  // (the engine's group_best_h); an engine without it: the best of the group among the scene's decaps ----------------
  if (o.show.loops) {
    const best = new Map<string, number>()
    for (const d of s.decaps) {
      const l = d.mount.mount_h
      if (l !== null && l > 0) best.set(d.mount.group, Math.min(best.get(d.mount.group) ?? Infinity, l))
    }
    for (const d of s.decaps) {
      const path = d.mount.path_mm
      if (!path) continue
      const l = d.mount.mount_h
      const colour = l !== null && l > 0 ? LOOP_COLOURS[loopColor(l, d.mount.group_best_h ?? best.get(d.mount.group)!)] : NEUTRAL
      for (const side of ['rail', 'ret'] as const) {
        const pts: THREE.Vector3[] = []
        for (const [x, y, dz] of path[side]) {
          const p = toWorld(x, y, dz, o.zScale)
          if (!pts.length || !pts[pts.length - 1].equals(p)) pts.push(p)
        }
        if (pts.length < 2) continue
        const geo = new THREE.TubeGeometry(new Polyline3(pts), pts.length - 1, o.loopRadius ?? 0.05, 6, false)
        const mat = new THREE.MeshBasicMaterial({ color: colour })
        const mesh = new THREE.Mesh(geo, mat)
        mesh.name = `${d.ref} ${side}`
        root.add(mesh)
        owned.push(geo, mat)
        stats.triangles += trianglesOf(geo)
        pickables.push({ kind: 'decap', object: mesh, ref: d.ref, side, mount: d.mount })
      }
    }
  }

  return {
    root, stats, pickables, scale, returnSource, viaSource: viaSrc.source,
    dispose() { for (const d of owned) d.dispose(); owned.length = 0 },
  }
}
