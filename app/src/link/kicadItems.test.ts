import { describe, expect, it } from 'vitest'
import type { DcVia } from '../engine/types'
import { topVias } from './kicadItems'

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
