import * as THREE from 'three'
import { decodeScene, type Scene3D } from '../engine/decode'
import { fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import { buildScene, sceneJMax, type BuildOptions } from './scene'
import { CLICK_PX, hoverTip, isClick, pick, toPick3d } from './pick'
import { jAt, jLookup, maxJ } from './jgrid'

const solved = (): Scene3D => decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL, dc_job_id: 'j1' }))
const opts = (s: Scene3D, o: Partial<BuildOptions> = {}): BuildOptions => ({
  rail: 'VDD', zScale: 8, show: { current: true, return: true, loops: true }, returnMode: 'rail', peeled: [],
  jMax: sceneJMax(s, 'VDD'), ...o,
})
/** A ray straight down onto board point (x, y) mm, from well above the stack. */
const down = (x: number, y: number) => new THREE.Ray(new THREE.Vector3(x, -y, 50), new THREE.Vector3(0, 0, -1))

test('a ray through a known via barrel returns that via instance and segment', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  // via 2 at (8, 8): F.Cu -> In1.Cu, then In1.Cu -> In2.Cu; from above the first barrel met is the top one
  const h = pick(down(8, 8), b.pickables)
  expect(h?.kind).toBe('via')
  if (h?.kind !== 'via') throw new Error('not a via')
  expect(h.via.name).toBe('via 2')
  expect(h.segment.from).toBe('F.Cu')
  expect(h.pct).toBeCloseTo(2.0 / 1.4, 9)
  // a ray from the side at the second barrel's depth hits that one
  const seg = s.vias.find(v => v.name === 'via 2')!.segments[1]
  const z = -((seg.z0_mm + seg.z1_mm) / 2) * 8
  const side = pick(new THREE.Ray(new THREE.Vector3(8, -30, z), new THREE.Vector3(0, 1, 0)), b.pickables.filter(p => p.kind === 'via'))
  expect(side?.kind === 'via' && side.segment.from).toBe('In1.Cu')
  b.dispose()
})

test('a ray through a sheet returns its layer and net and J equal to the grid cell under the hit', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  // (6, 6): no F.Cu copper there, so the first sheet is In1.Cu GND; grid h 2.5 -> cell (2, 2)
  const h = pick(down(6, 6), b.pickables)
  expect(h?.kind).toBe('sheet')
  if (h?.kind !== 'sheet') throw new Error('not a sheet')
  expect([h.layer, h.net, h.role]).toEqual(['In1.Cu', 'GND', 'return'])
  const g = s.layers[1].nets.GND.j!
  expect(h.j).toBe(g.a_per_mm[2 * g.grid.nx + 2])
  expect(h.at[0]).toBeCloseTo(6, 6)
  expect(h.at[1]).toBeCloseTo(6, 6)
  expect(h.maxJ).toBe(maxJ(g))
  b.dispose()
})

test('a ray onto a decap loop tube returns the decap; thin objects win over the sheet in front of them', () => {
  const s = solved()
  const b = buildScene(s, opts(s, { loopRadius: 0.05 }))
  b.root.updateMatrixWorld(true)
  // C1's rail path runs (1.75, 2) -> (3, 2) on F.Cu, under the F.Cu VDD strip
  const h = pick(down(2.4, 2), b.pickables)
  expect(h?.kind).toBe('decap')
  if (h?.kind === 'decap') expect([h.ref, h.mount.mount_h]).toEqual(['C1', 3.2e-10])
  b.dispose()
})

test('a ray that meets nothing, and hidden objects, give null', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  expect(pick(down(40, 40), b.pickables)).toBeNull()
  for (const p of b.pickables) p.object.visible = false
  expect(pick(down(6, 6), b.pickables)).toBeNull()
  b.dispose()
})

test('jAt: the cell under a point, null off the grid or on a NaN cell', () => {
  const j = { grid: { x0_mm: 1, y0_mm: 2, h_mm: 1, nx: 2, ny: 2 }, a_per_mm: new Float32Array([1, 2, 3, NaN]) }
  expect(jAt(j, 1.5, 2.5)).toBe(1)
  expect(jAt(j, 2.5, 2.5)).toBe(2)
  expect(jAt(j, 1.5, 3.5)).toBe(3)
  expect(jAt(j, 2.5, 3.5)).toBeNull()
  expect(jAt(j, 0.5, 2.5)).toBeNull()
  expect(jAt(j, 3.5, 2.5)).toBeNull()
  expect(maxJ(j)).toBe(3)
})

