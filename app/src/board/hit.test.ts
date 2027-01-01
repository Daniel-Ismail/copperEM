import { describe, expect, test } from 'vitest'
import type { Footprint, LayerGeometry } from '../engine/types'
import { HitIndex, hitIndexFor } from './hit'

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const geom = (layer: string, over: Partial<LayerGeometry> = {}): LayerGeometry => ({
  layer, nets: {}, tracks: [], vias: [], pads: [], zones: [], arcs: [], ...over,
})
const fp = (ref: string, layer: string, bbox: [number, number, number, number]): Footprint => ({
  ref, value: '', lib_id: '', layer, at_mm: [bbox[0], bbox[1]], angle_deg: 0, bbox_mm: bbox, uuid: '',
})
const track = { net: 'A', start: [0, 5] as [number, number], end: [10, 5] as [number, number], width: 0.2, uuid: '' }
const via = (l: [string, string]) => ({ net: 'A', at: [30, 30] as [number, number], d: 1, drill: 0.5, layers: l, uuid: '' })

function basic() {
  return new HitIndex(
    { 'F.Cu': geom('F.Cu', { tracks: [track], zones: [{ net: 'B', rings: [sq(0, 0, 20, 10)] }] }) },
    [fp('U1', 'F.Cu', [12, 0, 14, 4])],
  )
}

