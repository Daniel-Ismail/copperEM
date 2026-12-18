import earcut from 'earcut'
import * as THREE from 'three'
import { decodeGndCombined, decodeScene, type GndCombined, type Scene3D } from '../engine/decode'
import { fakeGndCombined, fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import type { Ring } from '../engine/types'
import { layerColor } from '../theme/layers'
import { NEUTRAL, THEME, viaColor } from './colors'
import { applyMinThickness, buildScene, defaultZScale, sceneJMax, SHEET_OPACITY, UNCOLOURED_OPACITY, type BuildOptions, type Pickable } from './scene'

const solved = (): Scene3D => decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL, dc_job_id: 'j1' }))
const unsolved = (): Scene3D => decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL }))
const opts = (s: Scene3D, o: Partial<BuildOptions> = {}): BuildOptions => ({
  rail: 'VDD', zScale: 8, show: { current: true, return: true, loops: true }, returnMode: 'rail', peeled: [],
  jMax: sceneJMax(s, 'VDD'), ...o,
})
const sheetsOf = (p: Pickable[]) => p.filter((x): x is Extract<Pickable, { kind: 'sheet' }> => x.kind === 'sheet')
const sheet = (p: Pickable[], layer: string, net: string) => sheetsOf(p).find(x => x.layer === layer && x.net === net)!
const texel = (m: THREE.Mesh, k: number) => {
  const tex = (m.material as THREE.MeshBasicMaterial).map as THREE.DataTexture
  return Array.from((tex.image.data as Uint8Array).slice(4 * k, 4 * k + 4))
}
const hex = (c: string) => new THREE.Color(c).getHex()

function earcutTris(rings: Ring[]): { tris: number; edges: number } {
  let tris = 0, edges = 0
  for (const r of rings) {
    const flat: number[] = [], holes: number[] = []
    for (const [x, y] of r.outer) flat.push(x, y)
    edges += r.outer.length
    for (const h of r.holes) { holes.push(flat.length / 2); for (const [x, y] of h) flat.push(x, y); edges += h.length }
    tris += earcut(flat, holes).length / 3
  }
  return { tris, edges }
}

test('each sheet is an earcut slab of its rings: two caps plus two triangles per ring edge', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  expect(r.stats.sheets).toEqual(['F.Cu/VDD', 'F.Cu/GND', 'In1.Cu/GND', 'In2.Cu/VDD'])
  for (const l of s.layers) for (const [net, n] of Object.entries(l.nets)) {
    const { tris, edges } = earcutTris(n.rings)
    const g = sheet(r.pickables, l.name, net).object.geometry
    expect(g.index!.count / 3).toBe(2 * tris + 2 * edges)
  }
  // In2.Cu: a 10 x 10 plane with one hole -> earcut gives 8 triangles
  expect(earcutTris(s.layers[2].nets.VDD.rings).tris).toBe(8)
  expect(r.stats.triangles).toBeGreaterThan(0)
  r.dispose()
})

test('one via instance per barrel segment', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  const segs = s.vias.reduce((n, v) => n + v.segments.length, 0)
  expect(segs).toBe(4)
  expect(r.stats.viaInstances).toBe(segs)
  const vias = r.pickables.find(p => p.kind === 'via')!
  expect(vias.kind === 'via' && vias.object).toBeInstanceOf(THREE.InstancedMesh)
  if (vias.kind === 'via') {
    expect(vias.object.count).toBe(segs)
    expect(vias.instances.map(i => `${i.via.name}:${i.segment.from}`)).toEqual(['via 0:F.Cu', 'via 1:F.Cu', 'via 2:F.Cu', 'via 2:In1.Cu'])
  }
  r.dispose()
})

test('a peeled layer has no sheet; the rest stay', () => {
  const s = solved()
  const r = buildScene(s, opts(s, { peeled: ['In1.Cu'] }))
  expect(r.stats.sheets).toEqual(['F.Cu/VDD', 'F.Cu/GND', 'In2.Cu/VDD'])
  expect(sheetsOf(r.pickables).some(p => p.layer === 'In1.Cu')).toBe(false)
  r.dispose()
})

