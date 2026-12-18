// What the 3D view writes beside the geometry: dielectric gap labels, the top-5 via labels, and which via barrels flash.
// Pure (scene payload in, plain records out): the tab projects them to the screen.
import type { GndCombined, Scene3D } from '../engine/decode'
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

/** Below this |I| a via label reads `≈0 A` (solver round-off, e.g. 4e-13 A, is not a current worth a digit) */
const NEAR_ZERO_A = 1e-6
const amps = (a: number) => (Math.abs(a) < NEAR_ZERO_A ? '≈0 A' : `${Number(Math.abs(a).toPrecision(2))} A`)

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

export interface LoopLabel {
  /** the decap's reference */
  name: string
  /** `C12: 420 pH`, `C12: fallback`; `(not used in PDN)` added while the switch is off */
  text: string
  /** the record has an error: the part uses the flat default ESL in the PDN, not a computed L */
  fallback: boolean
  /** the error, or how the L was found, for the tooltip */
  title: string
  /** board mm */
  at: [number, number]
  /** mm below the top of F.Cu */
  depthMm: number
}

const pH = (h: number) => `${Math.round(h * 1e12)} pH`

/**
 * One label per decap of the scene (spec §4: the loop labelled with its computed mounting inductance in pH): at the rail
 * pad's end of its loop, or without a loop at the middle of its pads on their layer.
 */
export function loopLabels(s: Scene3D): LoopLabel[] {
  const z = new Map(s.stackup.copper.map(c => [c.name, c.z_top_mm]))
  const out: LoopLabel[] = []
  for (const d of s.decaps) {
    const m = d.mount
    let at: [number, number] | null = null, depthMm = 0
    const start = m.path_mm?.rail[0]
    if (start) { at = [start[0], start[1]]; depthMm = start[2] }
    else {
      let sx = 0, sy = 0, n = 0
      for (const p of d.pads) for (const r of p.rings) for (const [x, y] of r) { sx += x; sy += y; n++ }
      if (!n) continue
      at = [sx / n, sy / n]
      const layer = d.pads[0]?.layers[0]
      depthMm = (layer ? z.get(layer) : undefined) ?? 0
    }
    const fallback = m.error !== null || m.mount_h === null || !(m.mount_h > 0)
    const value = fallback ? 'fallback' : pH(m.mount_h!)
    out.push({
      name: d.ref, at, depthMm, fallback,
      text: `${d.ref}: ${value}${m.used_in_pdn ? '' : ' (not used in PDN)'}`,
      title: m.error ?? m.formula ?? `${d.ref} mounting inductance`,
    })
  }
  return out
}

/**
 * The vias the 3D view draws in return mode "all rails": the return (non-rail) vias with the combined via currents of
 * `dc.gnd_combined` (a segment it does not list: current null, drawn neutral), the rail's own unchanged. `source` is
 * 'rail' (vias unchanged) when there is no combined map with a grid, or the engine gives no combined via currents: the
 * caller then says the vias show this rail's own return.
 */
export function combinedReturnVias(vias: SceneVia[], rail: string, combined: GndCombined | null | undefined): { vias: SceneVia[]; source: 'rail' | 'all' } {
  if (!combined?.grid || !combined.vias) return { vias, source: 'rail' }
  const sum = new Map(combined.vias.map(v => [`${v.name}|${v.from_layer}|${v.to_layer}`, v]))
  return {
    source: 'all',
    vias: vias.map(v => v.net === rail ? v : {
      ...v,
      segments: v.segments.map(sg => {
        const c = sum.get(`${v.name}|${sg.from}|${sg.to}`)
        return { ...sg, current_a: c ? c.current_a : null, connected: c ? c.connected : null }
      }),
    }),
  }
}
