import { decodeF32 } from './decode'

test('decodeF32 keeps NaN and checks length', () => {
  const f = new Float32Array([1.5, NaN, -2]); const b64 = Buffer.from(f.buffer).toString('base64')
  const out = decodeF32(b64, 3); expect(out[0]).toBe(1.5); expect(Number.isNaN(out[1])).toBe(true)
  expect(out[2]).toBe(-2)
  expect(() => decodeF32(b64, 4)).toThrow(RangeError)
})
