import type { DcResultWire, GndCombinedWire, ReturnBlockWire, SceneGrid, SceneNetWire, SceneWire } from './types'

/** Decode base64 little-endian float32 (NaN kept). Throws RangeError unless the byte length is 4n. */
export function encodeF32(a: Float32Array): string {
  const bytes = new Uint8Array(4 * a.length), dv = new DataView(bytes.buffer)
  for (let i = 0; i < a.length; i++) dv.setFloat32(4 * i, a[i], true)
  const parts: string[] = []
  for (let i = 0; i < bytes.length; i += 0x8000) parts.push(String.fromCharCode(...bytes.subarray(i, i + 0x8000)))
  return btoa(parts.join(''))
}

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

/** `dc.result.return` with its |J| maps decoded (A/mm, one (ny, nx) array per `grid.layers` entry). */
export type ReturnBlock = Omit<ReturnBlockWire, 'j_a_per_mm'> & { j: Float32Array[] }
/** `dc.result` with its maps decoded; the return fields are normalized (an engine without them reads as rail-only). */
export type DcResult = Omit<DcResultWire, 'drop_mv' | 'j_a_per_mm' | 'return'> & {
  drop: Float32Array[]
  j: Float32Array[]
  return: ReturnBlock | null
}
/** `dc.gnd_combined` with `j_a_per_mm` decoded to `j` (A/mm) and `rise_mv` to `rise` (mV); both empty without a grid. */
export type GndCombined = Omit<GndCombinedWire, 'j_a_per_mm' | 'rise_mv'> & { j: Float32Array[]; rise: Float32Array[] }
export interface SceneNet { rings: SceneNetWire['rings']; j: { grid: SceneGrid; a_per_mm: Float32Array } | null }
/** `view3d.scene` with every net's |J| decoded (A/mm, (ny, nx), NaN = no copper). */
export type Scene3D = Omit<SceneWire, 'layers'> & { layers: { name: string; nets: Record<string, SceneNet> }[] }

export function decodeDcResult(w: DcResultWire): DcResult {
  const { drop_mv, j_a_per_mm, return: ret, ...rest } = w
  const n = w.grid.nx * w.grid.ny
  let decodedReturn: ReturnBlock | null = null
  if (ret) {
    const { j_a_per_mm: rj, ...r } = ret
    decodedReturn = { ...r, j: rj.map(b => decodeF32(b, ret.grid.nx * ret.grid.ny)) }
  }
  return {
    ...rest,
    drop: drop_mv.map(b => decodeF32(b, n)), j: j_a_per_mm.map(b => decodeF32(b, n)),
    return: decodedReturn,
    return_error: w.return_error ?? null,
    budget_mode: w.budget_mode ?? 'rail',
    load_total_v: w.load_total_v ?? null,
  }
}

export function decodeGndCombined(w: GndCombinedWire): GndCombined {
  const { j_a_per_mm, rise_mv, ...rest } = w
  const n = w.grid ? w.grid.nx * w.grid.ny : 0
  return { ...rest, j: w.grid ? j_a_per_mm.map(b => decodeF32(b, n)) : [], rise: w.grid ? rise_mv.map(b => decodeF32(b, n)) : [] }
}

export function decodeScene(w: SceneWire): Scene3D {
  return {
    ...w,
    layers: w.layers.map(l => ({
      name: l.name,
      nets: Object.fromEntries(Object.entries(l.nets).map(([net, v]) => [net, {
        rings: v.rings,
        j: v.j && { grid: v.j.grid, a_per_mm: decodeF32(v.j.a_per_mm, v.j.grid.nx * v.j.grid.ny) },
      }])),
    })),
  }
}
