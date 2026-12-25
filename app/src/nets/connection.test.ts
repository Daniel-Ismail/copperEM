import type { PdnPort } from '../engine/types'
import { connectionShort, connectionText } from './connection'
import { fakePdnResult } from '../engine/fakeTransport'

const port = (over: Partial<PdnPort>): PdnPort => ({ name: 'C1', kind: 'decap', ref: 'C1', at_mm: [0, 0], layer: 'F.Cu', n_vias: 0, connection: 'path', ...over })

test('vias and pads on a plate', () => {
  expect(connectionText(port({ connection: 'vias' }))).toBe('through vias')
  expect(connectionText(port({ connection: 'on_plate' }))).toBe('on its pad')
  expect(connectionShort(port({ connection: 'vias' }))).toBe('vias')
  expect(connectionShort(port({ connection: 'on_plate' }))).toBe('on plate')
})

test('a path: its length, R and L; shared_with left out when empty; values below 1 take the next prefix', () => {
  const p = port({ path_mm: 0.8, path_r_ohm: 0.45e-3, path_l_h: 0.32e-9, shared_with: [] })
  expect(connectionText(p)).toBe('through 800 µm of copper (450 µΩ, 320 pH)')
  expect(connectionShort(p)).toBe('path 800 µm')
  expect(connectionText({ ...p, path_mm: 123.4, path_r_ohm: 0.0094, path_l_h: 41.26e-9, shared_with: ['C2'] }))
    .toBe('through 123 mm of copper (9.4 mΩ, 41.3 nH), shared with C2')
})

test("the fake engine's port rows, one of each connection, read as the engine sends them (none in the relief form)", () => {
  const ports = fakePdnResult().ports!
  expect(ports.map(connectionShort)).toEqual(['vias', 'vias', 'path 20.0 mm', 'on plate'])
  expect(ports.map(connectionText)).toEqual(['through vias', 'through vias', 'through 20.0 mm of copper (22.1 mΩ, 9.4 nH)', 'on its pad'])
  expect(ports.map((p) => p.relief)).toEqual([[], [], [], []])
  expect(fakePdnResult().hold).toEqual([])
})

test('a port of the local correction set: its ΔL when corrected, its reason when not (design 2026-12-23-plate-field-solve §7)', () => {
  const vias = port({ connection: 'vias' })
  expect(connectionText({ ...vias, local: 'corrected', local_h: 92.34e-12 })).toBe('through vias; corrected by a local field solve: +92.3 pH')
  const path = port({ path_mm: 20, path_r_ohm: 0.0221, path_l_h: 9.4e-9, shared_with: [] })
  expect(connectionText({ ...path, local: 'corrected', local_h: -155.7e-12 }))
    .toBe('through 20.0 mm of copper (22.1 mΩ, 9.4 nH); corrected by a local field solve: -156 pH')
  const why = 'not corrected: the local correction has not passed its FastHenry validation for two-pad parts'
  expect(connectionText({ ...port({ connection: 'on_plate' }), local: why, local_h: 0 })).toBe(`on its pad; ${why}`)
  expect(connectionShort({ ...vias, local: why, local_h: 0 })).toBe('vias')
})
