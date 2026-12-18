import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { COLORMAPS } from '../board/colormaps'
import { jScale, jTexels, LOOP_COLOURS, loopColor, NEUTRAL, THEME, viaColor } from './colors'

test('the theme colours are the tokens.css values (existing tokens only)', () => {
  const css = readFileSync(join(__dirname, '../theme/tokens.css'), 'utf8')
  const token = (name: string) => new RegExp(`--${name}:\\s*(#[0-9A-Fa-f]{6})`).exec(css)?.[1]
  expect(THEME).toEqual({ ok: token('ok'), warn: token('warn'), fail: token('fail'), failText: token('fail-text'), muted: token('muted'), text: token('text') })
  expect(NEUTRAL).toBe(THEME.muted)
})

test('viaColor: four bands by I / limit', () => {
  expect(viaColor(0)).toBe(THEME.ok)
  expect(viaColor(0.49)).toBe(THEME.ok)
  expect(viaColor(0.5)).toBe(THEME.warn)
  expect(viaColor(0.79)).toBe(THEME.warn)
  expect(viaColor(0.8)).toBe(THEME.failText)
  expect(viaColor(0.95)).toBe(THEME.failText)
  expect(viaColor(1)).toBe(THEME.failText)
  expect(viaColor(1.01)).toBe(THEME.fail)
  expect(viaColor(NaN)).toBe(NEUTRAL)
})

test('loopColor: against the best of the group (<= 1.25x good, <= 2x warn, above bad)', () => {
  expect(loopColor(300e-12, 300e-12)).toBe('good')
  expect(loopColor(375e-12, 300e-12)).toBe('good')
  expect(loopColor(376e-12, 300e-12)).toBe('warn')
  expect(loopColor(600e-12, 300e-12)).toBe('warn')
  expect(loopColor(601e-12, 300e-12)).toBe('bad')
  expect(LOOP_COLOURS).toEqual({ good: THEME.ok, warn: THEME.warn, bad: THEME.fail })
})

test('jScale: one percentile scale over every map, capped at jMax', () => {
  const a = Float32Array.from([1, 2, NaN]), b = Float32Array.from([3, 4, 10])
  const sc = jScale([a, b], 4)!
  expect(sc.toT(1)).toBe(0)
  expect(sc.toT(4)).toBe(1)
  expect(sc.toT(10)).toBe(1) // above jMax: top of the scale
  expect(sc.toT(2)).toBeGreaterThan(sc.toT(1))
  expect(sc.toT(3)).toBeLessThan(1)
  expect(sc.hi).toBe(4)
  expect(jScale([Float32Array.from([NaN])], 4)).toBeNull()
})

test('jTexels: colormap colour per cell, neutral grey where there is no data', () => {
  const sc = jScale([Float32Array.from([0, 1])], 1)!
  const tex = jTexels(Float32Array.from([0, 1, NaN]), sc.toT, COLORMAPS.turbo)
  expect(Array.from(tex.slice(0, 4))).toEqual(Array.from(COLORMAPS.turbo.slice(0, 4)))
  expect(Array.from(tex.slice(4, 8))).toEqual(Array.from(COLORMAPS.turbo.slice(255 * 4, 256 * 4)))
  expect(Array.from(tex.slice(8, 12))).toEqual([0x8a, 0x92, 0x9c, 255])
})

test('jScale: the scale mode is the Board tab\'s (percentile by default)', () => {
  const v = Float32Array.from([1, 2, 3, 10])
  expect(jScale([v], 10)!.toT(2)).toBe(jScale([v], 10, 'percentile')!.toT(2))
  const lin = jScale([v], 10, 'linear')!
  expect(lin.toT(2)).toBeCloseTo(1 / 9, 6) // (2 - 1) / (10 - 1)
  expect(lin.toT(10)).toBe(1)
})
