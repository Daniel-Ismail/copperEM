// Picking in the 3D view (spec §4 Camera / Hover): what a ray from the cursor meets in the built scene, and what the
// hover tooltip and the selection make of it. Pure (three's ray casting on CPU geometry, no renderer), so unit-tested.
import * as THREE from 'three'
import type { TipLine } from '../board/overlays/Tooltip'
import type { MountRecord, SceneVia, SceneViaSegment } from '../engine/types'
import { eng } from '../format'
import type { Pick3d } from '../store/store'
import { layerColor } from '../theme/layers'
import { NEUTRAL, viaColor } from './colors'
import type { JMap, Pickable } from './scene'

/** A press and release closer than this (px) is a click; farther is a drag (orbit, pan), which never picks. */
export const CLICK_PX = 4

export type PickHit =
  | { kind: 'via'; via: SceneVia; segment: SceneViaSegment; pct: number | null; instance: number; distance: number }
  | {
    kind: 'sheet'; layer: string; net: string; role: 'rail' | 'return'
    /** |J| (A/mm) of the cell under the hit, `null` without a solve or off the copper's cells */
    j: number | null
    /** the largest |J| of the sheet's grid (the region), `null` without a solve */
    maxJ: number | null
    /** the sheet is drawn coloured (solved, Current on, not stale) */
    coloured: boolean
    /** the hit point, board mm */
    at: [number, number]
    distance: number
  }
  | { kind: 'decap'; ref: string; side: 'rail' | 'ret'; mount: MountRecord; distance: number }

export const isClick = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(b.x - a.x, b.y - a.y) <= CLICK_PX

/** |J| of the grid cell under board point (x, y) mm; `null` off the grid or on a cell without copper (NaN). */
export function jAt(j: JMap, x: number, y: number): number | null {
  const g = j.grid
  const i = Math.floor((x - g.x0_mm) / g.h_mm), k = Math.floor((y - g.y0_mm) / g.h_mm)
  if (i < 0 || k < 0 || i >= g.nx || k >= g.ny) return null
  const v = j.a_per_mm[k * g.nx + i]
  return Number.isFinite(v) ? v : null
}

/** The largest finite |J| of a grid (0 for none). */
export function maxJ(j: JMap): number {
  let m = 0
  for (const v of j.a_per_mm) if (v > m) m = v
  return m
}

const raycaster = new THREE.Raycaster()
const hits: THREE.Intersection[] = []

/**
 * What `ray` (world space) meets first among `pickables`. Vias and decap loops win over the translucent sheets they are
 * seen through (they are thin and drawn inside the stack); among sheets the nearest wins. Hidden objects are skipped.
 * World matrices must be current (the renderer keeps them so; tests call `root.updateMatrixWorld()`).
 */
export function pick(ray: THREE.Ray, pickables: Pickable[]): PickHit | null {
  raycaster.ray.copy(ray)
  let thin: PickHit | null = null, sheet: PickHit | null = null
  for (const p of pickables) {
    if (!p.object.visible) continue
    if (p.kind === 'via') {
      const v = pickVia(ray, p)
      if (v && (!thin || v.distance < thin.distance)) thin = v
      continue
    }
    hits.length = 0
    p.object.raycast(raycaster, hits)
    for (const h of hits) {
      if (p.kind === 'decap') {
        if (thin && thin.distance <= h.distance) continue
        thin = { kind: 'decap', ref: p.ref, side: p.side, mount: p.mount, distance: h.distance }
      } else {
        if (sheet && sheet.distance <= h.distance) continue
        const x = h.point.x, y = -h.point.y
        sheet = {
          kind: 'sheet', layer: p.layer, net: p.net, role: p.role, j: p.j ? jAt(p.j, x, y) : null, maxJ: p.j ? maxJ(p.j) : null,
          coloured: p.coloured, at: [x, y], distance: h.distance,
        }
      }
    }
  }
  hits.length = 0
  return thin ?? sheet
}

const local = new THREE.Ray(), inv = new THREE.Matrix4(), m4 = new THREE.Matrix4()
const pos = new THREE.Vector3(), quat = new THREE.Quaternion(), scl = new THREE.Vector3(), at = new THREE.Vector3()

/**
 * The nearest via barrel on the ray, each barrel taken as a solid capped cylinder (its instance matrix: centre, radius in
 * x / y, length in z). Three's mesh ray cast sees only the open barrel's wall, so a via seen end-on (Top view) would not
 * be pickable.
 */
