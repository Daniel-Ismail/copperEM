import { fit, worldToScreen, type Box } from './camera'
import { NET_DIM, NET_HIDDEN, NET_HIGHLIGHT, NET_NORMAL } from './renderer'
import type { Footprint, LayerGeometry } from '../engine/types'
import type { HitIndex } from './hit'
import { buildNetColours, buildNetState, fitClear, fitInArea, fitInView, LEGEND_W, navSpace, RULER_L, RULER_T, regionOfSelection, viewArea } from './view'
import { CLASS_COLOURS } from '../theme/classes'

const nets = ['GND', 'VDD', 'SIG']
const none = { nets: [], parts: [], zones: [], vias: [], isolate: false }

test('fitInView centres the box in the area right of and below the rulers, left of the legend when shown', () => {
  const b = { x0: 0, y0: 0, x1: 100, y1: 40 }
  for (const legend of [false, true]) {
    const a = viewArea(800, 500, legend)
    expect(a).toEqual({ x: RULER_L, y: RULER_T, w: 800 - RULER_L - (legend ? LEGEND_W : 0), h: 500 - RULER_T })
    const c = fitInView(b, 800, 500, legend)
    expect(c.zoom).toBeCloseTo(fit(b, a.w, a.h).zoom, 12)
    const [sx, sy] = worldToScreen(c, 800, 500, 50, 20)
    expect(sx).toBeCloseTo(a.x + a.w / 2, 9)
    expect(sy).toBeCloseTo(a.y + a.h / 2, 9)
  }
})

test('buildNetState: nothing selected leaves every net normal', () => {
  expect(Array.from(buildNetState(nets, none, new Map(), true))).toEqual([0, 0, 0, 0])
})

test('buildNetState: selected nets highlight; others dim, or hide when isolated, or stay normal without dimming', () => {
  const sel = { ...none, nets: ['VDD'] }
  expect(Array.from(buildNetState(nets, sel, new Map(), true))).toEqual([NET_NORMAL, NET_DIM, NET_HIGHLIGHT, NET_DIM])
  expect(Array.from(buildNetState(nets, { ...sel, isolate: true }, new Map(), true))).toEqual([NET_NORMAL, NET_HIDDEN, NET_HIGHLIGHT, NET_HIDDEN])
  expect(Array.from(buildNetState(nets, sel, new Map(), false))).toEqual([NET_NORMAL, NET_NORMAL, NET_HIGHLIGHT, NET_NORMAL])
})

test('buildNetState: a selected zone keeps its net at normal while the rest dims', () => {
  const sel = { ...none, zones: ['In2.Cu#0'] }
  const zoneNets = new Map([['In2.Cu#0', 'GND']])
  expect(Array.from(buildNetState(nets, sel, zoneNets, true))).toEqual([NET_NORMAL, NET_NORMAL, NET_DIM, NET_DIM])
})

test('buildNetColours: RGBA per net id from the engine class names; unclassified nets have alpha 0', () => {
  const c = buildNetColours(nets, [{ net: 'VDD', cls: 'power', rule: 6, reason: '', confirmed: false }, { net: 'SIG', cls: 'switching', rule: 6, reason: '', confirmed: false }])
  expect(c).toHaveLength(4 * 4)
  expect(Array.from(c.slice(4, 8))).toEqual([0, 0, 0, 0]) // GND: no class
  expect(Array.from(c.slice(8, 12))).toEqual([0xE3, 0xB3, 0x41, 255])
  const sw = CLASS_COLOURS.switching
  expect(Array.from(c.slice(12, 16))).toEqual([parseInt(sw.slice(1, 3), 16), parseInt(sw.slice(3, 5), 16), parseInt(sw.slice(5, 7), 16), 255])
})

test('class colours: the ruling values, keyed on the six engine classes', () => {
  expect(CLASS_COLOURS).toMatchObject({
    power: '#E3B341', high_speed: '#6CB6FF', analog: '#7EC88A', rf: '#A48BE0', low_speed: '#AEB5BF',
  })
  expect(Object.keys(CLASS_COLOURS).sort()).toEqual(['analog', 'high_speed', 'low_speed', 'power', 'rf', 'switching'])
})

test('regionOfSelection: nets, zones, parts and vias, padded by 2 mm; null for an empty selection', () => {
  const idx = { netBox: () => ({ x0: 10, y0: 10, x1: 20, y1: 15 }), zoneBox: () => null } as unknown as HitIndex
  const geometry = { 'F.Cu': { vias: [{ net: 'A', at: [40, 5], d: 1, drill: 0.5, layers: ['F.Cu', 'B.Cu'] }] } } as unknown as Record<string, LayerGeometry>
  const fps = [{ ref: 'U1', bbox_mm: [0, 0, 4, 4] }] as unknown as Footprint[]
  expect(regionOfSelection(none, idx, fps, geometry)).toBeNull()
  expect(regionOfSelection({ ...none, nets: ['A'] }, idx, fps, geometry)).toEqual({ x0: 8, y0: 8, x1: 22, y1: 17 })
  const b = regionOfSelection({ ...none, nets: ['A'], parts: ['U1'], vias: ['0'] }, idx, fps, geometry)!
  expect(b).toEqual({ x0: -2, y0: -2, x1: 42.5, y1: 17 })
})

test('a box fit moves clear of the navigator only when it would cover a part to show', () => {
  const area = viewArea(1000, 600, false), lim = { min: 0.1, max: 1e4 }, nav = navSpace({ x0: 0, y0: 0, x1: 100, y1: 60 })
  const box: Box = { x0: 0, y0: 0, x1: 50, y1: 30 }
  const free = fitInArea(box, 1000, 600, area, lim)
  expect(fitClear(box, [{ x0: 40, y0: 2, x1: 42, y1: 4 }], 1000, 600, area, lim, nav)).toEqual(free)
  const part: Box = { x0: 1, y0: 26, x1: 3, y1: 28 } // bottom left, under the navigator
  const cam = fitClear(box, [part], 1000, 600, area, lim, nav)
  const [x0] = worldToScreen(cam, 1000, 600, part.x0, part.y0), [, y1] = worldToScreen(cam, 1000, 600, part.x1, part.y1)
  expect(x0 >= area.x + nav.w || y1 <= area.y + area.h - nav.h).toBe(true)
  expect(cam.zoom).toBeLessThan(free.zoom)
})
