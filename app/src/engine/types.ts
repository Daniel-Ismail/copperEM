// Mirrors docs/rpc.md. Field names are as on the wire (snake_case).

export type Severity = 'info' | 'caution' | 'unvalidated'
/** A warning; `layer` and `at_mm` ([x, y] mm) are set on the board's zone-fill warnings that dc.result and pdn.run carry for the rail. */
export interface Warning { text: string; severity: Severity; net?: string; code?: string; layer?: string; at_mm?: [number, number] }

export type NetClass = 'power' | 'switching' | 'high_speed' | 'rf' | 'analog' | 'low_speed'

export interface Footprint {
  ref: string
  value: string
  lib_id: string
  layer: string
  at_mm: [number, number]
  angle_deg: number
  bbox_mm: [number, number, number, number]
  /** KiCad item uuid, '' when the file has none */
  uuid: string
}

export interface BoardInfo {
  board_id: string
  /** opened from a running KiCad (maybe unsaved): never signed off */
  live: boolean
  /** sha256 of the board text */
  sha256: string
  layers: string[]
  nets: string[]
  warnings: Warning[]
  outline_mm: [number, number][]
  /** copper layers in stackup order, F.Cu first */
  stackup: { name: string; thickness_mm: number }[]
  footprints: Footprint[]
}

/** Provenance of a result solved on a live board (a snapshot of KiCad's open board): `stale` once KiCad's board differs or the link is gone. */
export interface LiveProvenance { sha256: string; snapshotPath: string; stale: boolean }

export interface Ring { outer: [number, number][]; holes: [number, number][][] }
export interface Track { net: string; start: [number, number]; end: [number, number]; width: number; uuid: string }
/** Every via on the board appears in every layer's geometry; `layers` are its two end layers. */
export interface Via {
  net: string
  at: [number, number]
  d: number
  drill: number
  layers: [string, string]
  uuid: string
}
export interface Zone {
  net: string
  /** one ring per filled polygon of the zone (KiCad fills are fractured, so no holes of their own) */
  rings: [number, number][][]
}
export interface LayerGeometry {
  layer: string
  nets: Record<string, Ring[]>
  tracks: Track[]
  vias: Via[]
  pads: { ref: string; number: string; net: string; poly: [number, number][]; uuid: string }[]
  zones: Zone[]
  arcs: { net: string; points: [number, number][]; width: number; uuid: string }[]
}

export interface ClassifiedNet { net: string; cls: NetClass; rule: number; reason: string; confirmed: boolean }

/**
 * A part that could feed a suggested rail; best first. One without a pad on the return net needs a return source:
 * `return_ref` is the suggested one, `null` when the board does not decide (`return_reason` says why).
 */
export interface RailSourceOption { ref: string; value: string; reason: string; on_ref_net: boolean; return_ref: string | null; return_reason: string }
export interface RailReturnOption { ref: string; value: string; reason: string }
/** How a jumper is on the real board. */
/** '1-2' and '2-3': the positions of a jumper between three nets, by its pads */
export type JumperState = 'open' | 'bridged' | '1-2' | '2-3'
/**
 * A jumper on a rail. `other`: the net it joins this one to, '' for none (a three-way jumper set elsewhere). `drawn`: as in KiCad, '' when the
 * symbol does not say; `state` '': a three-way jumper nobody has decided. `conflict`: both sides have a supply of their own. `ways`: of a
 * three-way jumper, position -> the nets it joins. `board`: a whole board (a Nucleo) on it that may drive the supply itself.
 */
export interface RailJumper { ref: string; value: string; other: string; drawn: JumperState | ''; state: JumperState | ''; set_by_user: boolean; conflict: boolean; ways?: Partial<Record<JumperState, string[]>>; board?: string }
/** A starting value for a load's current, never confirmed. `amps` null: none that would be safe; `why` says what to look up. */
export interface CurrentHint { amps: number | null; basis: 'datasheet' | 'assumed'; why: string }
/** A part on a suggested rail that may draw current. */
export interface RailLoadOption {
  ref: string; value: string; kind: 'chip' | 'regulator' | 'connector' | 'link' | 'other'; reason: string; pads: number; on_ref_net: boolean
  /** false: probably draws no supply current here */
  likely: boolean
  current?: CurrentHint | null
  /** the nets it passes the supply on to (a link) or makes from it (a converter): their loads are its current */
  feeds?: string[]
  /** it makes them as a switching converter */
  switching?: boolean
}
export interface RailSuggestion {
  net: string; ref_net: string | null
  voltage: number | null; voltage_reason: string
  /** null: several parts could feed the net, or none looks like a supply (`source_reason` says which) */
  source: string | null; source_reason: string
  sources: RailSourceOption[]
  loads: RailLoadOption[]
  /** the parts to choose a return source from, suggested ones first */
  returns: RailReturnOption[]
  jumpers?: RailJumper[]
}
export interface RailSuggestions { rails: RailSuggestion[]; skipped: { net: string; reason: string }[] }

export interface Finding {
  id: string
  severity: 'fail' | 'warn' | 'info'
  rule: string
  title: string
  why: string
  fix: string
  net: string | null
  layer: string | null
  at_mm: [number, number] | null
  f_hz: number | null
  value: string | null
  limit: string | null
  /** reference designators the finding is about */
  parts: string[]
  /** barrel names as in DcVia.name */
  vias: string[]
  /** KiCad uuids of those parts' footprints and vias/pads */
  items: string[]
}

import type { LinkStackupLayer } from '../link/types'
export interface StackupCompare { same: boolean; differences: string[] }

