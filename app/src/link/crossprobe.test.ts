import { buildIndex, fromKicad, toKicad } from './crossprobe'
import type { LayerGeometry, Footprint } from '../engine/types'
import type { SelectionItem } from './types'

const U = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const fp = (ref: string, uuid: string): Footprint => ({ ref, value: '', lib_id: '', layer: 'F.Cu', at_mm: [0, 0], angle_deg: 0, bbox_mm: [0, 0, 1, 1], uuid })
const via = (net: string, uuid: string) => ({ net, at: [1, 1] as [number, number], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] as [string, string], uuid })
const lg = (layer: string, o: Partial<LayerGeometry>): LayerGeometry => ({ layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [], ...o })
const vias = [via('VDD', U(10)), via('GND', U(11))]
const geometry = {
  'F.Cu': lg('F.Cu', {
    vias, pads: [{ ref: 'U1', number: '1', net: 'VDD', poly: [], uuid: U(20) }],
    tracks: [{ net: 'GND', start: [0, 0], end: [1, 0], width: 0.2, uuid: U(21) }],
    arcs: [{ net: 'DQ0', points: [], width: 0.2, uuid: U(22) }],
    zones: [{ net: 'VDD', rings: [] }],
  }),
  'In1.Cu': lg('In1.Cu', { vias, zones: [{ net: 'GND', rings: [] }, { net: 'VDD', rings: [] }] }),
}
const idx = buildIndex(geometry, [fp('U1', U(1)), fp('C5', U(2)), fp('X9', '')])
const item = (kind: SelectionItem['kind'], uuid: string, o: Partial<SelectionItem> = {}): SelectionItem => ({ kind, uuid, net: '', ref: '', layer: '', ...o })

test('part selection maps to its footprint uuid', () => {
  const r = toKicad({ nets: [], parts: ['C5', 'U1'], zones: [], vias: [], isolate: false }, idx)
  expect(r).toEqual({ uuids: [U(2), U(1)], zones: [], nets: [] })
})

test('a part without a footprint uuid is dropped', () => {
  expect(toKicad({ nets: [], parts: ['X9', 'NOPE'], zones: [], vias: [], isolate: false }, idx).uuids).toEqual([])
})

test('via selection maps to its uuid', () => {
  const r = toKicad({ nets: ['VDD'], parts: [], zones: [], vias: ['1'], isolate: true }, idx)
  expect(r).toEqual({ uuids: [U(11)], zones: [], nets: ['VDD'] })
})

test('zone selection maps to net and layer', () => {
  const r = toKicad({ nets: [], parts: [], zones: ['In1.Cu#0', 'In1.Cu#1', 'F.Cu#0', 'gone#4'], vias: [], isolate: false }, idx)
  expect(r.zones).toEqual([{ net: 'GND', layer: 'In1.Cu' }, { net: 'VDD', layer: 'In1.Cu' }, { net: 'VDD', layer: 'F.Cu' }])
})

test('kicad footprint selects its part', () => {
  expect(fromKicad([item('footprint', U(2), { ref: 'C5' })], idx)).toMatchObject({ parts: ['C5'] })
})

test('kicad pad selects its net', () => {
  expect(fromKicad([item('pad', U(20), { net: 'VDD' }), item('track', U(21), { net: 'GND' }), item('arc', U(22), { net: 'DQ0' })], idx))
    .toEqual({ nets: ['VDD', 'GND', 'DQ0'], parts: [], zones: [], vias: [], isolate: false })
})

test('kicad via selects its via id', () => {
  expect(fromKicad([item('via', U(11), { net: 'GND' })], idx)).toMatchObject({ vias: ['1'], nets: [] })
})

test('kicad zone selects that zone', () => {
  expect(fromKicad([item('zone', U(30), { net: 'VDD', layer: 'In1.Cu' })], idx)).toMatchObject({ zones: ['In1.Cu#1'] })
  expect(fromKicad([item('zone', U(30), { net: 'VDD', layer: 'F.Cu' }), item('zone', U(31), { net: 'GND', layer: 'F.Cu' })], idx).zones).toEqual(['F.Cu#0'])
})

test('a kicad teardrop selects its net, not a pour', () => {
  const g = buildIndex({ 'F.Cu': lg('F.Cu', { teardrops: [{ net: 'SIG', rings: [] }] }) }, [])
  expect(fromKicad([item('zone', U(30), { net: 'SIG', layer: 'F.Cu' })], g)).toMatchObject({ nets: ['SIG'], zones: [] })
})

test('unknown uuids are dropped', () => {
  expect(fromKicad([item('footprint', U(99), { ref: 'Q1' }), item('pad', U(98), { net: 'VDD' }), item('via', U(97)), item('other', U(96)),
    item('zone', U(95), { net: 'NONE', layer: 'F.Cu' })], idx)).toEqual({ nets: [], parts: [], zones: [], vias: [], isolate: false })
})