describe('hit', () => {
  test('hit priority and tolerance', () => {
    const idx = basic()
    expect(idx.hit('F.Cu', 5, 5.05, 0.05)?.kind).toBe('track')
    expect(idx.hit('F.Cu', 5, 7, 0.05)).toMatchObject({ kind: 'zone', net: 'B', id: 'F.Cu#0', layer: 'F.Cu' })
    expect(idx.hit('F.Cu', 13, 2, 0.05)).toMatchObject({ kind: 'part', ref: 'U1' })
    expect(idx.hit('F.Cu', 50, 50, 0.05)).toBeNull()
  })
  test('parts are hit on any layer when their side is listed', () => {
    const idx = new HitIndex(
      { 'F.Cu': geom('F.Cu'), 'In2.Cu': geom('In2.Cu', { zones: [{ net: 'B', rings: [sq(0, 0, 20, 10)] }] }) },
      [fp('U1', 'F.Cu', [12, 0, 14, 4])],
    )
    expect(idx.hit('In2.Cu', 13, 2, 0.05, { partSides: ['F.Cu'] })).toMatchObject({ kind: 'part', ref: 'U1' })
    expect(idx.hit('In2.Cu', 13, 2, 0.05)?.kind).toBe('zone')
    expect(idx.hit('In2.Cu', 13, 2, 0.05, { partSides: ['B.Cu'] })?.kind).toBe('zone')
    expect(idx.hit('In2.Cu', 5, 7, 0.05, { partSides: ['F.Cu'] })).toMatchObject({ kind: 'zone', net: 'B' })
  })
  test('tolerance widens the track half-width', () => {
    const idx = basic()
    expect(idx.hit('F.Cu', 5, 5.3, 0.05)?.kind).toBe('zone')
    expect(idx.hit('F.Cu', 5, 5.3, 0.25)).toMatchObject({ kind: 'track', net: 'A', layer: 'F.Cu', index: 0 })
    expect(idx.hit('F.Cu', 10.1, 5, 0.05)?.kind).toBe('track')
  })
  test('arcs hit as tracks, indexed after the straight tracks', () => {
    const idx = new HitIndex({ 'F.Cu': geom('F.Cu', { tracks: [track], arcs: [{ net: 'C', width: 0.2, points: [[0, 20], [5, 22], [10, 20]], uuid: '' }] }) }, [])
    expect(idx.hit('F.Cu', 2.5, 21, 0.05)).toMatchObject({ kind: 'track', net: 'C', index: 1 })
  })
  test('pad beats part and zone; the part still hits beside the pad', () => {
    const idx = new HitIndex(
      { 'F.Cu': geom('F.Cu', {
        pads: [{ ref: 'U1', number: '3', net: 'A', poly: sq(12, 0, 13, 1), uuid: '' }],
        zones: [{ net: 'B', rings: [sq(0, 0, 20, 10)] }],
      }) },
      [fp('U1', 'F.Cu', [11, -1, 15, 4])],
    )
    expect(idx.hit('F.Cu', 12.5, 0.5, 0)).toEqual({ kind: 'pad', ref: 'U1', number: '3', net: 'A', layer: 'F.Cu' })
    expect(idx.hit('F.Cu', 14, 2, 0)).toMatchObject({ kind: 'part', ref: 'U1' })
  })
  test('zone uses even-odd, so a nested ring is a hole', () => {
    const idx = new HitIndex({ 'F.Cu': geom('F.Cu', { zones: [{ net: 'B', rings: [sq(0, 0, 10, 10), sq(4, 4, 6, 6)] }] }) }, [])
    expect(idx.hit('F.Cu', 1, 1, 0)?.kind).toBe('zone')
    expect(idx.hit('F.Cu', 5, 5, 0)).toBeNull()
  })
  test('zone ids use the index in that layer array', () => {
    const idx = new HitIndex({ 'In1.Cu': geom('In1.Cu', { zones: [
      { net: 'P', rings: [sq(0, 0, 5, 5)] }, { net: 'Q', rings: [sq(10, 10, 15, 15)] },
    ] }) }, [])
    expect(idx.hit('In1.Cu', 12, 12, 0)).toMatchObject({ kind: 'zone', id: 'In1.Cu#1', net: 'Q' })
    expect(idx.zoneBox('In1.Cu#1')).toEqual({ x0: 10, y0: 10, x1: 15, y1: 15 })
    expect(idx.zoneBox('In1.Cu#5')).toBeNull()
    expect(idx.zoneBox('nope')).toBeNull()
  })
  test('parts hit only on their own side, never on inner layers', () => {
    const idx = new HitIndex(
      { 'F.Cu': geom('F.Cu'), 'In1.Cu': geom('In1.Cu'), 'B.Cu': geom('B.Cu') },
      [fp('U1', 'F.Cu', [0, 0, 5, 5]), fp('U2', 'B.Cu', [10, 0, 15, 5])],
    )
    expect(idx.hit('F.Cu', 2, 2, 0)).toMatchObject({ kind: 'part', ref: 'U1' })
    expect(idx.hit('B.Cu', 2, 2, 0)).toBeNull()
    expect(idx.hit('B.Cu', 12, 2, 0)).toMatchObject({ kind: 'part', ref: 'U2' })
    expect(idx.hit('F.Cu', 12, 2, 0)).toBeNull()
    expect(idx.hit('In1.Cu', 2, 2, 0)).toBeNull()
  })
  test('vias hit only on layers they span, tolerance widens the radius, via beats track', () => {
    const g = (l: string, t = false) => geom(l, { vias: [via(['F.Cu', 'In2.Cu'])], tracks: t ? [{ ...track, start: [25, 30] as [number, number], end: [35, 30] as [number, number] }] : [] })
    const idx = new HitIndex({ 'F.Cu': g('F.Cu', true), 'In1.Cu': g('In1.Cu'), 'In2.Cu': g('In2.Cu'), 'In3.Cu': g('In3.Cu'), 'B.Cu': g('B.Cu') }, [])
    expect(idx.hit('F.Cu', 30, 30, 0)).toEqual({ kind: 'via', net: 'A', index: 0 })
    expect(idx.hit('In1.Cu', 30.55, 30, 0.1)).toMatchObject({ kind: 'via' })
    expect(idx.hit('In1.Cu', 30.7, 30, 0.1)).toBeNull()
    expect(idx.hit('In2.Cu', 30, 30, 0)?.kind).toBe('via')
    expect(idx.hit('In3.Cu', 30, 30, 0)).toBeNull()
    expect(idx.hit('B.Cu', 30, 30, 0)).toBeNull()
  })
  test('through via spans every layer', () => {
    const g = (l: string) => geom(l, { vias: [via(['F.Cu', 'B.Cu'])] })
    const idx = new HitIndex({ 'F.Cu': g('F.Cu'), 'In1.Cu': g('In1.Cu'), 'B.Cu': g('B.Cu') }, [])
    for (const l of ['F.Cu', 'In1.Cu', 'B.Cu']) expect(idx.hit(l, 30, 30, 0)?.kind).toBe('via')
  })
  test('unknown layer gives null', () => {
    expect(basic().hit('X.Cu', 5, 5, 1)).toBeNull()
  })
  test('netBox covers copper, tracks, vias and pads of the net', () => {
    const idx = new HitIndex({
      'F.Cu': geom('F.Cu', {
        nets: { A: [{ outer: sq(0, 0, 4, 2), holes: [] }] },
        pads: [{ ref: 'U1', number: '1', net: 'A', poly: sq(8, 8, 9, 9), uuid: '' }],
      }),
    }, [])
    expect(idx.netBox('A')).toEqual({ x0: 0, y0: 0, x1: 9, y1: 9 })
    expect(idx.netBox('Z')).toBeNull()
  })
  test('hit query stays fast on 10k segments', () => {
    let s = 12345
    const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32)
    const tracks = Array.from({ length: 10_000 }, (_, i) => {
      const x = rnd() * 200, y = rnd() * 150
      return { net: `N${i % 50}`, start: [x, y] as [number, number], end: [x + rnd() * 3, y + rnd() * 3] as [number, number], width: 0.15, uuid: '' }
    })
    const idx = new HitIndex({ 'F.Cu': geom('F.Cu', { tracks }) }, [])
    idx.hit('F.Cu', 1, 1, 0.05)
    const t0 = performance.now()
    for (let i = 0; i < 1000; i++) idx.hit('F.Cu', rnd() * 200, rnd() * 150, 0.05)
    expect((performance.now() - t0) / 1000).toBeLessThan(1)
  })
  // Traces over the heatmap (R35): other layers' tracks and pads are drawn above the active (heat) layer, so they are hit
  // first, in draw order: vias, then the layers above (front to back), then the active layer itself.
  describe('layers drawn above the active one', () => {
    const at = (x: number, y: number): [number, number] => [x, y]
    const stack = () => new HitIndex({
      'F.Cu': geom('F.Cu', {
        tracks: [{ net: 'DDR', start: at(0, 5), end: at(20, 5), width: 0.2, uuid: '' }],
        pads: [{ ref: 'U1', number: '1', net: 'SIG', poly: sq(30, 4, 32, 6), uuid: '' }],
        vias: [{ net: 'B', at: at(40, 5), d: 1, drill: 0.5, layers: ['F.Cu', 'In1.Cu'], uuid: '' }],
      }),
      'In1.Cu': geom('In1.Cu', {
        tracks: [{ net: 'IN1', start: at(10, 0), end: at(10, 10), width: 0.2, uuid: '' }],
        zones: [{ net: 'GND', rings: [sq(50, 0, 60, 10)] }],
      }),
      'In2.Cu': geom('In2.Cu', {
        tracks: [{ net: 'PLANE_T', start: at(0, 5), end: at(20, 5), width: 0.2, uuid: '' }],
        zones: [{ net: 'VDD', rings: [sq(0, 0, 70, 10)] }],
      }),
    }, [fp('U1', 'F.Cu', [29, 3, 33, 7])])
    const above = ['F.Cu', 'In1.Cu']

    test('a track of a layer above wins over the active layer copper under it', () => {
      const idx = stack()
      expect(idx.hit('In2.Cu', 5, 5, 0.05, { above })).toEqual({ kind: 'track', net: 'DDR', layer: 'F.Cu', index: 0 })
      expect(idx.hit('In2.Cu', 5, 5.05, 0.05)).toMatchObject({ kind: 'track', net: 'PLANE_T', layer: 'In2.Cu' }) // none above: unchanged
      expect(idx.hit('In2.Cu', 5, 8, 0.05, { above })).toMatchObject({ kind: 'zone', net: 'VDD', layer: 'In2.Cu' })
    })
    test('front to back: the first listed layer wins where two overlap', () => {
      const idx = stack()
      expect(idx.hit('In2.Cu', 10, 5, 0.05, { above })).toMatchObject({ kind: 'track', net: 'DDR', layer: 'F.Cu' })
      expect(idx.hit('In2.Cu', 10, 5, 0.05, { above: ['In1.Cu', 'F.Cu'] })).toMatchObject({ kind: 'track', net: 'IN1', layer: 'In1.Cu' })
    })
    test('pads of a layer above are hit, with their layer, before parts and the active layer', () => {
      const idx = stack()
      expect(idx.hit('In2.Cu', 31, 5, 0, { above, partSides: ['F.Cu'] })).toEqual({ kind: 'pad', ref: 'U1', number: '1', net: 'SIG', layer: 'F.Cu' })
      expect(idx.hit('In2.Cu', 31, 5, 0, { partSides: ['F.Cu'] })).toMatchObject({ kind: 'part', ref: 'U1' })
    })
    test('vias come first, and a via on the layers above counts though it does not reach the active layer', () => {
      const idx = stack()
      expect(idx.hit('In2.Cu', 40, 5, 0, { above })).toEqual({ kind: 'via', net: 'B', index: 0 })
      expect(idx.hit('In2.Cu', 40, 5, 0)).toMatchObject({ kind: 'zone', net: 'VDD' }) // the blind via ends on In1.Cu
    })
    test('zones of the layers above are not hit: their pours are not drawn over the map', () => {
      expect(stack().hit('In2.Cu', 55, 5, 0, { above })).toMatchObject({ kind: 'zone', net: 'VDD', layer: 'In2.Cu' })
    })
    test('a track or pad joined to a pour of its net on the layer above is part of that pour, so it is not hit', () => {
      const idx = new HitIndex({
        'F.Cu': geom('F.Cu', {
          // the engine unions the GND fill with the GND track and pad that touch it into one ring
          nets: { GND: [{ outer: sq(0, 0, 30, 10), holes: [sq(12, 2, 18, 8)] }], SIG: [{ outer: sq(13, 4.9, 17, 5.1), holes: [] }] },
          zones: [{ net: 'GND', rings: [sq(0, 0, 10, 10)] }],
          tracks: [{ net: 'GND', start: at(20, 5), end: at(28, 5), width: 0.4, uuid: '' }, { net: 'SIG', start: at(13, 5), end: at(17, 5), width: 0.2, uuid: '' }],
          pads: [{ ref: 'C1', number: '2', net: 'GND', poly: sq(28, 4, 30, 6), uuid: '' }],
        }),
        'In2.Cu': geom('In2.Cu', { zones: [{ net: 'VDD', rings: [sq(0, 0, 40, 10)] }] }),
      }, [])
      expect(idx.hit('In2.Cu', 24, 5, 0.05, { above: ['F.Cu'] })).toMatchObject({ kind: 'zone', net: 'VDD' })
      expect(idx.hit('In2.Cu', 29, 5, 0, { above: ['F.Cu'] })).toMatchObject({ kind: 'zone', net: 'VDD' })
      // a track in a hole of the pour is its own copper, drawn over the map
      expect(idx.hit('In2.Cu', 15, 5, 0.05, { above: ['F.Cu'] })).toMatchObject({ kind: 'track', net: 'SIG', layer: 'F.Cu' })
      // on its own layer the pour's track is still a track
      expect(idx.hit('F.Cu', 24, 5, 0.05)).toMatchObject({ kind: 'track', net: 'GND' })
    })
  })
  test('a trace with a teardrop is no pour: it is hit above the heatmap, and its teardrop is hit as the trace', () => {
    const idx = new HitIndex({
      'F.Cu': geom('F.Cu', {
        nets: { SIG: [{ outer: sq(0, 4, 10, 6), holes: [] }] }, teardrops: [{ net: 'SIG', rings: [sq(8, 4, 10, 6)] }],
        tracks: [{ net: 'SIG', start: [0, 5], end: [10, 5], width: 0.2, uuid: '' }],
      }),
      'In2.Cu': geom('In2.Cu', { zones: [{ net: 'VDD', rings: [sq(0, 0, 40, 10)] }] }),
    }, [])
    for (const [layer, opts] of [['F.Cu', undefined], ['In2.Cu', { above: ['F.Cu'] }]] as const) {
      expect(idx.hit(layer, 5, 5, 0.05, opts && { above: [...opts.above] })).toMatchObject({ kind: 'track', net: 'SIG', layer: 'F.Cu' })
      expect(idx.hit(layer, 9, 5.8, 0.05, opts && { above: [...opts.above] })).toMatchObject({ kind: 'track', net: 'SIG', layer: 'F.Cu', index: 0 })
    }
  })
  test('hitIndexFor memoises on the geometry object', () => {
    const g = { 'F.Cu': geom('F.Cu') }
    const a = hitIndexFor(g, [])
    expect(hitIndexFor(g, [])).toBe(a)
    expect(a).toBeInstanceOf(HitIndex)
    expect(hitIndexFor({ 'F.Cu': geom('F.Cu') }, [])).not.toBe(a)
  })
  test('nets the view hides (Isolate) are never hit: the hit goes to the visible copper below (I9)', () => {
    const idx = new HitIndex(
      {
        'F.Cu': geom('F.Cu', {
          tracks: [track], pads: [{ ref: 'U1', number: '1', net: 'A', poly: sq(12, 0, 13, 1), uuid: '' }],
          zones: [{ net: 'B', rings: [sq(0, 0, 20, 10)] }], vias: [via(['F.Cu', 'B.Cu'])],
        }),
        'In1.Cu': geom('In1.Cu', { tracks: [{ ...track, net: 'A' }] }),
      },
      [fp('U1', 'F.Cu', [11, -1, 15, 4])],
    )
    const hideA = { hidden: (n: string) => n === 'A' }
    expect(idx.hit('F.Cu', 5, 5, 0.05)).toMatchObject({ kind: 'track', net: 'A' })
    expect(idx.hit('F.Cu', 5, 5, 0.05, hideA)).toMatchObject({ kind: 'zone', net: 'B' }) // the hidden track is skipped
    expect(idx.hit('F.Cu', 30, 30, 0.05, hideA)).toBeNull() // its via too
    expect(idx.hit('F.Cu', 12.5, 0.5, 0, hideA)).toMatchObject({ kind: 'part', ref: 'U1' }) // its pad too: the part remains
    expect(idx.hit('F.Cu', 5, 5, 0.05, { hidden: (n) => n === 'A' || n === 'B' })).toBeNull() // and the hidden zone
    // a layer drawn above the heatmap is hit-tested with the same rule
    expect(idx.hit('F.Cu', 5, 5, 0.05, { above: ['In1.Cu'], ...hideA })).toMatchObject({ kind: 'zone', net: 'B' })
  })
})
