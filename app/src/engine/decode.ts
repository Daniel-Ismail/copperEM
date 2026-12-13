/** Decode base64 little-endian float32 (NaN kept). Throws RangeError unless the byte length is 4n. */
export function decodeF32(b64: string, n: number): Float32Array {
  const bin = atob(b64)
  if (bin.length !== 4 * n) {
    throw new RangeError(`expected ${4 * n} bytes for ${n} floats, got ${bin.length}`)
  }
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  const out = new Float32Array(n)
  const dv = new DataView(bytes.buffer)
  for (let i = 0; i < n; i++) out[i] = dv.getFloat32(4 * i, true)
  return out
}
