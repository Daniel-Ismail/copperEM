// Heat texture encoding and the NaN-aware bilinear filter of the heat fragment shader (renderer.ts HEAT_FS), mirrored
// here line by line so the maths is unit-testable outside WebGL. The texture is R16UI (16-bit codes, read with
// texelFetch only): 8 bits made the threshold contour stair-step wherever the map is flat.

/** Code of a cell without data (off copper). Data cells hold round(t x T_MAX), 0..T_MAX. */
export const NAN_CODE = 65535
export const T_MAX = 65534

/** t in 0..1 (clamped) to 0..T_MAX; NaN (or a missing entry) to NAN_CODE. */
export function heatCodes(t: ArrayLike<number>, n = t.length): Uint16Array {
  const out = new Uint16Array(n)
  for (let i = 0; i < n; i++) {
    const v = t[i]
    out[i] = v === undefined || Number.isNaN(v) ? NAN_CODE : Math.min(T_MAX, Math.max(0, Math.round(v * T_MAX)))
  }
  return out
}

/**
 * The filtered code (0..T_MAX, fractional) at (u, v), 0..1 across an nx x ny grid of codes (row-major, row j in +v),
 * or NaN where the shader discards. Texel (i, j) covers [i, i + 1) x [j, j + 1) in texel space.
 * - The texel containing the point decides coverage: a NaN texel gives NaN, so the map edge follows the copper.
 * - Otherwise the 4 texels around the point are weighted bilinearly, NaN and out-of-grid ones are left out and the
 *   weights renormalised, so valid values never bleed toward 0 at the copper edge.
 * - At a texel centre the result is that texel's code exactly.
 */
export function bilinearValid(codes: ArrayLike<number>, nx: number, ny: number, u: number, v: number): number {
  const px = u * nx, py = v * ny
  const cx = Math.min(Math.max(Math.floor(px), 0), nx - 1)
  const cy = Math.min(Math.max(Math.floor(py), 0), ny - 1)
  const off = codes[cy * nx + cx] > T_MAX + 0.5
  const qx = px - 0.5, qy = py - 0.5
  const ix = Math.floor(qx), iy = Math.floor(qy)
  const fx = qx - ix, fy = qy - iy
  let sum = 0, wsum = 0
  for (let k = 0; k < 4; k++) {
    const dx = k & 1, dy = k >> 1
    const i = ix + dx, j = iy + dy
    const w = (dx === 1 ? fx : 1 - fx) * (dy === 1 ? fy : 1 - fy)
    if (i < 0 || j < 0 || i >= nx || j >= ny) continue
    const b = codes[j * nx + i]
    if (b > T_MAX + 0.5) continue
    sum += w * b
    wsum += w
  }
  if (off || wsum <= 0) return NaN
  return sum / wsum
}

/**
 * GLSL of the same filter, for the heat fragment shader. Needs `u_heat` (usampler2D, R16UI) and `u_n` (nx, ny); defines
 * `bool heatAt(vec2 uv, out float t, out vec2 g)`: t in 0..1 (code / T_MAX), false where bilinearValid gives NaN, and g,
 * the analytic gradient of t per texel (for a contour of constant screen width without screen-space derivatives of t,
 * which are undefined next to discarded fragments).
 */
export const HEAT_FILTER_GLSL = `
const float T_MAX = ${T_MAX}.0;
float heatCode(ivec2 c) { return float(texelFetch(u_heat, c, 0).r); }
bool heatAt(vec2 uv, out float t, out vec2 g) {
  ivec2 n = ivec2(u_n + 0.5);
  vec2 p = uv * u_n;
  ivec2 c = clamp(ivec2(floor(p)), ivec2(0), n - 1);
  bool off = heatCode(c) > T_MAX + 0.5;
  vec2 q = p - 0.5;
  ivec2 i0 = ivec2(floor(q));
  vec2 f = q - vec2(i0);
  float sum = 0.0;
  float wsum = 0.0;
  vec2 gs = vec2(0.0);
  vec2 gw = vec2(0.0);
  for (int k = 0; k < 4; k++) {
    ivec2 d = ivec2(k & 1, k >> 1);
    ivec2 ij = i0 + d;
    float wx = d.x == 1 ? f.x : 1.0 - f.x;
    float wy = d.y == 1 ? f.y : 1.0 - f.y;
    vec2 dw = vec2((d.x == 1 ? 1.0 : -1.0) * wy, wx * (d.y == 1 ? 1.0 : -1.0));
    bool inside = all(greaterThanEqual(ij, ivec2(0))) && all(lessThan(ij, n));
    float b = inside ? heatCode(clamp(ij, ivec2(0), n - 1)) : T_MAX + 1.0;
    if (b < T_MAX + 0.5) { sum += wx * wy * b; wsum += wx * wy; gs += dw * b; gw += dw; }
  }
  float v = wsum > 0.0 ? sum / wsum : 0.0;
  t = v / T_MAX;
  g = wsum > 0.0 ? (gs - v * gw) / wsum / T_MAX : vec2(0.0);
  return !off && wsum > 0.0;
}
`