export interface RailPart { ref: string }
export interface Rail {
  net: string
  ref_net?: string
  voltage: number
  ripple_pct?: number
  budget_pct?: number
  load_step_a?: number
  fmax_hz?: number
  temp_c?: number
  source: { ref: string }
  /** the part whose return-net pads take the return current; absent = the source itself */
  return_source?: { ref: string }
  /**
   * `min_a`: the lowest current, used by the power tree's worst case (absent: 0 A). `assumed`: where the current comes from
   * while it is a suggestion the user has not confirmed; with one the rail is never signed off
   */
  sinks: { ref: string; current_a: number; min_a?: number; assumed?: string }[]
  port?: { ref: string }
  vrm?: { r_ohm: number; l_h: number; source?: string }
  /** project overrides per decap group (`esl_body_h` among them: the body ESL used with `computed_mount_l`) */
  decap?: Record<string, unknown>[]
  /** budget = rail drop + GND rise from this rail's own return; absent = off (projects saved before the switch) */
  gnd_in_budget?: boolean
  /** decap mounting inductance from the board geometry instead of the flat default; absent = off */
  computed_mount_l?: boolean
  /** `"2d"` (plane-pair field solve, the default and what an absent key means) or `"cavity"` (the legacy rectangular cavity) */
  plane_model?: PlaneModel
  /**
   * the project's `[pdn] local_two_pad`, on every rail: `false` leaves two-pad parts out of the local correction (a
   * part in the relief form aside); absent = on
   */
  local_two_pad?: boolean
}
export type PlaneModel = '2d' | 'cavity'

export interface GridInfo { x0_mm: number; y0_mm: number; h_mm: number; nx: number; ny: number }
/** The two solves of one DC job: the rail and, beside it, its GND return. */
export type DcPhase = 'rail' | 'return'
/**
 * `h` is the cell size of the solve about to start, in metres (the engine's own unit; every `_mm` field is millimetres).
 * Each `phase` counts its own `step` of `steps`, and the two phases' notifications interleave (absent: an engine that
 * solved the rail only).
 */
export interface DcProgress { job_id: string; phase?: DcPhase; step: number; steps: number; h: number }
/** A solver log line; `severity` is set on lines that carry a result warning. */
export interface LogLine { t: number; level: 'info' | 'warn' | 'error'; text: string; severity?: Severity; /** the result warning's stable code (`ZONE-STALE`, `ZONE-UNFILLED`, ...) */ code?: string }

export interface DcVia {
  name: string
  at_mm: [number, number]
  net: string
  from_layer: string
  to_layer: string
  current_a: number
  connected: boolean
  limit_a: number | null
  /** KiCad uuid of the via, or of the plated pad for a `pad <ref>.<number>` entry */
  uuid: string
}

export type BudgetMode = 'rail' | 'rail+return'

/** `dc.result.return`: the rail's GND return solve. Rises are magnitudes (V); via currents in the physical return direction. */
export interface ReturnBlockWire {
  net: string
  /** the part whose pads are the 0 V of the return */
  source_ref?: string
  converged: boolean
  delta: number | null
  h_mm: number
  grid: GridInfo & { layers: string[] }
  /** base64 float32 (ny, nx) per layer, A/mm */
  j_a_per_mm: string[]
  load_rise_v: Record<string, number>
  /** per pad (`U1.B2`), V */
  pad_rise_v: Record<string, number>
  vias: DcVia[]
  warnings: Warning[]
}

export interface DcResultWire {
  converged: boolean
  delta: number | null
  h_mm: number
  max_drop_v: number
  /** max drop at copper thickness +10 % and -10 % (V): [low, high]; high is `null` when the supply of a power tree collapses then */
  band_v: [number, number | null]
  budget_v: number
  /** `null` with `"rail+return"` and no solved return (not evaluated) */
  passed: boolean | null
  load_drops: Record<string, number>
  pad_drops: Record<string, number>
  grid: GridInfo & { layers: string[] }
  /** base64 float32 (ny, nx) per layer, mV */
  drop_mv: string[]
  /** base64 float32 (ny, nx) per layer, A/mm */
  j_a_per_mm: string[]
  warnings: Warning[]
  via_current_max_a: number
  vias: DcVia[]
  findings: Finding[]
  /** the GND return solve; `null` when not solved (`return_error` says why) */
  return: ReturnBlockWire | null
  return_error: string | null
  budget_mode: BudgetMode
  /** per load: rail drop + GND rise from this rail's own return (V); only with `"rail+return"` and a solved return */
  load_total_v: Record<string, number> | null
  /** a rail solved in the power tree (`tree.run`): each load's worst load combination on the shared ground */
  tree?: TreeRail | null
  /** how close each layer of the rail, and of its return, comes to a current limit */
  current_layers?: { rail: LayerPeak[]; return?: LayerPeak[] }
}

