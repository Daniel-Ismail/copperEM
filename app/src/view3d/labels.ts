// What the 3D view writes beside the geometry: dielectric gap labels, the top-5 via labels, and which via barrels flash.
// Pure (scene payload in, plain records out): the tab projects them to the screen.
import type { Scene3D } from '../engine/decode'
import type { SceneVia, SceneViaSegment } from '../engine/types'

export interface GapLabel {
  upper: string
  lower: string
  /** depth of the middle of the gap below the top of F.Cu, mm */
  depthMm: number
  /** insulation between the two drawn layers, mm (layers not drawn in between included) */
  thicknessMm: number
  text: string
  /** the rail plane's nearest reference layer is not adjacent (PLANE-NOT-ADJACENT) and this gap lies between them */
  amber: boolean
}

const mm = (v: number) => `${Math.round(v * 1000) / 1000} mm`

/**
 * One label per gap between consecutive drawn layers (those the scene has copper of the rail or its reference on), in
 * stackup order: `0.2 mm (FR-4)`. Layers between them that are not drawn count in the thickness and are named by count.
 */
export function gapLabels(s: Scene3D, rail: string): GapLabel[] {
  const cu = s.stackup.copper
  const idx = new Map(cu.map((c, i) => [c.name, i]))
  const drawn = s.layers.map(l => l.name).filter(n => idx.has(n)).sort((a, b) => idx.get(a)! - idx.get(b)!)
  // PLANE-NOT-ADJACENT: amber from the rail plane to the nearest drawn layer carrying the reference
  const amber = new Set<string>()
  for (const f of s.findings) {
    if (f.rule !== 'PLANE-NOT-ADJACENT' || !f.layer || !idx.has(f.layer)) continue
    const at = idx.get(f.layer)!
    const refs = s.layers.filter(l => Object.keys(l.nets).some(n => n !== rail) && idx.has(l.name) && l.name !== f.layer)
      .map(l => idx.get(l.name)!)
      .sort((a, b) => Math.abs(a - at) - Math.abs(b - at) || a - b)
    const other = refs[0]
    if (other === undefined) continue
    const [lo, hi] = at < other ? [at, other] : [other, at]
    for (let i = 0; i + 1 < drawn.length; i++) {
      const a = idx.get(drawn[i])!, b = idx.get(drawn[i + 1])!
      if (a >= lo && b <= hi) amber.add(drawn[i])
    }
  }
  const out: GapLabel[] = []
  for (let i = 0; i + 1 < drawn.length; i++) {
    const a = idx.get(drawn[i])!, b = idx.get(drawn[i + 1])!
    const top = cu[a].z_top_mm + cu[a].thickness_mm, bottom = cu[b].z_top_mm
    const materials = [...new Set(s.stackup.dielectrics.slice(a, b).map(d => d.material).filter((m): m is string => !!m))]
    const between = b - a - 1
    const text = `${mm(bottom - top)}${materials.length ? ` (${materials.join(', ')})` : ''}${between ? ` · ${between} layer${between === 1 ? '' : 's'} between` : ''}`
    out.push({ upper: drawn[i], lower: drawn[i + 1], depthMm: (top + bottom) / 2, thicknessMm: bottom - top, text, amber: amber.has(drawn[i]) })
  }
  return out
}

/** A drawn via barrel segment and its |I| / limit (fraction; `null`: not coloured), as `buildScene`'s via pickable. */
export interface ViaInstance { via: SceneVia; segment: SceneViaSegment; pct: number | null }

export interface ViaLabel {
  name: string
  text: string
  /** board mm */
  at: [number, number]
  /** the via's shallowest end, mm below the top of F.Cu */
  depthMm: number
  pct: number
  over: boolean
}

const amps = (a: number) => `${Number(Math.abs(a).toPrecision(2))} A`

/** The `n` vias with the highest |I| / limit (their worst segment), `via 41: 1.9 A (92 %)`, highest first. */
export function topViaLabels(instances: readonly ViaInstance[], n = 5): ViaLabel[] {
  const worst = new Map<string, { i: ViaInstance; depth: number }>()
  for (const i of instances) {
    const key = `${i.via.net}/${i.via.name}`
    const depth = Math.min(i.segment.z0_mm, i.segment.z1_mm)
    const w = worst.get(key)
    if (!w) { worst.set(key, { i, depth }); continue }
    w.depth = Math.min(w.depth, depth)
    if ((i.pct ?? -1) > (w.i.pct ?? -1)) w.i = i
  }
  return [...worst.values()]
    .filter(w => w.i.pct !== null && Number.isFinite(w.i.pct) && w.i.segment.current_a !== null)
    .sort((a, b) => b.i.pct! - a.i.pct!)
    .slice(0, n)
    .map(({ i, depth }) => ({
      name: i.via.name, at: i.via.at_mm, depthMm: depth, pct: i.pct!, over: i.pct! > 1,
      text: `${i.via.name}: ${amps(i.segment.current_a!)} (${Math.round(i.pct! * 100)} %)`,
    }))
}

/** Indices of the instances over 100 % of their limit: they flash (none when currents are not coloured). */
export function flashIndices(instances: readonly ViaInstance[]): number[] {
  const out: number[] = []
  instances.forEach((i, k) => { if (i.pct !== null && i.pct > 1) out.push(k) })
  return out
}
