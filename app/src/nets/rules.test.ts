import type { ClassifiedNet } from '../engine/types'
import { buildRules, sourceCounts } from './rules'

const c = (net: string, cls: ClassifiedNet['cls'], rule: number, reason = ''): ClassifiedNet => ({ net, cls, rule, reason, confirmed: rule === 0 })
const NETS = [
  c('SW', 'switching', 1, 'pin U3.1 (SW) of regulator X'),
  c('VDD', 'power', 2, 'name looks like a supply rail'), c('GND', 'power', 2, 'owns 4000 mm^2 of zone fill (plane)'),
  c('ANT', 'rf', 3, 'connects to RF footprint J1 (RF:SMA)'), c('RF_X', 'rf', 3, 'name starts with RF_'), c('RF_Y', 'rf', 3, 'name starts with RF_'),
  c('DDR_A', 'high_speed', 4, "name matches high-speed pattern 'DDR'"),
  c('ADC1', 'analog', 5, "name matches analog pattern 'ADC'"),
  c('A', 'low_speed', 6, 'no rule matched'), c('B', 'low_speed', 6, 'no rule matched'),
  c('U', 'analog', 0, 'set by user'),
]

test('one row per rule, class and source with match counts', () => {
  const r = buildRules(NETS).map((x) => [x.rule, x.cls, x.matches, x.source])
  expect(r).toEqual([
    [0, 'analog', 1, 'User'], [1, 'switching', 1, 'KiCad pins'], [2, 'power', 2, 'Net names'],
    [3, 'rf', 1, 'KiCad pins'], [3, 'rf', 2, 'Net names'], [4, 'high_speed', 1, 'Net names'],
    [5, 'analog', 1, 'Net names'], [6, 'low_speed', 2, 'Default'],
  ])
})
test('source counts: net-name rules and KiCad pin rules', () => {
  expect(sourceCounts(NETS)).toEqual({ names: 6, pins: 2 })
})