// ---- signal integrity (docs/rpc.md "Signal integrity") ----
/** An impedance some nets must have: "single", each net against its planes; "diff", each pair. */
export interface SiTarget {
  label: string; kind: 'single' | 'diff'; ohm: number; tol_pct: number; nets?: string[]; pairs?: [string, string][]
  /** rise time of the signal; without one no short stretch is excused */
  rise_ps?: number
  /** the largest delay difference inside each pair; without one it is shown, not checked */
  skew_ps?: number
  confirmed?: boolean
}
/** Signals whose delays or lengths must agree; a pair counts as one signal. */
export interface SiGroup {
  name: string; limit: number; unit: 'ps' | 'mm'; nets?: string[]; pairs?: [string, string][]
  start?: string; end?: string
  /** a net every other one is compared with, instead of with each other */
  reference?: string
  confirmed?: boolean
}
/** A broken reference plane the user accepts, at one place of one net. */
/** length_mm: of the break when it was accepted; a longer one asks again */
export interface SiAccepted { net: string; layer: string; x_mm: number; y_mm: number; length_mm: number; reason: string }
/** The project's `[si]`. */
export interface SiSpec { targets: SiTarget[]; groups: SiGroup[]; accepted: SiAccepted[]; series?: string[]; etch_um?: number; mask_eps_r?: number }
export interface SiSuggestion {
  targets: { label: string; kind: 'single' | 'diff'; ohm: number | null; nets?: string[]; pairs?: [string, string][]; reason: string }[]
  groups: { name: string; nets: string[]; pairs: [string, string][]; start: string; end: string; reason: string }[]
  series: { ref: string; value: string; nets: string[]; reason: string }[]
  pairs: [string, string][]; signals: string[]; references: string[]; netclasses: Record<string, string>
}
export type SiStatus = 'pass' | 'warn' | 'fail' | 'held'
/** One target member or one matching group, judged. `held`: why it cannot be signed off. */
export interface SiCheck {
  kind: 'impedance' | 'match'; label: string; nets: string[]; status: SiStatus; passed: boolean | null; held: string[]; warnings: string[]
  z_min: number | null; z_max: number | null; z_mean: number | null
  out: { net: string; layer: string; at_mm: [number, number]; length_mm: number; z: number; rho: number }[]
  rho: number | null; rho_limit: number | null; skew_ps: number | null; skew_passed: boolean | null
  delay_ps: number | null; length_mm: number | null; spread: number | null; unit: string
  rows: { nets: string[]; start: string; end: string; delay_ps: number | null; length_mm: number | null; off: number | null }[]
}
/** `[x0, y0, x1, y1, width, layer, z, z_diff, delay_ps, section, own, flags]` (mm, ohm); flags: 1 in a pad, 2 coupled, 4 broken plane. */
export type SiPiece = [number, number, number, number, number, number, number | null, number | null, number, number, number, number]
export interface SiEnd {
  start: string; end: string; delay_ps: number; length_mm: number; package_ps: number; vias_mm: number; by_layer_mm: Record<string, number>
  steps: { kind: string; net: string; layer: string; layer2?: string; ref?: string; length_mm: number; width_mm: number; edge: unknown }[]
  stubs: { length_mm: number; at_mm: [number, number]; end: string; kind: string }[]
}
/** One cut through the board in um; z goes down from the top. */
export interface SiSection {
  signals: [number, number, number, number][]; refs: [number, number, number, number][]
  slabs: [number, number, number][]; coats: [number, number, number, boolean][]
  z0: number[]; eps_eff: number[]; c_pf_m: number[][]; l_nh_m: number[][]; delta: number; converged: boolean
}
export interface SiResult {
  signed: boolean; checks: SiCheck[]; findings: Finding[]; layers: string[]
  nets: { net: string; signal: string[]; pieces: SiPiece[] }[]; fields: string[]
  paths: { nets: string[]; ends: SiEnd[]; unreached: { pin: string; why: string }[]; breaks: { net: string; layer: string; at_mm: [number, number]; length_mm: number }[] }[]
  sections: SiSection[]
  /** what KiCad's tuning profiles take, per layer */
  layer_delay_ps_mm: Record<string, number>
  references: string[]
  accepted: { net: string; layer: string; at_mm: [number, number]; length_mm: number; reason: string }[]
  unused_accepted: { net: string; layer: string; x_mm: number; y_mm: number }[]
  warnings: Warning[]
}
/** `si.trace_result`: the signal of one net as clicked in KiCad. Without a target of the project (`by` not 'target') nothing is judged. */
export interface TraceResult {
  net: string; nets: string[]; kind: 'single' | 'diff'; by: 'target' | 'name' | ''
  target: { label: string; ohm: number; tol_pct: number; confirmed: boolean; status: SiStatus; inside: boolean | null } | null
  z_min: number | null; z_max: number | null; z_mean: number | null
  /** the clicked track or arc itself; null for a via or a whole net */
  here: { layer: string; width_mm: number; length_mm: number; z_min: number | null; z_max: number | null; delay_ps: number; broken_mm: number } | null
  layers: { layer: string; length_mm: number; z_min: number | null; z_max: number | null; planes: string[] }[]
  /** from the start pad to the farthest one */
  path: { from: string; to: string; delay_ps: number; length_mm: number } | null
  skew_ps: number | null; skew_limit_ps: number | null
  breaks: { net: string; layer: string; at_mm: [number, number]; length_mm: number; accepted: string | null }[]
  held: string[]; findings: Finding[]
  /** `[x0, y0, x1, y1, width, layer, broken]` in mm; layer: an index into `board_layers` */
  drawing: [number, number, number, number, number, number, number][]
  board_layers: string[]
}
/** `si.crosstalk`: what the traces beside the clicked one couple into it, in % of their swing; the strongest first. */
export interface Crosstalk {
  rise_ps: number | null
  neighbours: {
    nets: string[]; layers: string[]; gap_mm: number; length_mm: number
    /** at the near end; without a rise time for any edge, reached by edges of `full_rise_ps` or faster */
    near_pct: number; far_pct: number | null; full_rise_ps: number
    at_mm: [number, number]; pieces: number[] // indices into TraceResult.drawing
  }[]
  /** trace without a plane, and with more neighbours than are calculated */
  left_out_mm: number; crowded_mm: number; rough: boolean
}
/** `si.emission`: the trace's own loop, and with the signal's values an estimate of its field. Never a pass. */
export interface Emission {
  exposed_mm: number; shielded_mm: number; loop_mm2: number
  breaks: { at_mm: [number, number]; loop_mm2: number | null; why: string }[]
  estimate: { status: 'over' | 'close' | 'below'; f_mhz: number; field_dbuv: number; limit_dbuv: number; distance_m: number; over_db: number; detour_share: number } | null
  why_not: 'cut' | 'no_plane' | 'shielded' | 'no_harmonic' | null
}
/** What the board does not hold, per clicked net: the neighbours' rise time, and the signal's own three values. */
export interface NoiseInputs { neighbour_rise_ps?: number; swing_v?: number; rise_ps?: number; freq_mhz?: number }
export interface SiProgress { job_id: string; step: 'copper' | 'cuts' | 'fields' | 'spread' | 'neighbours'; done: number; total: number }

