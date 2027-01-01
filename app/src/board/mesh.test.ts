import { describe, expect, test } from 'vitest'
import type { LayerGeometry } from '../engine/types'
import { buildLayerMesh, netIdsFor, ringsAtLeast } from './mesh'

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const geom = (over: Partial<LayerGeometry>): LayerGeometry => ({
  layer: 'F.Cu', nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [], ...over,
})

describe('mesh', () => {
  test('netIdsFor numbers from 1', () => {
    const m = netIdsFor(['A', 'B'])
    expect(m.get('A')).toBe(1)
    expect(m.get('B')).toBe(2)
  })
  test('square with a hole triangulates to 8 triangles', () => {
    const ids = netIdsFor(['N'])
    const m = buildLayerMesh(geom({ nets: { N: [{ outer: sq(0, 0, 10, 10), holes: [sq(3, 3, 7, 7)] }] } }), ids)
    expect(m.indices.length).toBe(24)
    expect(m.positions.length).toBe(16)
    expect(m.netId.length).toBe(8)
    expect(Array.from(m.netId).every((v) => v === ids.get('N'))).toBe(true)
    let area = 0
    for (let i = 0; i < m.indices.length; i += 3) {
      const [a, b, c] = [0, 1, 2].map((k) => m.indices[i + k] * 2)
      area += Math.abs((m.positions[b] - m.positions[a]) * (m.positions[c + 1] - m.positions[a + 1]) -
        (m.positions[c] - m.positions[a]) * (m.positions[b + 1] - m.positions[a + 1])) / 2
    }
    expect(area).toBeCloseTo(100 - 16, 9)
  })
  test('rings of several nets keep their own ids and index offsets', () => {
    const ids = netIdsFor(['A', 'B'])
    const m = buildLayerMesh(geom({ nets: {
      A: [{ outer: sq(0, 0, 1, 1), holes: [] }],
      B: [{ outer: sq(5, 5, 6, 6), holes: [] }],
    } }), ids)
    expect(m.indices.length).toBe(12)
    expect(Math.max(...m.indices)).toBe(7)
    expect(Array.from(m.netId)).toEqual([1, 1, 1, 1, 2, 2, 2, 2])
  })
  test('unknown net gets id 0; empty geometry gives empty buffers', () => {
    const m = buildLayerMesh(geom({ nets: { X: [{ outer: sq(0, 0, 1, 1), holes: [] }] } }), new Map())
    expect(Array.from(m.netId)).toEqual([0, 0, 0, 0])
    expect(buildLayerMesh(geom({}), new Map()).indices.length).toBe(0)
  })
  test('vias are x, y, r, netId and only those spanning the layer', () => {
    const ids = netIdsFor(['A'])
    const vias = [
      { net: 'A', at: [1, 2] as [number, number], d: 0.6, drill: 0.3, layers: ['F.Cu', 'In2.Cu'] as [string, string], uuid: '' },
      { net: 'A', at: [3, 4] as [number, number], d: 0.8, drill: 0.4, layers: ['In1.Cu', 'B.Cu'] as [string, string], uuid: '' },
    ]
    const f = buildLayerMesh(geom({ layer: 'F.Cu', vias }), ids)
    expect(Array.from(f.vias)).toEqual([1, 2, expect.closeTo(0.3, 6), 1])
    const i2 = buildLayerMesh(geom({ layer: 'In2.Cu', vias }), ids)
    expect(i2.vias.length).toBe(8)
  })
  test('pour rings (those holding a zone fill) come after the rest; signalCount counts the indices before them', () => {
    const ids = netIdsFor(['GND', 'SIG'])
    // GND: a pour (0..10 x 0..10, unioned with a pad sticking out) and a separate pad island; SIG: one track
    const pour = [[0, 0], [10, 0], [10, 10], [5, 10], [5, 12], [4, 12], [4, 10], [0, 10]] as [number, number][]
    const m = buildLayerMesh(geom({
      nets: {
        GND: [{ outer: pour, holes: [sq(2, 2, 3, 3)] }, { outer: sq(20, 0, 21, 1), holes: [] }],
        SIG: [{ outer: sq(12, 0, 13, 5), holes: [] }],
      },
      // fractured fill: the hole turned into a notch with a 0.1 um slit to the top edge
      zones: [{ net: 'GND', rings: [[[0, 0], [2, 0], [2, 2], [3, 2], [3, 3], [2.00005, 3], [2.00005, 0], [10, 0], [10, 10], [0, 10]]] }],
    }), ids)
    expect(m.signalCount).toBe(12) // GND island (2 triangles) + SIG track (2 triangles)
    const head = Array.from(m.indices.slice(0, m.signalCount)).map((i) => m.netId[i])
    expect(new Set(head)).toEqual(new Set([1, 2]))
    const tail = Array.from(m.indices.slice(m.signalCount)).map((i) => m.netId[i])
    expect(tail.length).toBeGreaterThan(0)
    expect(new Set(tail)).toEqual(new Set([1]))
    // every pour index points into the pour ring's vertices (the island's x is 20..21, the track's 12..13)
    for (const i of m.indices.slice(m.signalCount)) expect(m.positions[i * 2]).toBeLessThanOrEqual(10)
  })
  test('without zones every ring is signal copper', () => {
    const m = buildLayerMesh(geom({ nets: { A: [{ outer: sq(0, 0, 1, 1), holes: [] }] } }), netIdsFor(['A']))
    expect(m.signalCount).toBe(m.indices.length)
  })
  test('signal rings come thickest first, with their thickness, triangle ends and outline segments (I10)', () => {
    const ids = netIdsFor(['T', 'P'])
    const m = buildLayerMesh(geom({ nets: {
      T: [{ outer: sq(0, 0, 10, 0.1), holes: [] }, { outer: sq(0, 5, 10, 5.4), holes: [] }], // 0.1 and 0.4 mm traces
      P: [{ outer: sq(20, 20, 22, 22), holes: [] }], // a 2 mm square pad
    } }), ids)
    // 2 area / perimeter: a trace's width, half a square's side
    const w = Array.from(m.signalWidths!)
    expect(w).toHaveLength(3)
    expect(w[0]).toBeCloseTo(1, 5); expect(w[1]).toBeCloseTo(8 / 20.8, 5); expect(w[2]).toBeCloseTo(2 / 20.2, 5)
    expect(Array.from(m.signalEnds!)).toEqual([6, 12, 18]); expect(m.signalCount).toBe(18)
    expect(m.netId[m.indices[0]]).toBe(ids.get('P')) // the pad is drawn first
    // one segment per ring edge (index pairs), in the same ring order
    expect(Array.from(m.outlineEnds!)).toEqual([8, 16, 24])
    const seg = (k: number) => [m.outline![2 * k], m.outline![2 * k + 1]].map((i) => [m.positions[2 * i], m.positions[2 * i + 1]])
    expect(seg(0)).toEqual([[20, 20], [22, 20]])
    expect(seg(11)).toEqual([[0, 0.10000000149011612], [0, 0]].map(([x, y]) => [x, Math.fround(y)]))
  })
  test('pour rings have no thickness entry: they are never drawn over the heatmap', () => {
    const ids = netIdsFor(['N'])
    const m = buildLayerMesh(geom({ nets: { N: [{ outer: sq(0, 0, 10, 10), holes: [] }] }, zones: [{ net: 'N', rings: [sq(0, 0, 10, 10)] }] }), ids)
    expect(m.signalCount).toBe(0); expect(m.signalWidths!.length).toBe(0); expect(m.outline!.length).toBe(0)
  })
  test('a trace with a teardrop is drawn as a trace, not as a pour', () => {
    const m = buildLayerMesh(geom({
      nets: { N: [{ outer: sq(0, 0, 10, 1), holes: [] }] }, teardrops: [{ net: 'N', rings: [sq(8, 0, 10, 1)] }],
    }), netIdsFor(['N']))
    expect(m.signalCount).toBe(6)
  })
  test('ringsAtLeast counts the rings at least w thick in a thickest-first list', () => {
    const w = Float32Array.of(1, 0.5, 0.5, 0.1)
    expect([2, 1, 0.75, 0.5, 0.3, 0.1, 0].map((x) => ringsAtLeast(w, x))).toEqual([0, 1, 1, 3, 3, 4, 4])
    expect(ringsAtLeast(new Float32Array(0), 1)).toBe(0)
  })
})
