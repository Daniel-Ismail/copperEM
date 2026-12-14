// Heat texture encoding and the NaN-aware bilinear filter of the heat fragment shader (renderer.ts HEAT_FS), mirrored
// here line by line so the maths is unit-testable outside WebGL; value readouts (sample.ts) use the same filter. The
// texture is RG16UI (16-bit codes, read with texelFetch only: 8 bits made the threshold contour stair-step wherever the
// map is flat): the colour codes, and the codes of the contour field.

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
 * The NaN-aware bilinear filter of the heat shader, shared by the colour (bilinearValid) and by every value readout
 * (sample.ts sampleGrid), so a number under the cursor is weighted exactly like the colour drawn there (R39).
 * (px, py) is in cell space over a row-major nx x ny grid: cell (i, j) covers [i, i + 1) x [j, j + 1), row j in +y.
 * `at(k)` is cell k's value, NaN where the cell has no data.
 * - The cell containing the point decides coverage: a NaN cell gives NaN, so the map edge follows the copper.
 * - Otherwise the 4 cells around the point are weighted bilinearly, NaN and out-of-grid ones are left out and the
 *   weights renormalised, so valid values never bleed toward 0 at the copper edge.
 * - At a cell centre the result is that cell's value exactly.
 */
export function filterValid(nx: number, ny: number, px: number, py: number, at: (k: number) => number): number {
  const cx = Math.min(Math.max(Math.floor(px), 0), nx - 1)
  const cy = Math.min(Math.max(Math.floor(py), 0), ny - 1)
  if (Number.isNaN(at(cy * nx + cx))) return NaN
  const qx = px - 0.5, qy = py - 0.5
  const ix = Math.floor(qx), iy = Math.floor(qy)
  const fx = qx - ix, fy = qy - iy
  let sum = 0, wsum = 0
  for (let k = 0; k < 4; k++) {
    const dx = k & 1, dy = k >> 1
    const i = ix + dx, j = iy + dy
    if (i < 0 || j < 0 || i >= nx || j >= ny) continue
    const b = at(j * nx + i)
    if (Number.isNaN(b)) continue
    const w = (dx === 1 ? fx : 1 - fx) * (dy === 1 ? fy : 1 - fy)
    sum += w * b
    wsum += w
  }
  return wsum > 0 ? sum / wsum : NaN
}

/**
 * The filtered code (0..T_MAX, fractional) at (u, v), 0..1 across an nx x ny grid of codes (row-major, row j in +v),
 * or NaN where the shader discards: filterValid over the codes, NAN_CODE being no data.
 */
export function bilinearValid(codes: ArrayLike<number>, nx: number, ny: number, u: number, v: number): number {
  return filterValid(nx, ny, u * nx, v * ny, (k) => (codes[k] > T_MAX + 0.5 ? NaN : codes[k]))
}

/** The threshold contour of a map: drawn where its bilinear value (filterValid, as sampleGrid reads it) crosses `level`. */
export type HeatContour = { values: ArrayLike<number>; level: number }

/**
 * The heat texture (RG16UI, 2 codes per cell, row-major): r = heatCodes(t), the colour; g = the contour field, the
 * contour's values mapped linearly from their finite range lo..hi to 0..T_MAX (NAN_CODE where not finite, and
 * everywhere without a contour). Interpolating g is interpolating the values, so the line agrees with the cursor readout
 * whatever colour scale t was mapped with (R39).
 */
export function heatTexels(t: ArrayLike<number>, n: number, contour: HeatContour | null): { texels: Uint16Array; lo: number; hi: number } {
  const r = heatCodes(t, n)
  const texels = new Uint16Array(2 * n).fill(NAN_CODE)
  for (let i = 0; i < n; i++) texels[2 * i] = r[i]
  let lo = Infinity, hi = -Infinity
  const v = contour?.values
  if (v) {
    for (let i = 0; i < n; i++) if (Number.isFinite(v[i])) { lo = Math.min(lo, v[i]); hi = Math.max(hi, v[i]) }
    const span = hi - lo
    for (let i = 0; i < n; i++) {
      if (Number.isFinite(v[i])) texels[2 * i + 1] = span > 0 ? Math.round(((v[i] - lo) / span) * T_MAX) : 0
    }
  }
  return { texels, lo, hi }
}