// ---- the power tree (docs/rpc.md "Power tree") ----
export type ConverterKind = 'ldo' | 'buck' | 'boost' | 'buck-boost'
export type LinkKind = 'link' | 'diode'
export interface TreeSupply { ref: string; net: string; voltage?: number }
export interface TreeConverter {
  ref: string; kind: ConverterKind; in_net: string; out_net: string
  /** set output voltage; a value not given yet is absent */
  voltage?: number
  /** efficiency range, 0..1; not of an LDO */
  eff_min?: number; eff_max?: number
  /** its own operating current, A */
  iq_a?: number
  /** the parts at whose pads current enters, leaves and returns, when that is not the regulator itself */
  in_ref?: string; out_ref?: string; ground_ref?: string; reference_ref?: string; sense_ref?: string
  confirmed?: boolean
  /** of its parts on the board when it was confirmed (`TreeCheck.fingerprints`): a changed part asks again */
  fingerprint?: string
}
export interface TreeLink {
  ref: string; from_net: string; to_net: string; r_ohm?: number; kind?: LinkKind
  /** a diode's forward voltage at its highest current, V */
  vf_v?: number
  confirmed?: boolean
  fingerprint?: string
}
/** The project's `[tree]`: one supply, the converters and the series parts behind it. Loads are the rails' sinks. */
export interface PowerTree { supply: TreeSupply; ground: string; converters: TreeConverter[]; links: TreeLink[]; ignored: string[] }
export interface TreeProposal {
  /** `null`: no part looks like a supply */
  tree: PowerTree | null
  supplies: { ref: string; net: string; voltage: number | null; reaches: number }[]
  /** why a part is in the tree, by `ref|net it feeds` */
  reasons: Record<string, string>
  questions: string[]
  alternatives: string[]
}
export interface TreeCheck {
  error: string | null
  /** values still to be given, each named with its part */
  missing: string[]
  /** converters without a load behind them: not solved */
  idle: { ref: string; net: string }[]
  /** parts on the ground that are neither entered nor ignored; `label` is what `ignored` takes */
  open: { ref: string; net: string; label: string; reason: string }[]
  /** what the board says about each part of the tree now, by `ref|net it feeds` */
  fingerprints: Record<string, string>
  /** confirmed parts that have changed on the board since */
  changed: { ref: string; net: string }[]
}
export interface TreeLoad {
  ref: string
  /** loss at the load's worst load combination, V: copper + series parts + ground rise (a fall is not credited) + set-point offset */
  total_v: number
  copper_v: number; links_v: number; ground_v: number; offset_v: number
  /** how far it can sit above the nominal voltage, V */
  above_v: number
  /** the total with copper 10 % thinner; `null`: the supply collapses */
  thin_copper_v: number | null
  delta: number | null
  /** a converter: its current is calculated from its own loads */
  calculated: boolean
  /** the loads that are at their lowest current in this worst case */
  at_min: string[]
}
export interface TreeRail {
  feeder: string; set_v: number
  /** the part whose ground pads are the rail's 0 V */
  reference: string
  budget_v: number; passed: boolean; loads: TreeLoad[]; problems: string[]
  /** parts the user ignored: their current is not in the result */
  ignored: string[]
}
export interface TreeConverterPoint {
  ref: string; kind: ConverterKind; out_net: string; v_in: number; i_in: number; i_out: number
  /** current into the shared ground at its return pads, A (negative: out of it) */
  ground_a: number; loss_w: number; v_in_min: number; v_in_max: number
}
export interface TreeResult {
  tree: PowerTree; temp_c: number; supply_a: number
  /** the operating point with every load at its highest current */
  converters: TreeConverterPoint[]
  links: { ref: string; to_net: string; i: number; drop_v: number }[]
  rails: Record<string, TreeRail>
  warnings: Warning[]
  /** the current limits exceeded on the tree's nets that are no rail of the project; a rail's own and the ground's are in its result */
  findings?: Finding[]
  /** the highest share of a current limit on each layer, every net of the tree and the ground */
  layers?: LayerPeak[]
  /** a `dc.result` job for each rail solved */
  dc_job_ids: Record<string, string>
}
/** The highest share of a current limit on a layer, copper or via: 1 is the limit. */
export interface LayerPeak { layer: string; max_share: number }
/** `dc.layer_map`: `values` is base64 float32 (ny, nx), the share of the current limit or volts of ground rise, NaN without copper. */
export interface LayerMapWire extends GridInfo { kind: 'current' | 'rise'; layer: string; values: string; max: number }
export interface TreeProgress { job_id: string; step: number; steps: number; text: string }

/** One change `fix.result` suggests; `share_after` and `drop_after_v` are null when there is no room for it (`fits` false). */
export interface FixWire {
  id: string; kind: 'vias' | 'copper'; text: string; net: string; layers: string[]; at_mm: [number, number]
  fits: boolean; partial: boolean; share_before: number; share_after: number | null
  load: string; drop_before_v: number; drop_after_v: number | null; takes_from: string[]
  vias: { at_mm: [number, number]; diameter_mm: number; drill_mm: number }[]
  copper: { layer: string; ring_mm: [number, number][] }[]; items: string[]
}
export interface FixResult {
  fixes: FixWire[]; left_out: number
  together: { over_before: number; over_after: number; loads: { net: string; ref: string; before_v: number; after_v: number; budget_v: number | null }[] } | null
}

/** One capacitor's loop to the load at 1 MHz (`cap.result`): its mounting (pads to planes) and the planes. `loop_h` null: no copper joins it to the load. */
export interface CapLoop {
  ref: string; dist_mm: number; loop_h: number | null; mount_h: number | null; planes_h: number | null
  dominant: 'escape length' | 'via count' | 'depth' | null; error: string | null
  /** why nothing is suggested for it; null: something is */
  why_not: 'stays' | 'no room' | 'no gain' | 'not solved' | null
}
/** A capacitor moved closer or given more vias, with the highest impedance at the load up to the top frequency, solved. */
export interface CapFix {
  id: string; kind: 'mount' | 'move'; ref: string; text: string; layers: string[]; at_mm: [number, number]
  dist_mm: [number, number]; mount_h: [number | null, number]; before_ohm: number; after_ohm: number
  others: { ref: string; before_ohm: number; after_ohm: number }[]
  vias: { net: string; at_mm: [number, number]; diameter_mm: number; drill_mm: number }[]
  copper: { layer: string; ring_mm: [number, number][] }[]
}
export interface CapResult {
  load: string; worst_ohm: number; target_ohm: number; caps: CapLoop[]; fixes: CapFix[]
  together: { before_ohm: number; after_ohm: number } | null
}