test('a click is a press and release within CLICK_PX: a drag never picks', () => {
  expect(isClick({ x: 10, y: 10 }, { x: 10 + CLICK_PX - 1, y: 10 })).toBe(true)
  expect(isClick({ x: 10, y: 10 }, { x: 10 + CLICK_PX + 1, y: 10 })).toBe(false)
})

test('hover tip: J on a sheet, I and % on a via, L on a decap; uncoloured values say why', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  const sheet = pick(down(6, 6), b.pickables)!
  const t = hoverTip(sheet, { stale: false })
  expect(t.title).toBe('In1.Cu · GND')
  expect(t.lines.join(' ')).toMatch(/\|J\| \d+\.\d+ A\/mm/)
  const via = pick(down(8, 8), b.pickables)!
  const tv = hoverTip(via, { stale: false })
  expect(tv.title).toBe('via 2')
  expect(tv.lines.join(' ')).toContain('2.00 A')
  expect(tv.lines.join(' ')).toContain('limit 1.40 A (143 %)')
  expect(hoverTip(via, { stale: true }).lines.some(l => typeof l !== 'string' && l.tags.includes('STALE'))).toBe(true)
  const decap = pick(down(2.4, 2), b.pickables)!
  expect(hoverTip(decap, { stale: false }).lines.join(' ')).toContain('320 pH')
  b.dispose()
  // unsolved: the sheet says so, no number
  const u = decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL }))
  const bu = buildScene(u, opts(u))
  bu.root.updateMatrixWorld(true)
  const tu = hoverTip(pick(down(6, 6), bu.pickables)!, { stale: false })
  expect(tu.lines.join(' ')).toContain('not solved')
  bu.dispose()
})

test('hover tip: a cell without copper (NaN) says "no copper", off the grid says so, "all rails" marks the combined return', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  const sheet = pick(down(6, 6), b.pickables)!
  if (sheet.kind !== 'sheet') throw new Error('not a sheet')
  const txt = (h: typeof sheet, o: { stale: boolean; returnAll?: boolean } = { stale: false }) => hoverTip(h, o).lines.map(l => typeof l === 'string' ? l : l.text).join(' | ')
  expect(txt({ ...sheet, j: null, cell: 'nocopper' })).toContain('no copper')
  expect(txt({ ...sheet, j: null, cell: 'off' })).toContain('outside the solved grid')
  expect(txt({ ...sheet, j: null, cell: 'off' })).not.toContain('no copper')
  expect(txt({ ...sheet, j: 1.5, cell: 'value' }, { stale: false, returnAll: true })).toMatch(/\|J\| 1\.50 A\/mm · all rails/)
  expect(txt({ ...sheet, j: 1.5, cell: 'value', role: 'return' }, { stale: false, returnAll: false })).not.toContain('all rails')
  expect(txt({ ...sheet, j: 1.5, cell: 'value', role: 'rail' }, { stale: false, returnAll: true })).not.toContain('all rails')
  expect(sheet.cell).toBe('value')
  b.dispose()
})

test('jLookup tells a NaN cell from off the grid', () => {
  const j = { grid: { x0_mm: 1, y0_mm: 2, h_mm: 1, nx: 2, ny: 2 }, a_per_mm: new Float32Array([1, 2, 3, NaN]) } as unknown as Parameters<typeof jAt>[0]
  expect(jLookup(j, 2.5, 3.5)).toEqual({ kind: 'nocopper' })
  expect(jLookup(j, 9, 9)).toEqual({ kind: 'off' })
  expect(jLookup(j, 1.5, 2.5)).toEqual({ kind: 'value', v: 1 })
})

test('toPick3d: the selection reference of each kind', () => {
  const s = solved()
  const b = buildScene(s, opts(s))
  b.root.updateMatrixWorld(true)
  expect(toPick3d(pick(down(8, 8), b.pickables)!)).toEqual({ kind: 'via', name: 'via 2', net: 'VDD', at: [8, 8] })
  expect(toPick3d(pick(down(6, 6), b.pickables)!)).toEqual({ kind: 'sheet', layer: 'In1.Cu', net: 'GND' })
  expect(toPick3d(pick(down(2.4, 2), b.pickables)!)).toEqual({ kind: 'decap', ref: 'C1' })
  b.dispose()
})