test('zScale scales sheet, via and loop z; world z is up (depth flipped)', () => {
  const s = solved()
  const a = buildScene(s, opts(s, { zScale: 4 })), b = buildScene(s, opts(s, { zScale: 8 }))
  const za = sheet(a.pickables, 'In2.Cu', 'VDD').object.position.z, zb = sheet(b.pickables, 'In2.Cu', 'VDD').object.position.z
  expect(za).toBeLessThan(0)
  expect(zb).toBeCloseTo(2 * za, 9)
  // the In2.Cu mid-plane
  const cu = s.stackup.copper[2]
  expect(za).toBeCloseTo(-(cu.z_top_mm + cu.thickness_mm / 2) * 4, 9)
  const m = new THREE.Matrix4(), p = new THREE.Vector3()
  for (const r of [a, b]) {
    const v = r.pickables.find(x => x.kind === 'via')!
    if (v.kind === 'via') { v.object.getMatrixAt(0, m); p.setFromMatrixPosition(m) }
    const seg = s.vias[0].segments[0]
    expect(p.z).toBeCloseTo(-((seg.z0_mm + seg.z1_mm) / 2) * (r === a ? 4 : 8), 9)
    expect([p.x, p.y]).toEqual([3, -2]) // board y down -> world y up
  }
  a.dispose(); b.dispose()
})

test('rail and return sheets share one J scale', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  // ramp(4, 4, scale): cell (i, j) = scale (i + j + 1) / 7. F.Cu rail scale 0.6 at i + j = 1 equals F.Cu GND scale 0.4 at i + j = 2.
  const rail = sheet(r.pickables, 'F.Cu', 'VDD').object, ret = sheet(r.pickables, 'F.Cu', 'GND').object
  expect(texel(rail, 1)).toEqual(texel(ret, 2))
  expect(texel(rail, 1)).not.toEqual(texel(rail, 0))
  // a larger return lifts the shared scale: the same rail value now maps lower
  const big = solved()
  big.layers[1].nets.GND.j!.a_per_mm = big.layers[1].nets.GND.j!.a_per_mm.map(v => v * 10)
  const r2 = buildScene(big, opts(big))
  expect(texel(sheet(r2.pickables, 'F.Cu', 'VDD').object, 1)).not.toEqual(texel(rail, 1))
  expect(r.scale).not.toBeNull()
  r.dispose(); r2.dispose()
})

test('sceneJMax is the largest |J| of rail and return, or of the combined return', () => {
  const s = solved()
  expect(sceneJMax(s, 'VDD')).toBeCloseTo(1.0 * 6 / 7, 6) // In2.Cu rail ramp, last cell NaN
  const comb = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1', 'j2'] }, { j1: 'VDD', j2: 'VCC' }))
  // the combined In1.Cu map is [0.2, 0.4, 0.6, NaN]: the rail's 0.857 still wins
  expect(sceneJMax(s, 'VDD', comb)).toBeCloseTo(6 / 7, 6)
})

test('colours: sheet edges in the KiCad layer colour, vias by I / limit, loops against the group best', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  for (const p of sheetsOf(r.pickables)) expect((p.edges.material as THREE.LineBasicMaterial).color.getHex()).toBe(hex(layerColor(p.layer)))
  const v = r.pickables.find(x => x.kind === 'via')!
  if (v.kind === 'via') {
    const c = new THREE.Color()
    v.instances.forEach((inst, k) => {
      v.object.getColorAt(k, c)
      expect(c.getHex()).toBe(hex(viaColor(Math.abs(inst.segment.current_a!) / inst.segment.limit_a!)))
    })
    v.object.getColorAt(2, c) // via 2: 2.0 A of 1.4 A
    expect(c.getHex()).toBe(hex(THEME.fail))
  }
  const loops = r.pickables.filter(p => p.kind === 'decap')
  expect(loops.length).toBe(2) // C1 rail and return paths
  for (const l of loops) expect((l.object.material as THREE.MeshBasicMaterial).color.getHex()).toBe(hex(THEME.ok))
  r.dispose()
})

