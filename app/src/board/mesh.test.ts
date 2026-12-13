import { describe, expect, test } from 'vitest'
import type { LayerGeometry } from '../engine/types'
import { buildLayerMesh, netIdsFor } from './mesh'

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
      { net: 'A', at: [1, 2] as [number, number], d: 0.6, drill: 0.3, layers: ['F.Cu', 'In2.Cu'] as [string, string] },
      { net: 'A', at: [3, 4] as [number, number], d: 0.8, drill: 0.4, layers: ['In1.Cu', 'B.Cu'] as [string, string] },
    ]
    const f = buildLayerMesh(geom({ layer: 'F.Cu', vias }), ids)
    expect(Array.from(f.vias)).toEqual([1, 2, expect.closeTo(0.3, 6), 1])
    const i2 = buildLayerMesh(geom({ layer: 'In2.Cu', vias }), ids)
    expect(i2.vias.length).toBe(8)
  })
})
