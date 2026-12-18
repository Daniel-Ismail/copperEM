import type { Transport } from './transport'
import type {
  DcResultWire, DcVia, Finding, GndCombinedWire, Methods, MountRecord, PointZ, Rail, ReturnBlockWire, SceneNetWire,
  SceneVia, SceneWire,
} from './types'

type Answer = (params: any) => unknown

/**
 * In-memory transport for tests. Calls with an answer (by default the 3D-view calls `view3d.scene` and `dc.gnd_combined`,
 * from the deterministic fixtures below) are answered on a microtask; a handler that throws `{code, message}` answers
 * with that error. Every other call waits for the test's own `reply`.
 */
export class FakeTransport implements Transport {
  sent: any[] = []
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  /** the rail net of each `dc.run` job id replied so far, in start order: `dc.gnd_combined` combines them */
  jobRails: Record<string, string> = {}
  private answers = new Map<string, Answer>([
    ...Object.entries(FAKE_ANSWERS),
    ['dc.gnd_combined', (p: Methods['dc.gnd_combined']['params']) => fakeGndCombined(p, this.jobRails)],
  ])
  send(line: string) {
    const msg = JSON.parse(line)
    this.sent.push(msg)
    const h = this.answers.get(msg.method)
    if (h && msg.id !== undefined) queueMicrotask(() => {
      try { this.reply({ id: msg.id, result: h(msg.params) }) } catch (e: any) {
        this.reply({ id: msg.id, error: { code: typeof e?.code === 'number' ? e.code : -32603, message: String(e?.message ?? e) } })
      }
    })
  }
  /** Answer `method` with `h(params)` from now on; `null` stops answering it (the test replies itself). */
  answer(method: string, h: Answer | null) { if (h) this.answers.set(method, h); else this.answers.delete(method) }
  onLine(cb: (l: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  close(reason = 'closed') { for (const cb of [...this.closeCbs]) cb(reason) }
  emitRaw(line: string) { for (const cb of [...this.lineCbs]) cb(line) }
  emit(obj: unknown) { this.emitRaw(JSON.stringify(obj)) }
  reply(obj: unknown) {
    const o = obj as { id?: number; result?: { job_id?: unknown } }
    const req = o.id !== undefined ? this.sent.find(m => m.id === o.id) : undefined
    if (req?.method === 'dc.run' && !req.params.transient && typeof o.result?.job_id === 'string') this.jobRails[o.result.job_id] = req.params.rail.net
    this.emit({ jsonrpc: '2.0', ...(obj as object) })
  }
}

// ---------------------------------------------------------------------------------------------------------------------
// Deterministic engine answers for the demo board the unit tests use: layers F.Cu, In1.Cu, In2.Cu, B.Cu; the rail
// (default VDD, source U3, load U1) has its plane on In2.Cu, its reference GND on In1.Cu, both 10 x 10 mm from (0, 0).

/** The rail the unit tests script (store.test.ts). */
export const FAKE_RAIL: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
export const FAKE_LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
/** The whole rail's copper box, also the default scene region. */
export const FAKE_RAIL_BOX: [number, number, number, number] = [0, 0, 10, 10]

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

/** Base64 little-endian float32, as the engine's `rpc._b64`. */
export function b64f32(a: ArrayLike<number>): string {
  const f = Float32Array.from(a as ArrayLike<number>); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}

/** An (ny, nx) map that rises along x and y, `scale` at the far corner, NaN in the last cell (no copper there). */
function ramp(nx: number, ny: number, scale: number): number[] {
  const out: number[] = []
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) out.push(scale * (i + j + 1) / (nx + ny - 1))
  out[out.length - 1] = NaN
  return out
}

const THICK = [0.035, 0.0175, 0.0175, 0.035]
const DIEL = [
  { thickness_mm: 0.2, material: 'FR-4', eps_r: 4.4 },
  { thickness_mm: 1.065, material: 'FR-4 / core', eps_r: 4.5 },
  { thickness_mm: 0.2, material: null, eps_r: 4.4 },
]
const zTop = (i: number): number => (i === 0 ? 0 : zTop(i - 1) + THICK[i - 1] + DIEL[i - 1].thickness_mm)
const zMid = (layer: string): number => { const i = FAKE_LAYERS.indexOf(layer); return +(zTop(i) + THICK[i] / 2).toFixed(6) }
export const FAKE_STACKUP: SceneWire['stackup'] = {
  copper: FAKE_LAYERS.map((name, i) => ({ name, z_top_mm: +zTop(i).toFixed(6), thickness_mm: THICK[i] })),
  dielectrics: DIEL,
}

function finding(id: string, rule: string, title: string, o: Partial<Finding>): Finding {
  return {
    id, severity: 'warn', rule, title, why: `${title}: why`, fix: `${title}: fix`, net: null, layer: null, at_mm: null,
    f_hz: null, value: null, limit: null, parts: [], vias: [], items: [], ...o,
  }
}

/**
 * Mount records (`pdn.run.mounts`, scene decaps): `C1` (via count dominant, a path to both planes) and `C2` (`not locally
 * connected`: flat default, no path). `used_in_pdn` follows the rail's `computed_mount_l`.
 */
export function fakeMounts(rail: Rail = FAKE_RAIL): MountRecord[] {
  const used = rail.computed_mount_l === true
  const railPath: PointZ[] = [[1.75, 2, 0], [3, 2, 0], [3, 2, zMid('In2.Cu')]]
  const retPath: PointZ[] = [[2.75, 2, 0], [2, 3, 0], [2, 3, zMid('In1.Cu')]]
  return [
    {
      ref: 'C1', group: '100n 0402', mount_h: 3.2e-10, surface_h: 1.4e-10, via_h: 1.8e-10, dominant: 'via count',
      formula: 'L = surface strip over the plane + via pair (Grover; Novak)', path_mm: { rail: railPath, ret: retPath },
      error: null, used_in_pdn: used,
    },
    {
      ref: 'C2', group: '100n 0402', mount_h: null, surface_h: null, via_h: null, dominant: null, formula: null,
      path_mm: null, error: 'not locally connected: nearest via 11.0 mm away (limit 10 mm)', used_in_pdn: used,
    },
  ]
}

/**
 * `view3d.scene` for the demo board. Deterministic in its params: the region is the one asked for (default the rail's
 * box); a region off the rail copper or of zero area is empty with `empty_reason`; with `dc_job_id` every net has J and
 * every via segment a current (`via 2` over its limit, with a `VIA-CURRENT` finding), without it they are `null`.
 */
export function fakeScene(p: Methods['view3d.scene']['params']): SceneWire {
  const net = p.rail.net, ref = p.rail.ref_net ?? 'GND', job = p.dc_job_id ?? null
  const region = p.region_mm ?? FAKE_RAIL_BOX
  const [x0, y0, x1, y1] = region
  const solved = job !== null
  const empty = x0 === x1 || y0 === y1 || x1 < FAKE_RAIL_BOX[0] || x0 > FAKE_RAIL_BOX[2] || y1 < FAKE_RAIL_BOX[1] || y0 > FAKE_RAIL_BOX[3]
  const dc_status: SceneWire['dc_status'] = solved
    ? { converged: true, warnings: [], return: { converged: true, warnings: [] }, return_error: null, budget_mode: p.rail.gnd_in_budget ? 'rail+return' : 'rail' }
    : null
  const base = { stackup: FAKE_STACKUP, region_mm: region, dc_status, stale_keys: { dc_job_id: job } }
  if (empty) {
    return withBytes({
      ...base, layers: [], vias: [], decaps: [], findings: [],
      empty_reason: `no ${net} copper in the region [${region.join(', ')}] mm`,
    })
  }
  const grid = { x0_mm: 0, y0_mm: 0, h_mm: 2.5, nx: 4, ny: 4 }
  const sheet = (rings: SceneNetWire['rings'], scale: number): SceneNetWire => ({
    rings, j: solved ? { grid, a_per_mm: b64f32(ramp(4, 4, scale)) } : null,
  })
  const pad = (x: number) => ({ outer: sq(x - 0.25, 1.6, x + 0.25, 2.4), holes: [] })
  const layers: SceneWire['layers'] = [
    { name: 'F.Cu', nets: { [net]: sheet([pad(1.75), { outer: sq(1.75, 1.9, 3, 2.1), holes: [] }], 0.6), [ref]: sheet([pad(2.75)], 0.4) } },
    { name: 'In1.Cu', nets: { [ref]: sheet([{ outer: sq(0, 0, 10, 10), holes: [] }], 0.8) } },
    { name: 'In2.Cu', nets: { [net]: sheet([{ outer: sq(0, 0, 10, 10), holes: [sq(4, 4, 5, 5)] }], 1.0) } },
  ]
  const seg = (from: string, to: string, current: number, limit: number) => ({
    from, to, z0_mm: zMid(from), z1_mm: zMid(to), current_a: solved ? current : null, connected: solved ? true : null, limit_a: limit,
  })
  const vias: SceneVia[] = [
    { name: 'via 0', net, at_mm: [3, 2], drill_mm: 0.3, segments: [seg('F.Cu', 'In2.Cu', 1.2, 1.8)] },
    { name: 'via 1', net: ref, at_mm: [2, 3], drill_mm: 0.3, segments: [seg('F.Cu', 'In1.Cu', 1.1, 1.8)] },
    { name: 'via 2', net, at_mm: [8, 8], drill_mm: 0.2, segments: [seg('F.Cu', 'In1.Cu', 2.0, 1.4), seg('In1.Cu', 'In2.Cu', 2.0, 1.4)] },
  ].filter(v => v.at_mm[0] >= x0 && v.at_mm[0] <= x1 && v.at_mm[1] >= y0 && v.at_mm[1] <= y1) as SceneVia[]
  const mounts = fakeMounts(p.rail)
  // group_best_h as the engine gives it: the lowest mount_h of the group's error-free parts over the whole rail
  const groupBest = (g: string) => {
    const hs = mounts.filter(m => m.group === g && m.error === null && m.mount_h !== null).map(m => m.mount_h!)
    return hs.length ? Math.min(...hs) : null
  }
  const decaps: SceneWire['decaps'] = [
    { ref: 'C1', pads: [
      { number: '1', net, layers: ['F.Cu'], rings: [pad(1.75).outer] },
      { number: '2', net: ref, layers: ['F.Cu'], rings: [pad(2.75).outer] },
    ], mount: { ...mounts[0], group_best_h: groupBest(mounts[0].group) } },
  ].filter(() => x0 <= 2.75 && x1 >= 1.75 && y0 <= 2 && y1 >= 2)
  const findings = solved && vias.some(v => v.name === 'via 2')
    ? [finding('VIA-001', 'VIA-CURRENT', 'via 2 carries 2.00 A, over its 1.40 A limit', { net, layer: 'F.Cu', at_mm: [8, 8], value: '2.00 A', limit: '1.40 A' })]
    : []
  return withBytes({ ...base, layers, vias, decaps, findings, empty_reason: null })
}

/** `bytes` as the engine gives it: the UTF-8 length of the whole result, `bytes` included. */
function withBytes(s: Omit<SceneWire, 'bytes'>): SceneWire {
  let bytes = 0
  for (let k = 0; k < 4; k++) {
    const n = new TextEncoder().encode(JSON.stringify({ ...s, bytes })).length
    if (n === bytes) break
    bytes = n
  }
  return { ...s, bytes }
}

const DC_GRID = { x0_mm: 0, y0_mm: 0, h_mm: 5, nx: 2, ny: 2, layers: FAKE_LAYERS }
const via = (name: string, net: string, from: string, to: string, current_a: number): DcVia => ({
  name, at_mm: name === 'via 1' ? [2, 3] : [3, 2], net, from_layer: from, to_layer: to, current_a, connected: true, limit_a: 1.8, uuid: '',
})

/** `dc.result.return` for the demo rail: GND on its own 2 x 2 grid, U1 rising 4 mV. */
export function fakeReturnBlock(ref = 'GND'): ReturnBlockWire {
  return {
    net: ref, converged: true, delta: 0.0002, h_mm: 0.2, grid: DC_GRID,
    j_a_per_mm: FAKE_LAYERS.map((_, i) => b64f32([0.1 * i, 0.2, 0.3, NaN])),
    load_rise_v: { U1: 0.004 }, pad_rise_v: { 'U1.1': 0.004 },
    vias: [via('via 1', ref, 'F.Cu', 'In1.Cu', 1.1)], warnings: [],
  }
}

/** A `dc.result` with the return solved and `"rail+return"` budget (U1: 20 mV drop + 4 mV rise). */
export function fakeDcResult(): DcResultWire {
  return {
    converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.02, band_v: [0.018, 0.022], budget_v: 0.0255, passed: true,
    load_drops: { U1: 0.02 }, pad_drops: { 'U1.1': 0.02 }, grid: DC_GRID,
    drop_mv: FAKE_LAYERS.map(() => b64f32([1, 2, 3, 4])),
    j_a_per_mm: FAKE_LAYERS.map(() => b64f32([4, 3, 2, 1])),
    warnings: [], via_current_max_a: 1.2, vias: [via('via 0', 'VDD', 'F.Cu', 'In2.Cu', 1.2)], findings: [],
    return: fakeReturnBlock(), return_error: null, budget_mode: 'rail+return', load_total_v: { U1: 0.024 },
  }
}

/**
 * `dc.gnd_combined`: `jobRails` maps each known job id to its rail net, in the order the jobs were started (default: `j1`
 * is the demo rail VDD; a transient `dc.run` is never added, as the engine keeps it nowhere). Every rail's return is the demo return, so `k` rails included give `k` times its J and rise. An
 * id not in the map is `unknown job id`; of two jobs of one rail the later started wins (the other is `superseded`).
 */
export function fakeGndCombined(p: Methods['dc.gnd_combined']['params'], jobRails: Record<string, string> = { j1: 'VDD' }): GndCombinedWire {
  const order = Object.keys(jobRails)
  const latest = new Map<string, string>() // rail -> its most recently started job among those given
  for (const id of p.job_ids) {
    const net = jobRails[id]
    if (net !== undefined && (!latest.has(net) || order.indexOf(id) > order.indexOf(latest.get(net)!))) latest.set(net, id)
  }
  const included: string[] = [], skipped: { rail: string; reason: string }[] = []
  for (const id of p.job_ids) {
    const net = jobRails[id]
    if (net === undefined) skipped.push({ rail: id, reason: 'unknown job id' })
    else if (latest.get(net) !== id) skipped.push({ rail: net, reason: 'superseded by a more recent job of this rail' })
    else if (!included.includes(net)) included.push(net)
  }
  const k = included.length
  if (k === 0) {
    return { included: [], skipped, load_rise_v: {}, grid: null, j_a_per_mm: [], rise_mv: [], ref_part: null, vias: [], findings: [] }
  }
  return {
    included, skipped,
    load_rise_v: { U1: 0.004 * k }, grid: DC_GRID,
    j_a_per_mm: FAKE_LAYERS.map((_, i) => b64f32([0.1 * i * k, 0.2 * k, 0.3 * k, NaN])),
    rise_mv: FAKE_LAYERS.map(() => b64f32([0, k, 2 * k, NaN])), ref_part: 'U3', findings: [],
    // the fake scene's GND via (`via 1`, 1.1 A of the demo return) once per included rail
    vias: [{ name: 'via 1', from_layer: 'F.Cu', to_layer: 'In1.Cu', current_a: 1.1 * k, connected: true }],
  }
}

/** The calls a FakeTransport (and FakeClient) answers by default. */
export const FAKE_ANSWERS: Record<string, Answer> = {
  'view3d.scene': fakeScene,
  'dc.gnd_combined': fakeGndCombined,
}