/** `dc.gnd_combined`: the GND returns of several DC jobs added together, for information only. */
export interface GndCombinedWire {
  included: string[]
  skipped: { rail: string; reason: string }[]
  load_rise_v: Record<string, number>
  grid: (GridInfo & { layers: string[] }) | null
  /** base64 float32 (ny, nx) per layer, A/mm */
  j_a_per_mm: string[]
  /** base64 float32 (ny, nx) per layer, mV above `ref_part`'s source pads */
  rise_mv: string[]
  ref_part: string | null
  /** the via segment currents of the included returns added together (A, physical return direction), per segment found
   * in every included return; absent from an older engine (the app then shows this rail's own via currents, and says so) */
  vias?: { name: string; from_layer: string; to_layer: string; current_a: number; connected: boolean }[]
  findings: Finding[]
}

/** Polyline points in mm, z = depth below the top surface of F.Cu (positive down). */
export type PointZ = [number, number, number]
/** The computed mounting inductance of one decap (H), `pdn.run.mounts` and `view3d.scene` decaps. */
export interface MountRecord {
  ref: string
  group: string
  mount_h: number | null
  surface_h: number | null
  via_h: number | null
  dominant: 'escape length' | 'via count' | 'depth' | null
  formula: string | null
  /** pad centre -> via -> plane polyline of each pad; `null` when no geometry was found */
  path_mm: { rail: PointZ[]; ret: PointZ[] } | null
  /** `no plane pair for this rail`, `not locally connected: ...`, ...: the part uses the flat 0.3 nH default */
  error: string | null
  used_in_pdn: boolean
  mean_of_group?: boolean
}

export interface DecapGroup {
  name: string
  n: number
  c: number
  esr: number
  esl: number
  derate: number
  source: string
  confirmed: boolean
  unconfirmed_fields: string[]
  refs: string[]
  /** body ESL of one part (H) with `computed_mount_l` on, else `null` */
  esl_body: number | null
  /** mounting inductance of each part in `refs` order (H); `[]` with the switch off */
  mounts: number[]
}

export interface PdnResult {
  f: number[]
  z: number[]
  z_lo: number[]
  z_hi: number[]
  z_target: number
  f_max: number
  markers: { M1: [number, number] | null; M2: [number, number]; M3: [number, number] | null }
  /** Names of the unconfirmed models: decap group names and `VRM model`. Empty when nothing is pending (an empty list is truthy: test `.length`). */
  unconfirmed: string[]
  warnings: Warning[]
  decaps: DecapGroup[]
  share: Record<string, number[]>
  z_elem: Record<string, number[]>
  findings: Finding[]
  /** every detected part's mount record; `[]` with `computed_mount_l` off */
  mounts: MountRecord[]
  /** the mounting-L self-check: [ok, reason] */
  mount_validated: [boolean, string]
  /**
   * The model of the result. Absent (an older engine, a stored result) means the legacy `"cavity"` model: read it with
   * `pdnModel`. The fields below are filled for `"2d"` only (`[]` / `{}` / `null` on `"cavity"`).
   */
  model?: PlaneModel
  /** the port matrix's ports in its order (the order `pdn.touchstone` writes) */
  ports?: PdnPort[]
  /** one row per decap port, against the sign-off port */
  effectiveness?: EffectivenessRow[]
  quality?: PdnQuality | null
  /** |Z| of the legacy model on the same `f` */
  legacy_z?: number[] | null
  /** |Z| on `f` at each other load port of the rail, by ref */
  other_loads?: Record<string, number[]>
  /** `[ok, reason]` from the plane model's validation cases */
  plane_validated?: [boolean, string] | null
  /**
   * `null`, except in a result with a full-wave check applied (`pdn.result` with `fw_job_id`): the check as it applies to
   * this PDN job, whose curve, markers and findings are then those of the sign-off curve (store/fullwave.ts `signoffPdn`)
   */
  fullwave?: FullwaveApplied | null
  /**
   * The engine's reasons that hold this PDN result from a sign-off, in the report's words (a live board, a port in the
   * relief form, unconfirmed models, a result that is not validated); `[]` when none. The rail net's class is not among
   * them (the app holds on it itself). Absent from an older engine or a stored result. `railStatus` holds on any.
   */
  hold?: string[]
}

/** The model of a PDN result: a result without `model` is the legacy cavity model (docs/rpc.md). */
export function pdnModel(r: Pick<PdnResult, 'model'> | undefined): PlaneModel {
  return r?.model ?? 'cavity'
}

export interface PdnPort {
  name: string; kind: 'decap' | 'load' | 'vrm'; ref: string; at_mm: [number, number]; layer: string; n_vias: number
  /** how it reaches the planes: its own vias, its pad lying on a plate, or a copper path outside the plates */
  connection: 'vias' | 'on_plate' | 'path'
  /** a `"path"` port only, down to `shared_with`: the path's length (mm), DC resistance and inductance */
  path_mm?: number
  path_r_ohm?: number
  path_l_h?: number
  /** keys of the via columns or plate-edge strips where the path meets the plates */
  entries?: string[]
  /** refs of the other ports on the same copper */
  shared_with?: string[]
  /**
   * the numbers of its pads that reach their plate only through a thermal relief (the relief form, which the 2D model
   * reads low: the rail is not signed off on it); `[]` when none. Absent from an older engine or a stored result.
   */
  relief?: string[]
  /**
   * only on a port in the plate-pad form: the numbers of its pads of the rail or its reference that lie on their plate
   * on its mounting layer, whatever their vias or plated hole, a pad in `relief` aside, on a part with no body strip
   * (more than two pads). The 2D model reads that form low: the rail is not signed off on it.
   */
  plate_pads?: string[]
  /**
   * only on a port of the local correction set (a pad of the rail or its reference lying on its plate on its mounting
   * layer, or the relief form): the series correction ΔL (H) of a local field solve on its tie, `0` unless corrected
   */
  local_h?: number
  /** with `local_h`: `"corrected"` or `"not corrected: <reason>"` (docs/rpc.md) */
  local?: string
}
/** `l_eff_h` null: the part has no conductive path to the load in the plane model (it couples only capacitively). */
export interface EffectivenessRow { ref: string; dist_mm: number; l_eff_h: number | null; share: number; dz_removed_ohm: number | null }
export interface PdnQuality {
  h_mm: number; h2_mm: number | null; delta: number | null; peak_shift: number | null; converged: boolean
  modes: number; guard_err: number; solve_s: number; unknowns: number
}
/** `pdn.progress` notification: each `phase` (`mesh`, `modes`, `sweep`, `converge`) counts its own `step` of `steps`. */
export interface PdnProgress { job_id: string; phase: 'mesh' | 'modes' | 'sweep' | 'converge' | string; step: number; steps: number }

