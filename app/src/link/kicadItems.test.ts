import { describe, expect, it } from 'vitest'
import { decodeF32, encodeF32 } from '../engine/decode'
import type { DcVia, Finding } from '../engine/types'
import { closeUp, currentFindings, isShare, kicadLayerMapOf, mapId, mapOf, ofTree, topVias } from './kicadItems'

const seg = (uuid: string, current_a: number, from_layer = 'F.Cu', to_layer = 'In1.Cu', connected = true): DcVia => ({
  name: `via ${uuid} ${from_layer}-${to_layer}`, at_mm: [0, 0], net: 'GND', from_layer, to_layer, current_a, connected,
  limit_a: null, uuid,
})

describe('topVias', () => {
  it('lists a via once, by its segment with the most current (a through via has one segment per plane span)', () => {
    // the Kria K26 devboard: two segments of the same through via were both in the top 10 (duplicate React keys,
    // the same via twice in the table and in the KiCad selection)
    const vias = [seg('a', 2.0, 'F.Cu', 'In1.Cu'), seg('a', -3.0, 'In1.Cu', 'In2.Cu'), seg('b', 2.5), seg('c', 0.1)]
    const top = topVias(vias)
    expect(top.map((v) => v.uuid)).toEqual(['a', 'b', 'c'])
    expect(top[0].current_a).toBe(-3.0)
  })

  it('keeps n distinct vias and skips vias KiCad does not know or that carry no current', () => {
    const vias = [seg('', 9), seg('x', 8, 'F.Cu', 'B.Cu', false), seg('d', Number.NaN),
      ...Array.from({ length: 12 }, (_, i) => [seg(`v${i}`, 12 - i), seg(`v${i}`, 11.5 - i, 'In1.Cu', 'B.Cu')]).flat()]
    const top = topVias(vias, 10)
    expect(top).toHaveLength(10)
    expect(new Set(top.map((v) => v.uuid)).size).toBe(10)
    expect(top[0].uuid).toBe('v0')
  })
})

describe('current maps', () => {
  const wire = { kind: 'current' as const, layer: 'In2.Cu', x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1, values: 'AADAPw==', max: 1.5 }
  const f = (rule: string, layer: string | null, at_mm: [number, number]) => ({ id: rule, rule, severity: 'warn', title: '', why: '', fix: '', net: 'GND', layer, at_mm, parts: [], vias: [], items: [] }) as unknown as Finding

  it('names a map by kind and layer, a bare layer being the voltage drop', () => {
    expect(mapOf('In2.Cu')).toEqual({ kind: 'drop', layer: 'In2.Cu' })
    for (const kind of ['drop', 'current', 'return', 'rise', 'tree', 'tree-rise'] as const) expect(mapOf(mapId(kind, 'B.Cu'))).toEqual({ kind, layer: 'B.Cu' })
    expect([ofTree(mapId('tree-rise', 'B.Cu')), isShare(mapId('tree-rise', 'B.Cu')), isShare(mapId('tree', 'B.Cu')), isShare('B.Cu')]).toEqual([true, false, true, false])
  })

  it('draws a share against the limit itself, never against its own peak, and rings the vias and this layer’s copper', () => {
    const list = [f('COPPER-CURRENT', 'In2.Cu', [1, 1]), f('COPPER-CURRENT', 'B.Cu', [2, 2]), f('VIA-CURRENT', null, [3, 3]), f('DC-DROP', 'In2.Cu', [4, 4])]
    const m = kicadLayerMapOf(wire, list, 'sha')
    expect(m.top).toBe(1)
    expect(m.rings_mm).toEqual([[1, 1], [3, 3]])
    expect(kicadLayerMapOf({ ...wire, max: 0.1 }, [], 'sha').top).toBe(1) // cool copper stays blue
    expect(kicadLayerMapOf({ ...wire, kind: 'rise', max: 0.002 }, list, 'sha')).toMatchObject({ top: 0.002, rings_mm: [] })
  })

  it('lists a place on the shared ground once, though every rail reports it', () => {
    const g = f('VIA-CURRENT', null, [3, 3])
    expect(currentFindings([g, f('DC-DROP', null, [3, 3]), { ...g }])).toEqual([g])
  })
})

it('a close-up is the part of the map around a place, on the same copper', () => {
  const m = { x0_mm: 10, y0_mm: 20, h_mm: 1, nx: 4, ny: 3, values: encodeF32(Float32Array.from({ length: 12 }, (_, i) => i)), top: 1, sha256: 's', rings_mm: [] }
  const c = closeUp(m, [12.5, 21.5], 1)! // x 11.5 to 13.5, y 20.5 to 22.5
  expect([c.x0_mm, c.y0_mm, c.nx, c.ny]).toEqual([12, 21, 2, 2])
  expect([...decodeF32(c.values, 4)]).toEqual([6, 7, 10, 11])
  expect(closeUp(m, [100, 100], 1)).toBeNull()
})
