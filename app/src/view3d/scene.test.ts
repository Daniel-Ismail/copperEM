import earcut from 'earcut'
import * as THREE from 'three'
import { decodeGndCombined, decodeScene, type Scene3D } from '../engine/decode'
import { fakeGndCombined, fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import type { Ring } from '../engine/types'
import { layerColor } from '../theme/layers'
import { NEUTRAL, THEME, viaColor } from './colors'
import { buildScene, defaultZScale, sceneJMax, type BuildOptions, type Pickable } from './scene'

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

test('translucent sheets do not write depth and are ordered top to bottom; vias and loops opaque', () => {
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

test('dispose frees every geometry, material and texture created', () => {
  const s = solved()
  const r = buildScene(s, opts(s))
  const seen = new Set<{ dispose(): void }>()
  r.root.traverse(o => {
    const m = o as THREE.Mesh
    if (m.geometry) seen.add(m.geometry)
    if (m.material) { seen.add(m.material as THREE.Material); const map = (m.material as THREE.MeshBasicMaterial).map; if (map) seen.add(map) }
  })
  let n = 0
  for (const d of seen) (d as unknown as THREE.EventDispatcher<{ dispose: object }>).addEventListener('dispose', () => n++)
  r.dispose()
  expect(n).toBe(seen.size)
})

test('defaultZScale: stack about a quarter of the region width, clamped to 1..50', () => {
  const s = solved() // 10 mm region, stack 1.57 mm -> 2.5 / 1.57 = 1.6
  const stack = s.stackup.copper.at(-1)!.z_top_mm + s.stackup.copper.at(-1)!.thickness_mm
  expect(defaultZScale(s)).toBeCloseTo(Math.round(10 / 4 / stack), 9)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 1000, 1000] })).toBe(50)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 0.1, 0.1] })).toBe(1)
  expect(defaultZScale({ ...s, region_mm: [0, 0, 0, 0] })).toBe(1)
})