function pickVia(ray: THREE.Ray, p: Extract<Pickable, { kind: 'via' }>): PickHit | null {
  const mesh = p.object
  local.copy(ray).applyMatrix4(inv.copy(mesh.matrixWorld).invert())
  const o = local.origin, d = local.direction
  let best = Infinity, bestK = -1
  for (let k = 0; k < mesh.count; k++) {
    mesh.getMatrixAt(k, m4)
    m4.decompose(pos, quat, scl)
    const r = scl.x, z0 = pos.z - scl.z / 2, z1 = pos.z + scl.z / 2
    const px = o.x - pos.x, py = o.y - pos.y
    const consider = (t: number) => {
      if (t < 0 || t >= best) return
      const z = o.z + t * d.z
      if (z < z0 - 1e-9 || z > z1 + 1e-9) return
      const x = px + t * d.x, y = py + t * d.y
      if (x * x + y * y > r * r * (1 + 1e-9)) return
      best = t; bestK = k
    }
    const a = d.x * d.x + d.y * d.y
    if (a > 0) {
      const b = 2 * (px * d.x + py * d.y), c = px * px + py * py - r * r, disc = b * b - 4 * a * c
      if (disc >= 0) { const q = Math.sqrt(disc); consider((-b - q) / (2 * a)); consider((-b + q) / (2 * a)) }
    }
    if (d.z !== 0) { consider((z0 - o.z) / d.z); consider((z1 - o.z) / d.z) }
  }
  if (bestK < 0) return null
  const inst = p.instances[bestK]
  // the distance along the world ray (the local ray is the same line, scaled by the world matrix)
  const distance = ray.origin.distanceTo(local.at(best, at).applyMatrix4(mesh.matrixWorld))
  return { kind: 'via', via: inst.via, segment: inst.segment, pct: inst.pct, instance: bestK, distance }
}

/** The ray from the camera through a point of the view, in normalised device coordinates (-1..1, y up). */
export function rayFrom(camera: THREE.Camera, ndc: [number, number]): THREE.Ray {
  raycaster.setFromCamera(new THREE.Vector2(ndc[0], ndc[1]), camera)
  return raycaster.ray.clone()
}

/** The selection reference (`store.select3d`) of a hit. */
export function toPick3d(h: PickHit): Pick3d {
  if (h.kind === 'via') return { kind: 'via', name: h.via.name, net: h.via.net, at: [h.via.at_mm[0], h.via.at_mm[1]] }
  if (h.kind === 'decap') return { kind: 'decap', ref: h.ref }
  return { kind: 'sheet', layer: h.layer, net: h.net }
}

const pctText = (p: number) => `${Math.round(p * 100)} %`

/** The hover tooltip of a hit (board tooltip style): J on a sheet, I against the limit on a via, L of a decap loop. */
export function hoverTip(h: PickHit, o: { stale: boolean }): { title: string; colour: string; lines: TipLine[] } {
  const tags = o.stale ? ['STALE'] : []
  const solvedLine = (text: string): TipLine => (tags.length ? { text, tags } : text)
  if (h.kind === 'sheet') {
    const lines: TipLine[] = [h.role === 'rail' ? 'rail copper' : 'return copper']
    if (h.j !== null) lines.push(solvedLine(`|J| ${h.j.toFixed(2)} A/mm`))
    else lines.push(h.maxJ === null ? 'not solved' : 'no current here')
    return { title: `${h.layer} · ${h.net}`, colour: layerColor(h.layer), lines }
  }
  if (h.kind === 'via') {
    const s = h.segment
    const lines: TipLine[] = [`${h.via.net} · ${s.from} → ${s.to}`]
    if (s.current_a === null) lines.push('not solved')
    else if (s.connected === false) lines.push('not connected')
    else {
      const lim = s.limit_a !== null && s.limit_a > 0 ? ` · limit ${eng(s.limit_a, 'A')} (${pctText(Math.abs(s.current_a) / s.limit_a)})` : ' · limit n/a'
      lines.push(solvedLine(`|I| ${eng(Math.abs(s.current_a), 'A')}${lim}`))
    }
    return { title: h.via.name, colour: h.pct === null ? NEUTRAL : viaColor(h.pct), lines }
  }
  const m = h.mount
  const lines: TipLine[] = [m.group]
  if (m.mount_h !== null) {
    lines.push(`mount L ${eng(m.mount_h, 'H')}${m.surface_h !== null && m.via_h !== null ? ` (surface ${eng(m.surface_h, 'H')} + via ${eng(m.via_h, 'H')})` : ''}`)
  }
  if (m.error) lines.push(m.error)
  return { title: h.ref, colour: NEUTRAL, lines }
}
