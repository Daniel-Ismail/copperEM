import { decodeScene, type Scene3D } from '../engine/decode'
import { fakeScene, FAKE_RAIL } from '../engine/fakeTransport'
import type { Finding, SceneVia, SceneViaSegment } from '../engine/types'
import { flashIndices, gapLabels, loopLabels, topViaLabels } from './labels'

const solved = (): Scene3D => decodeScene(fakeScene({ board_id: 'b1', rail: FAKE_RAIL, dc_job_id: 'j1' }))
const notAdjacent = (layer: string): Finding => ({
  id: 'PDN-001', severity: 'warn', rule: 'PLANE-NOT-ADJACENT', title: 'VDD plane not next to its GND plane', why: 'w', fix: 'f',
  net: 'VDD', layer, at_mm: null, f_hz: null, value: '1.1 mm', limit: 'adjacent layers', parts: [], vias: [], items: [],
})

test('a gap label between each pair of drawn layers: thickness and material, at the middle of the gap', () => {
  const g = gapLabels(solved(), 'VDD')
  expect(g.map(x => [x.upper, x.lower, x.text, x.amber])).toEqual([
    ['F.Cu', 'In1.Cu', '0.2 mm (FR-4)', false],
    ['In1.Cu', 'In2.Cu', '1.065 mm (FR-4 / core)', false],
  ])
  expect(g[0].depthMm).toBeCloseTo(0.035 + 0.1, 9)
  expect(g[0].thicknessMm).toBeCloseTo(0.2, 9)
})

test('layers without copper of the two nets are not drawn but counted in the gap label', () => {
  const s = solved()
  const scene: Scene3D = { ...s, layers: s.layers.filter(l => l.name !== 'In1.Cu') }
  const [g] = gapLabels(scene, 'VDD')
  expect([g.upper, g.lower]).toEqual(['F.Cu', 'In2.Cu'])
  expect(g.thicknessMm).toBeCloseTo(0.2 + 0.0175 + 1.065, 9)
  expect(g.text).toBe('1.283 mm (FR-4, FR-4 / core) · 1 layer between')
})

test('PLANE-NOT-ADJACENT turns the gaps between the rail plane and its nearest reference layer amber', () => {
  const s = solved()
  // the rail plane on In2.Cu; its nearest GND copper is on In1.Cu (adjacent in the scene, a layer apart on the board)
  const g = gapLabels({ ...s, findings: [notAdjacent('In2.Cu')] }, 'VDD')
  expect(g.map(x => x.amber)).toEqual([false, true])
  // a dielectric without a material reads as thickness alone
  const withB: Scene3D = { ...s, layers: [...s.layers, { name: 'B.Cu', nets: { GND: { rings: [], j: null } } }] }
  expect(gapLabels(withB, 'VDD')[2].text).toBe('0.2 mm')
})

const seg = (current_a: number | null, limit_a: number | null, z0 = 0, z1 = 1): SceneViaSegment =>
  ({ from: 'F.Cu', to: 'In1.Cu', z0_mm: z0, z1_mm: z1, current_a, connected: current_a === null ? null : true, limit_a })
const via = (name: string, at: [number, number]): SceneVia => ({ name, net: 'VDD', at_mm: at, drill_mm: 0.3, segments: [] })

test('the top 5 vias by % of limit are labelled `via 41: 1.9 A (92 %)`, one label per via at its top', () => {
  const inst = [
    ...[0.1, 0.5, 0.92, 0.3, 1.4, 0.7, 0.2].map((pct, k) => ({ via: via(`via ${k}`, [k, 0]), segment: seg(pct * 2, 2, 0.5, 1.5), pct })),
    { via: via('via 4', [4, 0]), segment: seg(-0.2, 2, 0.1, 0.5), pct: 0.1 }, // a second segment of via 4
    { via: via('via 9', [9, 0]), segment: seg(null, 2), pct: null }, // unsolved: never labelled
  ]
  inst[2].segment = seg(1.84, 2, 0.5, 1.5)
  const l = topViaLabels(inst)
  expect(l.map(x => x.text)).toEqual(['via 4: 2.8 A (140 %)', 'via 2: 1.8 A (92 %)', 'via 5: 1.4 A (70 %)', 'via 1: 1 A (50 %)', 'via 3: 0.6 A (30 %)'])
  expect(l[0].at).toEqual([4, 0]); expect(l[0].depthMm).toBe(0.1) // the shallowest end of the via
  expect(l[0].over).toBe(true); expect(l[1].over).toBe(false)
  expect(topViaLabels(inst, 2)).toHaveLength(2)
})

test('a near-zero via current reads "≈0 A", not "4e-13 A"', () => {
  const l = topViaLabels([{ via: via('via 7', [0, 0]), segment: seg(4e-13, 2), pct: 2e-13 }])
  expect(l[0].text).toBe('via 7: ≈0 A (0 %)')
})

test('flash: the instances over 100 % of their limit; none without currents', () => {
  const inst = [0.2, 1.01, 1, null, 3].map((pct, k) => ({ via: via(`via ${k}`, [k, 0]), segment: seg(1, 1), pct }))
  expect(flashIndices(inst)).toEqual([1, 4])
  expect(flashIndices(inst.map(i => ({ ...i, pct: null })))).toEqual([])
})

test('decap loop labels: computed mounting L in pH; a fallback when the record has an error; "(not used in PDN)" when off', () => {
  const s = solved()
  const c1 = s.decaps[0]
  const scene: Scene3D = {
    ...s,
    decaps: [
      { ...c1, mount: { ...c1.mount, used_in_pdn: true } },
      { ...c1, ref: 'C2', mount: { ...c1.mount, ref: 'C2', mount_h: null, path_mm: null, error: 'not locally connected: nearest via 11.0 mm away (limit 10 mm)', used_in_pdn: false } },
      { ...c1, ref: 'C3', mount: { ...c1.mount, ref: 'C3', mount_h: 4.567e-10, used_in_pdn: false } },
    ],
  }
  const l = loopLabels(scene)
  expect(l.map(x => [x.name, x.text, x.fallback])).toEqual([
    ['C1', 'C1: 320 pH', false],
    ['C2', 'C2: fallback (not used in PDN)', true],
    ['C3', 'C3: 457 pH (not used in PDN)', false],
  ])
  expect(l[1].title).toContain('not locally connected')
  // placed at the rail pad's end of the loop; without a loop, at the middle of the pads on their layer
  expect(l[0].at).toEqual([1.75, 2]); expect(l[0].depthMm).toBe(0)
  expect(l[1].at[0]).toBeCloseTo(2.25, 6); expect(l[1].at[1]).toBeCloseTo(2, 6)
})