test('no result, stale currents and current off: neutral grey, geometry kept', () => {
  for (const [s, o] of [
    [unsolved(), {}],
    [solved(), { staleCurrents: true }],
    [solved(), { show: { current: false, return: true, loops: true } }],
  ] as [Scene3D, Partial<BuildOptions>][]) {
    const r = buildScene(s, opts(s, o))
    expect(r.stats.sheets.length).toBe(4)
    for (const p of sheetsOf(r.pickables)) {
      const mat = p.object.material as THREE.MeshBasicMaterial
      expect(mat.map).toBeNull()
      expect(mat.color.getHex()).toBe(hex(NEUTRAL))
    }
    const v = r.pickables.find(x => x.kind === 'via')!
    const c = new THREE.Color()
    if (v.kind === 'via') for (let k = 0; k < v.object.count; k++) { v.object.getColorAt(k, c); expect(c.getHex()).toBe(hex(NEUTRAL)) }
    expect(r.scale).toBeNull()
    expect(r.stats.arrows).toBe(0)
    r.dispose()
  }
})

test('a floating via segment is neutral, not 0 A green', () => {
  const s = solved()
  s.vias[0].segments[0] = { ...s.vias[0].segments[0], current_a: 0, connected: false }
  const r = buildScene(s, opts(s))
  const v = r.pickables.find(x => x.kind === 'via')!
  const c = new THREE.Color()
  if (v.kind === 'via') { v.object.getColorAt(0, c); expect(c.getHex()).toBe(hex(NEUTRAL)) }
  r.dispose()
})

test('translucent sheets do not write depth and are added to the group top to bottom (three sorts them by depth each frame); vias opaque', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  const sh = sheetsOf(r.pickables)
  for (const p of sh) {
    const m = p.object.material as THREE.Material
    expect(m.transparent).toBe(true)
    expect(m.depthWrite).toBe(false)
  }
  const zs = sh.map(p => p.object.position.z)
  expect([...zs].sort((a, b) => b - a)).toEqual(zs)
  const v = r.pickables.find(x => x.kind === 'via')!
  expect((v.object.material as THREE.Material).transparent).toBe(false)
  r.dispose()
})

test('toggles: return off drops GND sheets and vias; loops off drops tubes', () => {
  const s = solved()
  const r = buildScene(s, opts(s, { show: { current: true, return: false, loops: false } }))
  expect(r.stats.sheets).toEqual(['F.Cu/VDD', 'In2.Cu/VDD'])
  expect(r.stats.viaInstances).toBe(3)
  expect(r.pickables.some(p => p.kind === 'decap')).toBe(false)
  r.dispose()
})

test('return mode "all" colours the GND sheets from the combined return when given', () => {
  const s = solved()
  const comb = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1'] }))
  const own = buildScene(s, opts(s))
  const all = buildScene(s, opts(s, { returnMode: 'all', combinedJ: comb }))
  expect(own.returnSource).toBe('rail')
  expect(all.returnSource).toBe('all')
  const g = sheet(all.pickables, 'In1.Cu', 'GND')
  expect(g.j!.grid).toEqual({ x0_mm: 0, y0_mm: 0, h_mm: 5, nx: 2, ny: 2 })
  expect(Array.from(g.j!.a_per_mm)).toEqual(Array.from(comb.j[1]))
  // without a combined map the scene's own return is drawn, and said so
  const none = buildScene(s, opts(s, { returnMode: 'all' }))
  expect(none.returnSource).toBe('rail')
  own.dispose(); all.dispose(); none.dispose()
})

