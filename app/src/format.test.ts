import { eng } from './format'

test('formats with engineering prefixes and 3 significant digits', () => {
  expect(eng(8.5e-3, 'Ω')).toBe('8.50 mΩ')
  expect(eng(990e3, 'Hz')).toBe('990 kHz')
  expect(eng(0.0355, 'V')).toBe('35.5 mV')
  expect(eng(1.2e-9, 'H')).toBe('1.20 nH')
  expect(eng(4.7e-6, 'F')).toBe('4.70 µF')
  expect(eng(12, 'A')).toBe('12.0 A')
  expect(eng(1e9, 'Hz')).toBe('1.00 GHz')
})
test('rounding up across a prefix boundary moves to the next prefix', () => {
  expect(eng(0.99996, 'V')).toBe('1.00 V')
  expect(eng(999.6e3, 'Hz')).toBe('1.00 MHz')
})
test('zero, negative and non-finite values', () => {
  expect(eng(0, 'V')).toBe('0 V')
  expect(eng(-0.0123, 'V')).toBe('-12.3 mV')
  expect(eng(NaN, 'V')).toBe('—')
})
