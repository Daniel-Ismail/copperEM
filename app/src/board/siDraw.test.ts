import { expect, test } from 'vitest'
import type { SiPiece, SiResult, SiSpec } from '../engine/types'
import { pickPiece, shownPick } from '../store/si'
import { COLORMAPS } from './colormaps'
import { SI_BROKEN, SI_HIGH, SI_IN, SI_LOW, SI_NONE, siScene } from './siDraw'

const piece = (x: number, z: number | null, zd: number | null = null, flags = 0, layer = 0): SiPiece => [x, 0, x + 1, 0, 0.2, layer, z, zd, 6, 0, 0, flags]
const result = (nets: SiResult['nets'], checks: unknown[] = []) => ({ layers: ['F.Cu', 'B.Cu'], nets, checks, sections: [] }) as unknown as SiResult
const spec: SiSpec = { targets: [{ label: 'S', kind: 'single', ohm: 50, tol_pct: 10, nets: ['A'] }, { label: 'D', kind: 'diff', ohm: 100, tol_pct: 10, pairs: [['P', 'N']] }], groups: [], accepted: [] }

test('against the target: at the limit is within; neighbours of one colour are one line; no plane and no target have their own colours', () => {
  const s = siScene(result([
    { net: 'A', signal: ['A'], pieces: [piece(0, 50), piece(1, 55), piece(2, 55.1), piece(3, 44), piece(4, null, null, 1), piece(5, 50, null, 4)] },
    { net: 'B', signal: ['B'], pieces: [piece(0, 50)] },
  ]), spec, 'target', COLORMAPS.turbo)
  expect(s.lines.map((l) => [l.colour, l.pts.length])).toEqual([[SI_IN, 3], [SI_HIGH, 2], [SI_LOW, 2], [SI_NONE, 2], [SI_BROKEN, 2], [SI_NONE, 2]])
  expect(s.legend.keys.map((k) => k.label)).toContain('no plane beside it')
})

test('a pair is judged as a pair, and where its halves part as two lone traces', () => {
  const s = siScene(result([{ net: 'P', signal: ['P', 'N'], pieces: [piece(0, 60, 100, 2), piece(1, 60)] }]), spec, 'target', COLORMAPS.turbo)
  expect(s.lines.map((l) => l.colour)).toEqual([SI_IN, SI_HIGH])
})

test('the piece shown: the nearest on the layer clicked, else the longest of the selected net', () => {
  const r = result([{ net: 'A', signal: ['A'], pieces: [piece(0, 50), piece(5, 50, null, 0, 1), [8, 0, 12, 0, 0.2, 0, 50, null, 6, 0, 0, 0]] }])
  expect(pickPiece(r, 'A', { x: 5.5, y: 0.1, layer: 'B.Cu' })).toEqual({ net: 'A', piece: 1 })
  expect(pickPiece(r, 'A', { x: 5.5, y: 0.1, layer: 'F.Cu' })).toEqual({ net: 'A', piece: 2 })
  expect(shownPick(r, { net: 'A', piece: 0 }, ['B'])).toBeNull()
  expect(shownPick(r, null, ['A'])).toEqual({ net: 'A', piece: 2 })
})