test('return mode "all": return vias carry the combined via currents (colour, % and flash agree with the sheets)', () => {
  const s = solved()
  const viaInst = (r: ReturnType<typeof buildScene>) => (r.pickables.find(x => x.kind === 'via') as Extract<Pickable, { kind: 'via' }>).instances
  const own = buildScene(s, opts(s))
  // two rails returning through GND: the fake combines 2 x the demo return, via 1 then carries 2.2 A against 1.8 A
  const comb = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1', 'j2'] }, { j1: 'VDD', j2: 'VCC' }))
  const all = buildScene(s, opts(s, { returnMode: 'all', combinedJ: comb }))
  expect(own.viaSource).toBe('rail')
  expect(all.viaSource).toBe('all')
  const g = (r: ReturnType<typeof buildScene>) => viaInst(r).find(i => i.via.name === 'via 1')!
  expect(g(own).segment.current_a).toBeCloseTo(1.1)
  expect(g(all).segment.current_a).toBeCloseTo(2.2)
  expect(g(all).pct).toBeCloseTo(2.2 / 1.8)
  const rail = (r: ReturnType<typeof buildScene>) => viaInst(r).find(i => i.via.name === 'via 0')!
  expect(rail(all).segment.current_a).toBeCloseTo(1.2) // the rail's own vias are never combined
  // an engine without combined via currents: the vias keep this rail's own return, and say so (viaSource 'rail')
  const { vias: _drop, ...old } = comb
  const oldAll = buildScene(s, opts(s, { returnMode: 'all', combinedJ: old as GndCombined }))
  expect(oldAll.viaSource).toBe('rail')
  expect(g(oldAll).segment.current_a).toBeCloseTo(1.1)
  own.dispose(); all.dispose(); oldAll.dispose()
})

test('arrows show current direction on solved, connected barrels', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  expect(r.stats.arrows).toBe(4)
  r.dispose()
})

test('minimum thickness keeps thin copper visible', () => {
  const s = solved()
  const r = buildScene(s, opts(s, { zScale: 1, minThickness: 0.5 }))
  const g = sheet(r.pickables, 'In2.Cu', 'VDD').object.geometry
  g.computeBoundingBox()
  expect(g.boundingBox!.max.z - g.boundingBox!.min.z).toBeCloseTo(0.5, 9)
  r.dispose()
})

test('min thickness follows the zoom: applyMinThickness scales thin sheets up to it, never thinner than built', () => {
  const s = solved()
  const r = buildScene(s, opts(s, { zScale: 1 }))
  const m = sheet(r.pickables, 'In2.Cu', 'VDD').object
  m.geometry.computeBoundingBox()
  const t = m.geometry.boundingBox!.max.z - m.geometry.boundingBox!.min.z
  expect(t).toBeLessThan(0.5)
  applyMinThickness(r, 0.5)
  expect(t * m.scale.z).toBeCloseTo(0.5, 6)
  applyMinThickness(r, t / 10) // zoomed in: the real thickness again
  expect(m.scale.z).toBe(1)
  r.dispose()
})

test('uncoloured sheets are a faint fill under their outline; coloured sheets draw opaque-ish and after them', () => {
  const s = solved()
  const mat = (m: THREE.Mesh) => m.material as THREE.MeshBasicMaterial
  expect(UNCOLOURED_OPACITY).toBeLessThanOrEqual(0.2)
  // the return without |J| (as when the return was not solved): faint, below the coloured rail
  const noRet: Scene3D = { ...s, layers: s.layers.map(l => ({ ...l, nets: Object.fromEntries(Object.entries(l.nets).map(([n, v]) => [n, n === 'VDD' ? v : { ...v, j: null }])) })) }
  const r = buildScene(noRet, opts(noRet))
  const rail = sheet(r.pickables, 'F.Cu', 'VDD'), ret = sheet(r.pickables, 'F.Cu', 'GND')
  expect(rail.coloured).toBe(true); expect(ret.coloured).toBe(false)
  expect(mat(rail.object).opacity).toBe(SHEET_OPACITY)
  expect(mat(ret.object).opacity).toBe(UNCOLOURED_OPACITY)
  expect(rail.object.renderOrder).toBeGreaterThan(ret.object.renderOrder)
  expect((ret.edges.material as THREE.LineBasicMaterial).opacity).toBe(1) // the outline stays
  // Current off or stale: every sheet faint
  for (const o of [{ show: { current: false, return: true, loops: true } }, { staleCurrents: true }]) {
    const b = buildScene(s, opts(s, o))
    for (const x of sheetsOf(b.pickables)) { expect(x.coloured).toBe(false); expect(mat(x.object).opacity).toBe(UNCOLOURED_OPACITY) }
    b.dispose()
  }
  r.dispose()
})