/**
 * GLSL of the same filter, for the heat fragment shader. Needs `u_heat` (usampler2D, RG16UI: heatTexels) and `u_n`
 * (nx, ny); defines `bool heatAt(vec2 uv, out float t, out float c, out vec2 g)`: t in 0..1, the colour (code / T_MAX,
 * false where bilinearValid gives NaN); c in 0..1, the contour field, filtered the same way over its own valid cells
 * (-1 where it has none); g, the analytic gradient of c per texel (for a contour of constant screen width without
 * screen-space derivatives, which are undefined next to discarded fragments).
 */
export const HEAT_FILTER_GLSL = `
const float T_MAX = ${T_MAX}.0;
bool heatAt(vec2 uv, out float t, out float c, out vec2 g) {
  ivec2 n = ivec2(u_n + 0.5);
  vec2 p = uv * u_n;
  ivec2 cell = clamp(ivec2(floor(p)), ivec2(0), n - 1);
  bool off = float(texelFetch(u_heat, cell, 0).r) > T_MAX + 0.5;
  vec2 q = p - 0.5;
  ivec2 i0 = ivec2(floor(q));
  vec2 f = q - vec2(i0);
  float sum = 0.0, wsum = 0.0, csum = 0.0, cw = 0.0;
  vec2 gs = vec2(0.0), gw = vec2(0.0);
  for (int k = 0; k < 4; k++) {
    ivec2 d = ivec2(k & 1, k >> 1);
    ivec2 ij = i0 + d;
    float wx = d.x == 1 ? f.x : 1.0 - f.x;
    float wy = d.y == 1 ? f.y : 1.0 - f.y;
    vec2 dw = vec2((d.x == 1 ? 1.0 : -1.0) * wy, wx * (d.y == 1 ? 1.0 : -1.0));
    bool inside = all(greaterThanEqual(ij, ivec2(0))) && all(lessThan(ij, n));
    vec2 b = inside ? vec2(texelFetch(u_heat, clamp(ij, ivec2(0), n - 1), 0).rg) : vec2(T_MAX + 1.0);
    if (b.x < T_MAX + 0.5) { sum += wx * wy * b.x; wsum += wx * wy; }
    if (b.y < T_MAX + 0.5) { csum += wx * wy * b.y; cw += wx * wy; gs += dw * b.y; gw += dw; }
  }
  t = wsum > 0.0 ? sum / wsum / T_MAX : 0.0;
  float cv = cw > 0.0 ? csum / cw : 0.0;
  c = cw > 0.0 ? cv / T_MAX : -1.0;
  g = cw > 0.0 ? (gs - cv * gw) / cw / T_MAX : vec2(0.0);
  return !off && wsum > 0.0;
}
`

/** The smallest whole factor k with max(nx, ny) / k within `maxTex`, the GPU's texture size limit (I13). */
export function heatFactor(nx: number, ny: number, maxTex: number): number {
  return Math.max(1, Math.ceil(Math.max(nx, ny) / Math.max(1, maxTex)))
}

/**
 * An nx x ny row-major grid reduced by k: each k x k block (the last ones may be narrower) becomes the mean of its cells
 * with data, or NaN where none has any. Used only for the picture of a map too large for one texture; readouts keep
 * the full grid.
 */
export function downsampleGrid(v: ArrayLike<number>, nx: number, ny: number, k: number): Float32Array {
  const mx = Math.ceil(nx / k), my = Math.ceil(ny / k)
  const sum = new Float64Array(mx * my), cnt = new Uint32Array(mx * my)
  for (let j = 0; j < ny; j++) {
    const row = ((j / k) | 0) * mx
    for (let i = 0; i < nx; i++) {
      const x = v[j * nx + i]
      if (x === undefined || Number.isNaN(x)) continue
      const b = row + ((i / k) | 0)
      sum[b] += x
      cnt[b]++
    }
  }
  const out = new Float32Array(mx * my)
  for (let b = 0; b < out.length; b++) out[b] = cnt[b] ? sum[b] / cnt[b] : NaN
  return out
}