export interface PlaneMapWire extends GridInfo {
  f_hz: number
  /** base64 float32 (ny, nx), ohm */
  z_ohm: string
  port_mm: [number, number]
  z_port_ohm: number
  /** one map per cavity (the legacy model: one, `cavity` `""`); the fields above are those of `maps[0]` */
  maps?: PlaneMapCavityWire[]
}
export interface PlaneMapCavityWire extends GridInfo {
  cavity: string
  z_ohm: string
  port_mm: [number, number]
  z_port_ohm: number
  ports_mm: { name: string; at_mm: [number, number] }[]
}

/** The project's `[view3d]` table as on the wire; keys the engine does not know are kept as they are. */
export interface View3dWire {
  rail?: string
  region_mm?: [number, number, number, number]
  z_scale?: number
  show?: { current?: boolean; return?: boolean; loops?: boolean }
  return_mode?: 'rail' | 'all'
  peeled?: string[]
  [key: string]: unknown
}

/** `view3d.scene` (docs/rpc.md "Focused 3D scene"). z values are depths below the top of F.Cu, positive down. */
export interface SceneStackup {
  copper: { name: string; z_top_mm: number; thickness_mm: number }[]
  /** `dielectrics[i]` lies between `copper[i]` and `copper[i + 1]` */
  dielectrics: { thickness_mm: number; material: string | null; eps_r: number }[]
}
export interface SceneGrid { x0_mm: number; y0_mm: number; h_mm: number; nx: number; ny: number }
export interface SceneNetWire {
  rings: Ring[]
  /** |J| of the net's solve cropped to the region, base64 float32 (ny, nx) A/mm; `null` without a solve */
  j: { grid: SceneGrid; a_per_mm: string } | null
}
export interface SceneViaSegment {
  from: string
  to: string
  z0_mm: number
  z1_mm: number
  /** A, positive from `from` to `to`; `null` without a solve of the via's net */
  current_a: number | null
  connected: boolean | null
  limit_a: number | null
}
export interface SceneVia { name: string; net: string; at_mm: [number, number]; drill_mm: number; segments: SceneViaSegment[] }
/** A scene decap's mount record: the `pdn.run` record plus its group's best part over the whole rail. */
export interface SceneMount extends MountRecord {
  /** the lowest `mount_h` of the group's parts with no `error`, over the whole rail (not only the region); `null` for
   * none. Absent from an older engine: the app then grades against the group's best in the region. */
  group_best_h?: number | null
}
export interface SceneDecap {
  ref: string
  pads: { number: string; net: string; layers: string[]; rings: [number, number][][] }[]
  mount: SceneMount
}
export interface DcStatus {
  converged: boolean
  warnings: Warning[]
  return: { converged: boolean; warnings: Warning[] } | null
  return_error: string | null
  budget_mode: BudgetMode
}
export interface SceneWire {
  stackup: SceneStackup
  region_mm: [number, number, number, number]
  /** rail first, then its reference net, per layer that has either in the region, stackup order */
  layers: { name: string; nets: Record<string, SceneNetWire> }[]
  vias: SceneVia[]
  decaps: SceneDecap[]
  findings: Finding[]
  /** a region with no rail copper: why the scene is empty */
  empty_reason: string | null
  /** the DC job's run status; `null` without `dc_job_id` */
  dc_status: DcStatus | null
  stale_keys: { dc_job_id: string | null }
  bytes: number
}

// ---- full-wave check (`pdn.fullwave.*`, docs/rpc.md "Full-wave check") -----------------------------------------------
export type FullwaveMode = 'quick' | 'full'
/** The mesh presets, coarse to fine (spec §6.7). */
export type FullwavePreset = 'fast' | 'standard' | 'fine'
/**
 * The engine's default time limit of a check (s, 45 min): docs/rpc.md, `pdn.fullwave.estimate` `time_limit_s` "default
 * 2700". The app's one copy of it: every estimate says the limit the engine used (`time_limit_s`), and the panel's limit
 * field shows that; this value is shown only before the first estimate (and used by the fake engine).
 */