test('dispose frees every geometry, material and texture created', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  const seen = new Set<{ dispose(): void }>()
  r.root.traverse(o => {
    const m = o as THREE.Mesh
    if (m.geometry) seen.add(m.geometry)
    if (m.material) { seen.add(m.material as THREE.Material); const map = (m.material as THREE.MeshBasicMaterial).map; if (map) seen.add(map) }
  })
  const instanced: THREE.InstancedMesh[] = []
  r.root.traverse(o => { if ((o as THREE.InstancedMesh).isInstancedMesh) instanced.push(o as THREE.InstancedMesh) })
  expect(instanced.map(i => i.name)).toEqual(['vias', 'via arrows'])
  let n = 0
  for (const d of seen) (d as unknown as THREE.EventDispatcher<{ dispose: object }>).addEventListener('dispose', () => n++)
  const freed = new Set<THREE.InstancedMesh>()
  for (const i of instanced) i.addEventListener('dispose', () => freed.add(i))
  r.dispose()
  expect(n).toBe(seen.size)
  expect(freed.size).toBe(instanced.length) // the instance matrix / colour buffers too
})

test('defaultZScale: stack about a quarter of the region width, clamped to 1..50', () => {
  const s = solved() // 10 mm region, stack 1.57 mm -> 2.5 / 1.57 = 1.6
  const stack = s.stackup.copper.at(-1)!.z_top_mm + s.stackup.copper.at(-1)!.thickness_mm
  expect(defaultZScale(s)).toBeCloseTo(Math.round(10 / 4 / stack), 9)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 1000, 1000] })).toBe(50)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 0.1, 0.1] })).toBe(1)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 0, 0] })).toBe(1)
})

test('loops are graded against the group best over the whole rail (group_best_h), else the best in the region', () => {
  const s = solved()
  const c1 = s.decaps[0].mount
  expect(c1.group_best_h).toBe(c1.mount_h) // the fake rail: C1 is its group's best part (C2 has no mount L)
  // the group's best part lies outside the region at 1/4 of C1's L: C1 is over 2x it
  s.decaps[0] = { ...s.decaps[0], mount: { ...c1, group_best_h: c1.mount_h! / 4 } }
  const r = buildScene(s, opts(s))
  const loops = r.pickables.filter(p => p.kind === 'decap')
  expect(loops.length).toBe(2)
  for (const l of loops) expect((l.object.material as THREE.MeshBasicMaterial).color.getHex()).toBe(hex(THEME.fail))
  // without group_best_h (an older engine): the best of the group in the region, C1 itself
  const { group_best_h: _, ...old } = s.decaps[0].mount
  s.decaps[0] = { ...s.decaps[0], mount: old }
  const r2 = buildScene(s, opts(s))
  for (const l of r2.pickables.filter(p => p.kind === 'decap')) expect((l.object.material as THREE.MeshBasicMaterial).color.getHex()).toBe(hex(THEME.ok))
  r.dispose(); r2.dispose()
})

test('return mode "all": a layer the combined grid lacks keeps its own return J, and the source says "mixed"', () => {
  const s = solved()
  const w = fakeGndCombined({ board_id: 'b1', job_ids: ['j1'] })
  const keep = w.grid!.layers.map((l, i) => [l, i] as const).filter(([l]) => l !== 'F.Cu')
  const comb = decodeGndCombined({ ...w, grid: { ...w.grid!, layers: keep.map(([l]) => l) }, j_a_per_mm: keep.map(([, i]) => w.j_a_per_mm[i]), rise_mv: keep.map(([, i]) => w.rise_mv[i]) })
  const r = buildScene(s, opts(s, { returnMode: 'all', combinedJ: comb }))
  expect(r.returnSource).toBe('mixed')
  const own = sheet(r.pickables, 'F.Cu', 'GND')
  expect(own.coloured).toBe(true)
  expect(own.j).toBe(s.layers[0].nets.GND.j) // the rail's own return on F.Cu
  expect(Array.from(sheet(r.pickables, 'In1.Cu', 'GND').j!.a_per_mm)).toEqual(Array.from(comb.j[comb.grid!.layers.indexOf('In1.Cu')]))
  // every layer present: 'all'
  const full = buildScene(s, opts(s, { returnMode: 'all', combinedJ: decodeGndCombined(w) }))
  expect(full.returnSource).toBe('all')
  r.dispose(); full.dispose()
})

