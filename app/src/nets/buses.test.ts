import { groupBuses } from './buses'

test('groups indexed nets', () => expect(groupBuses(['DDR_DQ1', 'DDR_DQ0', 'DDR_DQ10', 'DDR_DQ2'])).toEqual([{ name: 'DDR_DQ[0..10]', nets: ['DDR_DQ0', 'DDR_DQ1', 'DDR_DQ2', 'DDR_DQ10'] }]))
test('groups bracket and hierarchical names', () => {
  expect(groupBuses(['D[0]', 'D[1]']).map(b => b.name)).toEqual(['D[0..1]'])
  expect(groupBuses(['/CPU/A0', '/CPU/A1']).map(b => b.name)).toEqual(['/CPU/A[0..1]'])
  expect(groupBuses(['DQ_0', 'DQ_1']).map(b => b.name)).toEqual(['DQ_[0..1]'])
})
test('groups diff pairs', () => {
  expect(groupBuses(['USB_D_P', 'USB_D_N']).map(b => b.name)).toEqual(['USB_D±'])
  expect(groupBuses(['CLKP', 'CLKN']).map(b => b.name)).toEqual(['CLK±'])
  expect(groupBuses(['LVDS+', 'LVDS-']).map(b => b.name)).toEqual(['LVDS±'])
})
test('groupBuses never groups KiCad auto names', () => expect(groupBuses(['Net-(U1-Pad3)', 'Net-(U1-Pad4)', 'unconnected-(J1-Pin_2-Pad2)', 'unconnected-(J1-Pin_3-Pad3)'])).toEqual([]))
test('a lone net is not a bus', () => expect(groupBuses(['GND', 'DQ0'])).toEqual([]))
test('a lone P or N is not a pair', () => expect(groupBuses(['USB_D_P', 'GND'])).toEqual([]))
test('special characters stay intact', () => {
  const b = groupBuses(['/CPU/+0V85 µ1', '/CPU/+0V85 µ2'])
  expect(b).toEqual([{ name: '/CPU/+0V85 µ[1..2]', nets: ['/CPU/+0V85 µ1', '/CPU/+0V85 µ2'] }])
})
test('never groups voltage-rail names', () => {
  expect(groupBuses(['+1V2', '+1V8', '+3V3', '+5V0', '/CPU/+0V85', '/CPU/+0V9', 'VCC_1V8', 'VCC_3V3', 'P3V3', 'P1V8'])).toEqual([])
  expect(groupBuses(['DDR_DQ0', 'DDR_DQ1', '+1V2', '+1V8']).map(b => b.name)).toEqual(['DDR_DQ[0..1]'])
})