export const FULLWAVE_DEFAULT_LIMIT_S = 2700
export interface FullwaveLocate {
  found: boolean; path: string | null; version: string | null
  /** the one found is the openEMS installed with CopperEM; `builtin_available`: there is such a one */
  builtin?: boolean; builtin_available?: boolean
}
/** One preset's row of `pdn.fullwave.estimate`. */
export interface FullwaveEstimateRow {
  preset: FullwavePreset
  /** `fullwave_validated(preset)`: a preset not validated is labelled UNVALIDATED wherever it is used */
  validated: [boolean, string]
  cells: number
  /** per run (the longest) */
  steps: number
  runs: number
  cached_runs: number
  /** wall time of the runs not cached (s; their openEMS set-ups included, no margin) */
  seconds: number
  /** every run, 1.25 x its estimate, fits its share of the time limit */
  fits: boolean
  capped: boolean
  /** the lowest frequency the check is trusted at within the limit; `null` when none is reachable */
  f_lo_hz: number | null
  /** the time limit (s, whole minutes) within which the check runs to its end */
  limit_s: number
  /** why the row stands on each run's bound instead of a predicted ring-down; `null` otherwise */
  note: string | null
}
/** A preset whose model or mesh the engine refused (e.g. a short its coarser mesh would make). */
export interface FullwaveRefusedRow { preset: FullwavePreset; refused: string }
export type FullwavePresetRow = FullwaveEstimateRow | FullwaveRefusedRow
export const isRefused = (r: FullwavePresetRow): r is FullwaveRefusedRow => 'refused' in r
/** `pdn.fullwave.estimate`: a row per preset; the top-level numbers are the default's row's, `null` when `default` is. */
export interface FullwaveEstimate {
  job_id: string
  mode: FullwaveMode
  time_limit_s: number
  /** the top of the band compared: a check valid only from there up (or nowhere) has nothing to compare */
  f_top_hz: number
  /** the preset preselected: the finest validated one that fits; `null` when none fits (nothing preselected) */
  default: FullwavePreset | null
  /** names the default, or says why there is none */
  why: string
  presets: FullwavePresetRow[]
  cells: number | null
  steps: number | null
  runs: number | null
  seconds: number | null
  f_lo_hz: number | null
  cached_runs: number | null
}
export type FullwavePhase = 'estimate' | 'setup' | 'run' | 'compare'
/** `pdn.fullwave.progress` notification: every key present, `null` where it does not apply. */
export interface FullwaveProgress {
  fw_job_id: string
  preset: FullwavePreset
  phase: FullwavePhase
  run: number | null
  runs: number | null
  /** the port excited (by name) */
  excite: string | null
  step: number | null
  steps: number | null
  /** s to the end of the runs; `null` while a run is past the estimate's steps (and where it does not apply) */
  eta_s: number | null
  /** a run the cache served */
  cached: boolean
}
/** §6.6 comparison: `peaks` are `[f_2d, f_fw, rel]`, `null` where a peak has no partner. */
export interface FullwaveComparison {
  peaks: [number | null, number | null, number | null][]
  max_db: number
  at_hz: number
  passed: boolean
  /** likely causes, most likely first, when it failed */
  causes: string[]
  band: [number, number]
  judged: [number, number]
  /** which response the worst |Z| difference is in (`Z_in at U1`) */
  worst: string
  peak_tol: number
  db_tol: number
  compared: boolean
  reason: string
}
/**
 * A PDN result's `fullwave` with a check applied (`pdn.result` / `report.export` with `fw_job_id`, docs/rpc.md, spec §7.3).
 * Its result's `f`, `z`, `z_lo`, `z_hi`, markers and findings are those of the sign-off curve: with a current full check
 * the worse of the 2D and full-wave |Z_in| from `f_lo` up (`used`), else the 2D curve (a quick check's disagreement is a
 * warning finding).
 */
export interface FullwaveApplied {
  fw_job_id: string
  key: string
  mode: FullwaveMode
  preset: FullwavePreset
  /** the check is not current for this PDN job (its model differs now): not used, shown as stale */
  stale: boolean
  /** the full-wave signs off: a current, compared full check */
  used: boolean
  capped: boolean
  f_lo: number
  f_top: number
  r_t: number
  ports: string[]
  runs: number
  cells: number
  rung_down: boolean
  validated: [boolean, string]
  comparison: FullwaveComparison | null
  /** per `f`, the engine that sets the sign-off curve there; `null` when not used */
  source: ('2d' | 'fullwave')[] | null
  /** the full-wave curve on the result's frequencies in [f_lo, top]; `null` when not compared */
  f_fw: number[] | null
  z_fw: number[] | null
  notes: string[]
}
/** `pdn.fullwave.result`. */
export interface FullwaveResultWire {
  fw_job_id: string
  job_id: string
  mode: FullwaveMode
  preset: FullwavePreset
  time_limit_s: number
  /** a run was stopped by the time limit: trusted only above `f_lo_hz` */
  capped: boolean
  /** every run's record ends 10 dB or more below its peak */
  rung_down: boolean
  /** reached: the full-wave is trusted from there up (§6.5) */
  f_lo_hz: number
  f_top_hz: number
  ports: string[]
  runs: number
  cells: number
  r_t: number
  /** the full-wave curve from `f_lo_hz` up (`[]` when not compared, or a full check not used) */
  f: number[]
  z_fw: number[]
  /** `null` when it could not be compared (the notes say why) */
  comparison: FullwaveComparison | null
  signoff: { f: number[]; z: number[]; z_lo: number[]; z_hi: number[]; source: ('2d' | 'fullwave')[] }
  validated: [boolean, string]
  /** the full-wave signs off (a current, compared full check) */
  used: boolean
  notes: string[]
  /** the check's wall time from the run call (s) */
  seconds: number
}

export interface ProjectInfo {
  path: string
  /** absolute board path; the value project.save takes as `board` */
  board_path: string
  board: BoardInfo
  rails: Rail[]
  overrides: Record<string, NetClass>
  /** the project's `[view3d]` table, `null` without one */
  view3d?: View3dWire | null
  /** the rails (by net) whose file had no `plane_model`: they now run on the plane model (one-time note) */
  plane_model_defaulted?: string[]
  /** the project's `[tree]`, absent without one */
  tree?: PowerTree
  /** the project's `[si]`, absent without one */
  si?: SiSpec
  /** the project's `[jumpers]`, absent without one */
  jumpers?: Record<string, JumperState>
}

export type Verdict = 'PASS' | 'FAIL' | 'NOT SIGNED OFF'

