import type { Transport } from './transport'
import { eng } from '../format'
import { FULLWAVE_DEFAULT_LIMIT_S, isRefused } from './types'
import type {
  FullwaveApplied, FullwaveComparison, FullwaveEstimate, FullwaveEstimateRow, FullwaveLocate, FullwaveMode, FullwavePreset,
  FullwavePresetRow, FullwaveResultWire, PdnResult, Warning,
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
  /** `pdn.start` / `pdn.result` / `pdn.effectiveness` / `pdn.touchstone` with `pdn.progress` notifications */
  readonly pdnJobs = new FakePdnJobs(n => this.notify(n.method, n.params))
  /** `pdn.fullwave.*` (docs/rpc.md), self-contained: delete with the full-wave slice */
  readonly fullwave = new FakeFullwave(n => this.notify(n.method, n.params))
  private answers = new Map<string, Answer>([
    ...Object.entries(FAKE_ANSWERS),
    ['dc.gnd_combined', (p: Methods['dc.gnd_combined']['params']) => fakeGndCombined(p, this.jobRails)],
    ...Object.entries(this.pdnJobs.answers()),
    ...Object.entries(this.fullwave.answers()),
    // with `fw_job_id`: the job's result with the fake check applied, as the engine gives it
    ['pdn.result', this.fullwave.pdnResult(this.pdnJobs.answers()['pdn.result'])],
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
  /** A notification, delivered after the answer being built (a microtask later). */
  notify(method: string, params: unknown) { queueMicrotask(() => this.emit({ method, params })) }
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

// ---------------------------------------------------------------------------------------------------------------------
// PDN jobs (`pdn.start`, `pdn.result`, `pdn.effectiveness`, `pdn.touchstone`; docs/rpc.md "PDN jobs and the plane model").

type Notify = (n: { method: string; params: unknown }) => void

/** A `pdn.run` result on the plane model for the demo rail (a few points; the model fields as the engine fills them). */
export function fakePdnResult(over: Partial<PdnResult> = {}): PdnResult {
  return {
    f: [1e5, 1e6, 1e7, 1e8, 1e9], z: [0.002, 0.004, 0.012, 0.03, 0.2], z_lo: [0.002, 0.004, 0.01, 0.025, 0.15],
    z_hi: [0.002, 0.005, 0.014, 0.035, 0.25], z_target: 0.02, f_max: 1e8,
    markers: { M1: [1e7, 0.012], M2: [1e8, 0.03], M3: null }, unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {},
    findings: [], mounts: [], mount_validated: [true, ''],
    model: '2d',
    ports: [
      { name: 'U1.VDD', kind: 'load', ref: 'U1', at_mm: [5, 5], layer: 'F.Cu', n_vias: 2, connection: 'vias', relief: [] },
      { name: 'C1.1', kind: 'decap', ref: 'C1', at_mm: [3, 2], layer: 'F.Cu', n_vias: 1, connection: 'vias', relief: [] },
      {
        name: 'C2.1', kind: 'decap', ref: 'C2', at_mm: [8, 2], layer: 'F.Cu', n_vias: 0, connection: 'path',
        path_mm: 20, path_r_ohm: 0.0221, path_l_h: 9.4e-9, entries: ['V3'], shared_with: [], relief: [],
      },
      { name: 'C3.1', kind: 'decap', ref: 'C3', at_mm: [6, 6], layer: 'F.Cu', n_vias: 0, connection: 'on_plate', relief: [] },
    ],
    effectiveness: [
      { ref: 'C1', dist_mm: 3.6, l_eff_h: 6e-10, share: 0.4, dz_removed_ohm: 0.002 },
      { ref: 'C2', dist_mm: 4.2, l_eff_h: 9.9e-9, share: 0.05, dz_removed_ohm: 0 },
      { ref: 'C3', dist_mm: 1.4, l_eff_h: 5e-10, share: 0.35, dz_removed_ohm: 0.001 },
    ],
    quality: { h_mm: 1, h2_mm: 0.5, delta: 0.01, peak_shift: 0.002, converged: true, modes: 40, guard_err: 0.001, solve_s: 1.2, unknowns: 900 },
    legacy_z: [0.002, 0.004, 0.011, 0.03, 0.2], other_loads: {}, plane_validated: [true, 'ok'], fullwave: null, hold: [],
    ...over,
  }
}

/** Jobs `p1`, `p2`, ...; a result is kept until `evict(id)` (then 1004, as the engine's retention rule does). */
export class FakePdnJobs {
  private n = 0
  private evicted = new Set<string>()
  result: PdnResult = fakePdnResult()
  constructor(private notify: Notify) {}
  evict(id: string) { this.evicted.add(id) }
  private check(id: string) {
    if (this.evicted.has(id)) throw { code: 1004, message: `job '${id}': result no longer available; run again` }
  }
  answers(): Record<string, Answer> {
    return {
      'pdn.start': () => ({ job_id: `p${++this.n}` }),
      'pdn.result': (p: Methods['pdn.result']['params']) => {
        this.check(p.job_id)
        for (const [phase, steps] of [['mesh', 1], ['sweep', 2]] as const) {
          for (let step = 1; step <= steps; step++) this.notify({ method: 'pdn.progress', params: { job_id: p.job_id, phase, step, steps } })
        }
        return this.result
      },
      'pdn.effectiveness': (p: Methods['pdn.effectiveness']['params']) => {
        this.check(p.job_id)
        return { f_hz: p.f_hz, effectiveness: this.result.effectiveness ?? [], note: null }
      },
      'pdn.touchstone': (p: Methods['pdn.touchstone']['params']) => {
        this.check(p.job_id)
        const ports = this.result.ports ?? []
        return { path: p.path.replace(/(\.s\d+p)?$/, `.s${ports.length}p`), ports }
      },
    }
  }
}

// ---------------------------------------------------------------------------------------------------------------------
// Full-wave check (`pdn.fullwave.*`, docs/rpc.md "Full-wave check"). Self-contained: the app's full-wave slice
// (`store/fullwave.ts`) and this section go together if the check's scope changes.

/** The demo rail's full-wave ports, the sign-off load first: a full check makes one run per port. */
export const FAKE_FW_PORTS = ['U1', 'U3', 'C10', 'C20', 'C30', 'C31', 'C32', 'C33']

/** Each preset of the fake on the demo rail: its mesh, a run's steps, a run's wall time and its ring-down f_lo. */
export const FAKE_FW_PRESETS: Record<FullwavePreset, { cells: number; steps: number; runS: number; fLo: number; validated: [boolean, string] }> = {
  fast: { cells: 1.24e6, steps: 41_000, runS: 540, fLo: 12.4e6, validated: [false, 'fast mesh preset: case 7_slot peak 3.34 % off (limit 3 %)'] },
  standard: { cells: 2.61e6, steps: 52_000, runS: 1310, fLo: 11.8e6, validated: [true, 'standard mesh preset: cases 6, 7_lshape and 7_slot within tolerance'] },
  fine: { cells: 8.9e6, steps: 88_000, runS: 4980, fLo: 11.2e6, validated: [true, 'cases 6, 7_lshape and 7_slot within tolerance'] },
}
const FW_PRESETS: FullwavePreset[] = ['fast', 'standard', 'fine']
/** The engine's reserve for the comparison after the runs (docs/rpc.md: the runs get the limit less 30 s). */
const FW_FINISH_S = 30

/**
 * `pdn.fullwave.estimate` as the engine answers it (docs/rpc.md): each preset's runs (`cached` of them free), whether
 * every run, 1.25 x its time, fits its share of the limit, and the f_lo reached within it; the default the finest
 * validated preset that fits, else `null` with why. `refused` presets are refused with that reason.
 */
export function fakeFullwaveEstimate(mode: FullwaveMode = 'quick', time_limit_s = FULLWAVE_DEFAULT_LIMIT_S, o: { job_id?: string; cached?: number; refused?: Partial<Record<FullwavePreset, string>> } = {}): FullwaveEstimate {
  const runs = mode === 'quick' ? 1 : FAKE_FW_PORTS.length
  const cached = Math.min(o.cached ?? 0, runs)
  const rows: FullwavePresetRow[] = FW_PRESETS.map((preset) => {
    const refused = o.refused?.[preset]
    if (refused) return { preset, refused }
    const p = FAKE_FW_PRESETS[preset]
    const share = (time_limit_s - FW_FINISH_S) / Math.max(1, runs - cached)
    const fits = runs === cached || 1.25 * p.runS <= share
    // a capped run reaches the f_lo of the simulated time its share allows; under a minute, none
    const f_lo_hz = fits ? p.fLo : share < 60 ? null : Number((p.fLo * (1.25 * p.runS) / share).toPrecision(3))
    return {
      preset, validated: p.validated, cells: p.cells, steps: p.steps, runs, cached_runs: cached, seconds: (runs - cached) * p.runS,
      fits, capped: !fits, f_lo_hz, limit_s: 60 * Math.ceil(((runs - cached) * 1.25 * p.runS + FW_FINISH_S + 120) / 60), note: null,
    }
  })
  const ok = rows.filter((r): r is FullwaveEstimateRow => !isRefused(r) && r.validated[0])
  const pick = [...ok].reverse().find((r) => r.fits)
  const notOk = rows.filter((r) => isRefused(r) || !r.validated[0]).map((r) => (isRefused(r) ? `${r.preset}: ${r.refused}` : r.validated[1]))
  const why = pick ? `${pick.preset}: the finest validated preset that fits the time limit`
    : ok.length ? `no validated preset fits the time limit (with its margin), so none is preselected: ${ok.map((r) => `${r.preset} ${(r.seconds / 60).toFixed(1)} min`).join(', ')} estimated${notOk.map((w) => `; ${w}`).join('')}`
      : `no preset can run: ${notOk.join('; ')}`
  const top = pick ?? null
  return {
    job_id: o.job_id ?? 'p1', mode, time_limit_s, f_top_hz: 3e8, default: top ? top.preset : null, why, presets: rows,
    cells: top?.cells ?? null, steps: top?.steps ?? null, runs: top?.runs ?? null, seconds: top?.seconds ?? null,
    f_lo_hz: top?.f_lo_hz ?? null, cached_runs: top?.cached_runs ?? null,
  }
}

/** A §6.6 comparison that passes: both resonances within 3 %, |Z| within 2 dB. */
export const FAKE_FW_PASS: FullwaveComparison = {
  peaks: [[3.12e7, 3.18e7, 0.0192], [2.41e8, 2.47e8, 0.0249]], max_db: 1.12, at_hz: 1.62e8, passed: true, causes: [],
  band: [1.18e7, 3e8], judged: [1.3e7, 2.8e8], worst: 'Z_in at U1', peak_tol: 0.03, db_tol: 2, compared: true, reason: '',
}
/** One that flags: a resonance 5.45 % off, one with no partner, |Z| 3.4 dB apart. */
export const FAKE_FW_FLAG: FullwaveComparison = {
  peaks: [[3.12e7, 3.29e7, 0.0545], [2.41e8, null, null]], max_db: 3.4, at_hz: 2.1e8, passed: false,
  causes: [
    'edge fringing on a small plane: the 2D model holds 60 % of it (the plane is 18 x 12 mm)',
    'plate-edge coupling between the cavity plates and the layers next to them',
  ],
  band: [1.18e7, 3e8], judged: [1.3e7, 2.8e8], worst: 'Z_in at U1', peak_tol: 0.03, db_tol: 2, compared: true, reason: '',
}

/** `pdn.fullwave.result` of a check of the fake PDN job (`fakePdnResult`'s frequencies), PASS unless `over` says otherwise. */
export function fakeFullwaveResult(mode: FullwaveMode = 'quick', over: Partial<FullwaveResultWire> = {}): FullwaveResultWire {
  const pdn = fakePdnResult()
  const f_lo_hz = over.f_lo_hz ?? FAKE_FW_PRESETS.standard.fLo
  const f = [1.2e7, 2e7, 5e7, 1e8, 2e8, 5e8, 1e9].filter((x) => x >= f_lo_hz)
  const z_fw = f.map((x) => Number((0.012 * Math.pow(x / 1.2e7, 0.6)).toPrecision(3)))
  const comparison = over.comparison === undefined ? FAKE_FW_PASS : over.comparison
  const used = mode === 'full' && !!comparison?.compared
  return {
    fw_job_id: 'fw1', job_id: 'p1', mode, preset: 'standard', time_limit_s: FULLWAVE_DEFAULT_LIMIT_S, capped: false, rung_down: true, f_lo_hz,
    f_top_hz: 1e9, ports: FAKE_FW_PORTS, runs: mode === 'quick' ? 1 : FAKE_FW_PORTS.length,
    cells: FAKE_FW_PRESETS.standard.cells, r_t: 0.25, f, z_fw, comparison,
    signoff: { f: pdn.f, z: pdn.z, z_lo: pdn.z_lo, z_hi: pdn.z_hi, source: pdn.f.map((x) => (used && x >= f_lo_hz ? 'fullwave' : '2d')) },
    validated: FAKE_FW_PRESETS[over.preset ?? 'standard'].validated, used, notes: [], seconds: 1318,
    ...over,
  }
}

/** |Z| at `x` on a curve, log-log between its samples; NaN outside it. */
function logAt(fs: number[], zs: number[], x: number): number {
  const i = fs.findIndex((v) => v >= x)
  if (i < 0 || !(x >= fs[0])) return NaN
  if (fs[i] === x) return zs[i]
  const t = Math.log(x / fs[i - 1]) / Math.log(fs[i] / fs[i - 1])
  return Math.exp(Math.log(zs[i - 1]) + t * (Math.log(zs[i]) - Math.log(zs[i - 1])))
}

/** "841 kHz to 1.12 MHz", "4.10 to 17.3 MHz", or one point: as the engine's findings say a span. */
function span(lo: number, hi: number): string {
  const a = eng(lo, 'Hz'), b = eng(hi, 'Hz')
  if (a === b) return a
  return a.split(' ')[1] === b.split(' ')[1] ? `${a.split(' ')[0]} to ${b}` : `${a} to ${b}`
}

/** The engine's finding id prefix of a rule (findings.py `_PREFIX`) for the rules a check's sign-off changes. */
const PDN_RULES = new Set(['PDN-TARGET', 'PDN-FMAX', 'PDN-CAVITY', 'PDN-FULLWAVE'])

/**
 * `pdn.result` with `fw_job_id` as the engine gives it (docs/rpc.md, spec §7.3), for a PDN result `base` and a check `r`
 * (`pdn.fullwave.result`): `stale` (the check not current for that PDN job) changes nothing but `fullwave`. A current full
 * check that was compared signs off: from its f_lo up the curve and its band are the point-by-point maximum of the 2D
 * |Z_in| and the full-wave's (the fake has no full-wave band: its |Z| bounds the band), M1 and M2 are read on it and M3
 * keeps the 2D mode with the worse |Z| there; the PDN-TARGET and PDN-FMAX findings are those of the sign-off curve. A
 * disagreement (compared, not passed) is a PDN-FULLWAVE warning, quick or full. Finding ids are numbered as the engine's
 * (fail, warn, info; per prefix).
 */
export function fakeWithCheck(base: PdnResult, r: FullwaveResultWire, stale = false): PdnResult {
  const compared = !!r.comparison?.compared
  const used = !stale && r.mode === 'full' && compared
  const zfw = base.f.map((x) => (used && x >= r.f_lo_hz ? logAt(r.f, r.z_fw, x) : NaN))
  const on = zfw.map((v) => Number.isFinite(v))
  const worse = (a: number[]) => a.map((v, i) => (on[i] ? Math.max(v, zfw[i]) : v))
  const z = worse(base.z), z_lo = worse(base.z_lo), z_hi = worse(base.z_hi)
  const zt = base.z_target, fm = base.f_max
  let markers = base.markers
  let findings = base.findings
  if (used) {
    const k = base.f.indexOf(fm), m3 = base.markers.M3
    const z3 = m3 ? logAt(r.f, r.z_fw, m3[0]) : NaN
    const m2: [number, number] = k >= 0 ? [fm, z[k]] : base.markers.M2
    // the worst point of each run of frequencies up to f_max over the target (with f_max itself, as M2)
    const band = base.f.map((x, i) => [x, z[i]] as [number, number]).filter(([x]) => x <= fm)
    if (!band.length || band[band.length - 1][0] < fm) band.push(m2)
    const runs: [number, number][][] = []
    band.forEach((p, i) => { if (p[1] > zt) { if (i > 0 && band[i - 1][1] > zt) runs[runs.length - 1].push(p); else runs.push([p]) } })
    const worst = (run: [number, number][]) => run.reduce((a, b) => (b[1] > a[1] ? b : a))
    markers = { M1: runs.length ? worst(runs[0]) : null, M2: m2, M3: m3 && Number.isFinite(z3) ? [m3[0], Math.max(m3[1], z3)] : m3 }
    const tpl = (rule: string) => base.findings.find((x) => x.rule === rule)
    const fmaxFails = m2[1] > zt
    const target = runs.filter((run) => !(fmaxFails && worst(run)[0] >= fm)).map((run) => {
      const [f, zz] = worst(run), lo = run[0][0], hi = run[run.length - 1][0], t = tpl('PDN-TARGET')
      return {
        ...(t ?? { severity: 'fail' as const, net: null, layer: null, at_mm: null, parts: [], vias: [], items: [], fix: 'Add or move capacitors for this band.' }),
        id: '', rule: 'PDN-TARGET', title: `|Z| exceeds target ${eng(lo, 'Hz') === eng(hi, 'Hz') ? 'at' : 'from'} ${span(lo, hi)}`,
        why: `|Z| of the sign-off curve (the worse of 2D and full-wave from f_lo ${eng(r.f_lo_hz, 'Hz')} up) is over the ${eng(zt, 'Ω')} target from ${span(lo, hi)} and peaks at ${eng(zz, 'Ω')} at ${eng(f, 'Hz')}.`,
        value: eng(zz, 'Ω'), limit: eng(zt, 'Ω'), f_hz: f,
      }
    })
    const t = tpl('PDN-FMAX')
    const fmax = fmaxFails ? [{
      ...(t ?? { severity: 'fail' as const, net: null, layer: null, at_mm: null, parts: [], vias: [], items: [], fix: 'Lower |Z| at the top of the band.' }),
      id: '', rule: 'PDN-FMAX', title: `|Z| exceeds target at ${eng(fm, 'Hz')} (top of the band)`,
      why: `At the upper edge of the band, ${eng(fm, 'Hz')}, |Z| of the sign-off curve is ${eng(m2[1], 'Ω')} against the ${eng(zt, 'Ω')} target.`,
      value: eng(m2[1], 'Ω'), limit: eng(zt, 'Ω'), f_hz: fm,
    }] : []
    findings = [...target, ...fmax, ...base.findings.filter((x) => x.rule !== 'PDN-TARGET' && x.rule !== 'PDN-FMAX')]
  }
  findings = findings.filter((x) => x.rule !== 'PDN-FULLWAVE')
  const c = r.comparison
  if (!stale && c && c.compared && !c.passed) {
    // findings.py `_fullwave_finding`: the headline is the rule that failed most against its limit (a resonance with no
    // partner leads), else |Z| off the resonances in dB
    const moved = c.peaks.filter(([, , x]) => x === null || Math.abs(x) > c.peak_tol)
    const ratio = (x: number | null) => (x === null ? Infinity : Math.abs(x) / c.peak_tol)
    const peak = moved.length ? moved.reduce((a, b) => (ratio(b[2]) > ratio(a[2]) ? b : a)) : undefined
    const lead = !!peak && ratio(peak[2]) >= (c.max_db > c.db_tol ? c.max_db / c.db_tol : 0)
    const at = lead ? (peak![0] ?? peak![1]!) : c.at_hz
    const title = !lead ? `Full-wave and 2D disagree at ${eng(at, 'Hz')}`
      : peak![2] !== null ? `Full-wave and 2D disagree on the resonance at ${eng(at, 'Hz')}`
        : `Full-wave and 2D disagree: a resonance at ${eng(at, 'Hz')} ${peak![0] === null ? 'only the full-wave has' : 'only the 2D model has'}`
    findings.push({
      id: '', severity: 'warn', rule: 'PDN-FULLWAVE', title,
      why: `The full-wave ${r.mode} check (openEMS, from f_lo ${eng(r.f_lo_hz, 'Hz')}) disagrees with the 2D plane model. Likely causes, most likely first: ${c.causes.join('; ')}.`,
      fix: r.mode === 'full' ? 'Check the causes named, most likely first; the verdict already uses the worse of the two curves.'
        : 'Run the full check (every port excited): with it the sign-off curve is the worse of the two models from f_lo up.',
      net: base.findings[0]?.net ?? null, layer: null, at_mm: null, f_hz: at,
      value: !lead ? `${c.max_db.toFixed(1)} dB` : peak![2] === null ? 'no partner' : `${peak![2] >= 0 ? '+' : ''}${(peak![2] * 100).toFixed(1)} %`,
      limit: lead ? `${c.peak_tol * 100} %` : `${c.db_tol} dB`, parts: [], vias: [], items: [],
    })
  }
  const SEV = ['fail', 'warn', 'info']
  const count = new Map<string, number>()
  findings = [...findings].sort((a, b) => SEV.indexOf(a.severity) - SEV.indexOf(b.severity)).map((x) => {
    if (!PDN_RULES.has(x.rule)) return x
    const n = (count.get('PDN') ?? 0) + 1
    count.set('PDN', n)
    return { ...x, id: `PDN-${String(n).padStart(3, '0')}` }
  })
  const warnings: Warning[] = [...base.warnings]
  if (!stale && !r.validated[0]) warnings.push({ text: `full-wave check on the ${r.preset} mesh preset, not validated: ${r.validated[1]}`, severity: 'unvalidated' })
  if (!stale && r.capped) warnings.push({ text: `full-wave: a run was stopped by the time limit: trusted above f_lo ${eng(r.f_lo_hz, 'Hz')} only`, severity: 'caution' })
  const fullwave: FullwaveApplied = {
    fw_job_id: r.fw_job_id, key: `fake-${r.fw_job_id}`, mode: r.mode, preset: r.preset, stale, used, capped: r.capped, f_lo: r.f_lo_hz,
    f_top: r.f_top_hz, r_t: r.r_t, ports: r.ports, runs: r.runs, cells: r.cells, rung_down: r.rung_down, validated: r.validated,
    comparison: r.comparison, source: used ? base.f.map((_, i) => (on[i] && zfw[i] > base.z[i] ? 'fullwave' : '2d')) : null,
    f_fw: compared && !stale ? r.f : null, z_fw: compared && !stale ? r.z_fw : null, notes: r.notes,
  }
  return { ...base, z, z_lo, z_hi, markers, findings, warnings, fullwave }
}

/**
 * The `pdn.fullwave.*` methods as the engine serves them (docs/rpc.md), on the fake demo rail: one check at a time; a run
 * notifies its progress at once (the estimate, then each run's set-up and half its steps) and its result is ready on the
 * next `pdn.fullwave.result`; a cancelled check's result is 1008 `cancelled`. `result` overrides the result's fields.
 */
export class FakeFullwave {
  private n = 0
  /** the check holding the engine's one-check slot: a cancelled one keeps it until it has ended (its result fetched) */
  private active: string | null = null
  private cancelled = new Set<string>()
  private checks = new Map<string, { job_id: string; mode: FullwaveMode; preset: FullwavePreset; time_limit_s: number }>()
  private defaults = new Map<string, FullwavePreset | null>()
  openems: FullwaveLocate = { found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' }
  /** runs already in the engine's run cache, as each estimate counts them */
  cached = 0
  refused: Partial<Record<FullwavePreset, string>> = {}
  result: Partial<FullwaveResultWire> = {}
  /** a check that fails: its result is this error */
  fail: { code: number; message: string } | null = null
  /** the engine judges every check stale where it is applied (`pdn.result` with `fw_job_id`): its model changed since */
  stale = false
  constructor(private notify: Notify) {}
  /** `pdn.fullwave.result` of a check, its errors as the engine's (the check has ended: its slot is free). */
  private resultOf(id: string): FullwaveResultWire {
    const c = this.checks.get(id)
    if (!c) throw { code: -32602, message: `unknown fw_job_id '${id}'` }
    if (this.active === id) this.active = null
    if (this.cancelled.has(id)) throw { code: 1008, message: 'cancelled' }
    if (this.fail) throw this.fail
    return fakeFullwaveResult(c.mode, { fw_job_id: id, job_id: c.job_id, preset: c.preset, time_limit_s: c.time_limit_s, validated: FAKE_FW_PRESETS[c.preset].validated, cells: FAKE_FW_PRESETS[c.preset].cells, ...this.result })
  }
  /**
   * `pdn.result` with `fw_job_id`: `base` (the PDN job's result) with the check applied (`fakeWithCheck`), waited for; a
   * check that failed or was cancelled gives its error. A check of another PDN job is stale there (the fake has no model
   * to rebuild), as is every check while `stale` is set.
   */
  apply(base: PdnResult, p: { job_id: string; fw_job_id: string }): PdnResult {
    const r = this.resultOf(p.fw_job_id)
    return fakeWithCheck(base, r, this.stale || p.job_id !== r.job_id)
  }
  /** A `pdn.result` answer that honours `fw_job_id`: `answer` gives the job's own result. */
  pdnResult(answer: Answer): Answer {
    return (p: Methods['pdn.result']['params'], ...rest: unknown[]) => {
      if (p.fw_job_id === undefined) return (answer as (...a: unknown[]) => unknown)(p, ...rest)
      const base = (answer as (...a: unknown[]) => unknown)({ job_id: p.job_id }, ...rest)
      return base instanceof Promise ? base.then((b) => this.apply(b as PdnResult, p as { job_id: string; fw_job_id: string })) : this.apply(base as PdnResult, p as { job_id: string; fw_job_id: string })
    }
  }
  answers(): Record<string, Answer> {
    return {
      'pdn.fullwave.locate': (p: Methods['pdn.fullwave.locate']['params']) =>
        p.path !== undefined && p.path !== this.openems.path ? { found: false, path: null, version: null } : this.openems,
      'pdn.fullwave.estimate': (p: Methods['pdn.fullwave.estimate']['params']) => {
        if (!this.openems.found) throw { code: 1007, message: 'openEMS not found: give its path with pdn.fullwave.locate (or set EMSOLVER_OPENEMS)' }
        if (this.active) throw { code: -32602, message: `a full-wave check is already running (${this.active}): estimate when it has ended, or cancel it (pdn.fullwave.cancel)` }
        const e = fakeFullwaveEstimate(p.mode, p.time_limit_s ?? FULLWAVE_DEFAULT_LIMIT_S, { job_id: p.job_id, cached: this.cached, refused: this.refused })
        this.defaults.set(`${p.job_id}/${p.mode}/${e.time_limit_s}`, e.default)
        return e
      },
      'pdn.fullwave.run': (p: Methods['pdn.fullwave.run']['params']) => {
        if (!this.openems.found) throw { code: 1007, message: 'openEMS not found: give its path with pdn.fullwave.locate (or set EMSOLVER_OPENEMS)' }
        const time_limit_s = p.time_limit_s ?? FULLWAVE_DEFAULT_LIMIT_S
        const preset = p.preset ?? this.defaults.get(`${p.job_id}/${p.mode}/${time_limit_s}`)
        if (!preset) throw { code: -32602, message: 'pass \'preset\' (fast, standard or fine), or call pdn.fullwave.estimate with the same job_id, mode, region_mm and time_limit_s first: its default is then run' }
        if (!FW_PRESETS.includes(preset)) throw { code: -32602, message: 'parameter \'preset\' must be one of fast, standard, fine' }
        if (this.active) throw { code: -32602, message: `a full-wave check is already running (${this.active}): cancel it (pdn.fullwave.cancel) or wait for its result` }
        const id = this.active = `fw${++this.n}`
        this.checks.set(id, { job_id: p.job_id, mode: p.mode, preset, time_limit_s })
        const e = fakeFullwaveEstimate(p.mode, time_limit_s, { cached: this.cached }).presets.find((r) => r.preset === preset) as FullwaveEstimateRow
        const runs = e.runs, at = { fw_job_id: id, preset, excite: null, step: null, steps: null, cached: false }
        this.notify({ method: 'pdn.fullwave.progress', params: { ...at, phase: 'estimate', run: null, runs: null, eta_s: null } })
        this.notify({ method: 'pdn.fullwave.progress', params: { ...at, phase: 'estimate', run: 0, runs, steps: e.steps, eta_s: e.seconds } })
        const per = e.seconds / Math.max(1, runs)
        for (let run = 1; run <= runs; run++) {
          const left = per * (runs - run + 1), excite = FAKE_FW_PORTS[p.mode === 'quick' ? 0 : run - 1]
          this.notify({ method: 'pdn.fullwave.progress', params: { ...at, phase: 'setup', run, runs, excite, eta_s: left } })
          this.notify({ method: 'pdn.fullwave.progress', params: { ...at, phase: 'run', run, runs, excite, step: e.steps / 2, steps: 2 * e.steps, eta_s: left - per / 2 } })
        }
        return { fw_job_id: id }
      },
      // answered at once; the check keeps the engine's slot until it has ended (its result, 1008, fetched), as the
      // engine frees it only when the check's thread ends
      'pdn.fullwave.cancel': (p: Methods['pdn.fullwave.cancel']['params']) => {
        if (!this.checks.has(p.fw_job_id)) throw { code: -32602, message: `unknown fw_job_id '${p.fw_job_id}'` }
        if (this.active !== p.fw_job_id) return { cancelled: false }
        this.cancelled.add(p.fw_job_id)
        return { cancelled: true }
      },
      'pdn.fullwave.result': (p: Methods['pdn.fullwave.result']['params']) => this.resultOf(p.fw_job_id),
    }
  }
}