test('return mode "all": the combined crop is widened to whole blocks, so no block is partial', () => {
  const s = solved()
  // a 1100 x 1100 combined grid of 0.01 mm cells; the 10 mm region covers 1000 cells -> k = 2, but a region of
  // 0..10.01 mm covers 1001 cells: widened to 1002 so the last block holds 2 x 2 cells
  const n = 1100, h = 0.01
  const v = new Float32Array(n * n)
  for (let j = 0; j < n; j++) for (let i = 0; i < n; i++) v[j * n + i] = i
  const comb: GndCombined = {
    included: ['VDD'], skipped: [], load_rise_v: {}, ref_part: null, findings: [],
    grid: { x0_mm: 0, y0_mm: 0, h_mm: h, nx: n, ny: n, layers: ['In1.Cu'] }, j: [v], rise: [new Float32Array(n * n)],
  }
  const reg: Scene3D = { ...s, region_mm: [0, 0, 10.005, 10.005] }
  const r = buildScene(reg, opts(reg, { returnMode: 'all', combinedJ: comb }))
  const g = sheet(r.pickables, 'In1.Cu', 'GND').j!
  expect(g.grid).toEqual({ x0_mm: 0, y0_mm: 0, h_mm: 2 * h, nx: 501, ny: 501 })
  // block i averages cells 2i and 2i + 1: the last block (500) holds cells 1000 and 1001, not cell 1000 alone
  expect(g.a_per_mm[500]).toBeCloseTo(1000.5, 4)
  expect(g.a_per_mm[0]).toBeCloseTo(0.5, 4)
  r.dispose()
})

test('scaleMode: percentile by default, the Board tab\'s linear / log on request', () => {
  const s = solved()
  const def = buildScene(s, opts(s)), pct = buildScene(s, opts(s, { scaleMode: 'percentile' }))
  const lin = buildScene(s, opts(s, { scaleMode: 'linear' }))
  const x = s.layers[0].nets.VDD.j!.a_per_mm[1]
  expect(def.scale!.toT(x)).toBe(pct.scale!.toT(x))
  expect(lin.scale!.toT(x)).toBeCloseTo((x - lin.scale!.lo) / (lin.scale!.hi - lin.scale!.lo), 6)
  expect(lin.scale!.toT(x)).not.toBeCloseTo(def.scale!.toT(x), 3)
  def.dispose(); pct.dispose(); lin.dispose()
})

test('the J scale is reused across builds that differ only in zScale, peel or show toggles, and is the same', () => {
  const s = solved()
  const a = buildScene(s, opts(s))
  const b = buildScene(s, opts(s, { zScale: 2, peeled: ['In1.Cu'], show: { current: true, return: false, loops: false } }))
  expect(b.scale).toBe(a.scale)
  const fresh = buildScene(solved(), opts(s))
  expect(fresh.scale).not.toBe(a.scale)
  expect(fresh.scale!.ticks).toEqual(a.scale!.ticks)
  for (const x of [0.1, 0.3, 0.5, 0.8]) expect(fresh.scale!.toT(x)).toBe(a.scale!.toT(x))
  // a different scale mode or return source is not the cached scale
  expect(buildScene(s, opts(s, { scaleMode: 'linear' })).scale).not.toBe(a.scale)
  const comb = decodeGndCombined(fakeGndCombined({ board_id: 'b1', job_ids: ['j1'] }))
  expect(buildScene(s, opts(s, { returnMode: 'all', combinedJ: comb })).scale).not.toBe(a.scale)
  a.dispose(); b.dispose(); fresh.dispose()
})