export interface Methods {
  'engine.version': { params: Record<string, never>; result: { version: string } }
  'board.open': { params: { path: string; live?: boolean }; result: BoardInfo }
  'board.close': { params: { board_id: string }; result: { closed: boolean } }
  'project.open': { params: { path: string }; result: ProjectInfo }
  'project.save': {
    params: { path: string; board: string; rails: Rail[]; overrides: Record<string, NetClass>; view3d?: View3dWire | null; tree?: PowerTree; si?: SiSpec; jumpers?: Record<string, JumperState>; /** fail when the file exists */ create?: boolean }
    result: { path: string; sha256: string }
  }
  'board.geometry': { params: { board_id: string; layer: string }; result: LayerGeometry }
  'nets.classify': {
    params: { board_id: string; overrides?: Record<string, NetClass>; /** KiCad net class name by net (`link.netclasses`) */ netclasses?: Record<string, string> }
    result: ClassifiedNet[]
  }
  'rails.suggest': {
    params: { board_id: string; overrides?: Record<string, NetClass>; netclasses?: Record<string, string>; jumpers?: Record<string, JumperState> }
    result: RailSuggestions
  }
  'tree.detect': {
    params: { board_id: string; overrides?: Record<string, NetClass>; netclasses?: Record<string, string>; jumpers?: Record<string, JumperState>; supply_ref?: string }
    result: TreeProposal
  }
  'tree.check': {
    params: { board_id: string; tree: PowerTree; rails: Rail[]; overrides?: Record<string, NetClass>; netclasses?: Record<string, string>; jumpers?: Record<string, JumperState> }
    result: TreeCheck
  }
  'tree.run': {
    params: { board_id: string; tree: PowerTree; rails: Rail[]; overrides?: Record<string, NetClass>; netclasses?: Record<string, string>; jumpers?: Record<string, JumperState> }
    result: { job_id: string }
  }
  'tree.result': { params: { job_id: string }; result: TreeResult }
  'si.suggest': {
    params: { board_id: string; overrides?: Record<string, NetClass>; netclasses?: Record<string, string> }
    result: SiSuggestion
  }
  'si.run': {
    params: { board_id: string; si: SiSpec; overrides?: Record<string, NetClass>; netclasses?: Record<string, string> }
    result: { job_id: string }
  }
  'si.cancel': { params: { job_id: string }; result: { cancelled: boolean } }
  'si.result': { params: { job_id: string }; result: SiResult }
  'si.trace': {
    params: { board_id: string; net: string; item?: string; si?: SiSpec; overrides?: Record<string, NetClass>; netclasses?: Record<string, string> }
    result: { job_id: string }
  }
  'si.trace_result': { params: { job_id: string }; result: TraceResult }
  'si.crosstalk': { params: { job_id: string; rise_ps?: number }; result: Crosstalk }
  'si.emission': { params: { job_id: string; swing_v?: number; rise_ps?: number; freq_mhz?: number }; result: Emission }
  'si.report': { params: { job_id: string; path: string; project_name?: string; data?: boolean }; result: { path: string; verdict: Verdict; data: string | null } }
  'board.compare_stackup': { params: { board_id: string; stackup: LinkStackupLayer[] }; result: StackupCompare }
  /** `transient`: the result is for one `dc.result` only and is kept nowhere (docs/rpc.md) */
  'dc.run': { params: { board_id: string; rail: Rail; transient?: boolean }; result: { job_id: string } }
  'dc.result': { params: { job_id: string }; result: DcResultWire }
  /** one layer of a DC job, or of a tree run (every net and the ground), as one map */
  'fix.start': { params: { job_id: string }; result: { job_id: string } }
  'fix.result': { params: { job_id: string }; result: FixResult }
  'cap.start': { params: { job_id: string }; result: { job_id: string } }
  'cap.result': { params: { job_id: string }; result: CapResult }
  'dc.layer_map': { params: { job_id: string; layer: string; kind?: 'current' | 'rise'; of?: 'rail' | 'return' }; result: LayerMapWire }
  'dc.gnd_combined': { params: { board_id: string; job_ids: string[] }; result: GndCombinedWire }
  'view3d.scene': {
    params: { board_id: string; rail: Rail; region_mm?: [number, number, number, number]; dc_job_id?: string }
    result: SceneWire
  }
  'pdn.run': { params: { board_id: string; rail: Rail }; result: PdnResult }
  /** a kept background job; `pdn.progress` notifications follow, `pdn.result` waits and returns the `pdn.run` result */
  'pdn.start': { params: { board_id: string; rail: Rail }; result: { job_id: string } }
  /** with `fw_job_id`: the result with that full-wave check applied (spec §7.3; its `fullwave` says how) */
  'pdn.result': { params: { job_id: string; fw_job_id?: string }; result: PdnResult }
  'pdn.effectiveness': {
    params: { job_id: string; f_hz: number }
    result: { f_hz: number; effectiveness: EffectivenessRow[]; note: string | null }
  }
  'pdn.touchstone': { params: { job_id: string; path: string }; result: { path: string; ports: PdnPort[] } }
  'pdn.fullwave.locate': { params: { path?: string; remember?: boolean; reset?: boolean }; result: FullwaveLocate }
  'pdn.fullwave.estimate': {
    params: { job_id: string; mode: FullwaveMode; time_limit_s?: number; region_mm?: [number, number, number, number] }; result: FullwaveEstimate
  }
  'pdn.fullwave.run': {
    params: { job_id: string; mode: FullwaveMode; preset?: FullwavePreset; time_limit_s?: number; region_mm?: [number, number, number, number] }
    result: { fw_job_id: string }
  }
  'pdn.fullwave.cancel': { params: { fw_job_id: string }; result: { cancelled: boolean } }
  'pdn.fullwave.result': { params: { fw_job_id: string }; result: FullwaveResultWire }
  'pdn.planemap': {
    params: { board_id: string; rail: Rail; f_hz: number; n?: number }
    result: PlaneMapWire
  }
  'report.export': {
    params: {
      board_id: string; rail: Rail; dc_job_id: string; pdn_job_id?: string; fw_job_id?: string; path: string; project_name?: string
      overrides?: Record<string, NetClass>
    }
    result: { path: string; verdict: Verdict; warn_findings?: number }
  }
}
