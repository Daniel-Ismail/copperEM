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
  sinks: { ref: string; current_a: number }[]
  port?: { ref: string }
  vrm?: { r_ohm: number; l_h: number; source?: string }
  decap?: Record<string, unknown>[]
}

export interface GridInfo { x0_mm: number; y0_mm: number; h_mm: number; nx: number; ny: number }
/** `h` is the cell size of the solve about to start, in metres (the engine's own unit; every `_mm` field is millimetres). */
export interface DcProgress { job_id: string; step: number; steps: number; h: number }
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

export interface DcResultWire {
  converged: boolean
  delta: number | null
  h_mm: number
  max_drop_v: number
  /** max drop at copper thickness +10 % and -10 % (V): [low, high] */
  band_v: [number, number]
  budget_v: number
  passed: boolean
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
}

export interface PlaneMapWire extends GridInfo {
  f_hz: number
  /** base64 float32 (ny, nx), ohm */
  z_ohm: string
  port_mm: [number, number]
  z_port_ohm: number
}

export interface ProjectInfo {
  path: string
  /** absolute board path; the value project.save takes as `board` */
  board_path: string
  board: BoardInfo
  rails: Rail[]
  overrides: Record<string, NetClass>
}

export type Verdict = 'PASS' | 'FAIL' | 'NOT SIGNED OFF'

export interface Methods {
  'engine.version': { params: Record<string, never>; result: { version: string } }
  'board.open': { params: { path: string; live?: boolean }; result: BoardInfo }
  'board.close': { params: { board_id: string }; result: { closed: boolean } }
  'project.open': { params: { path: string }; result: ProjectInfo }
  'project.save': {
    params: { path: string; board: string; rails: Rail[]; overrides: Record<string, NetClass> }
    result: { path: string; sha256: string }
  }
  'board.geometry': { params: { board_id: string; layer: string }; result: LayerGeometry }
  'nets.classify': {
    params: { board_id: string; overrides?: Record<string, NetClass>; /** KiCad net class name by net (`link.netclasses`) */ netclasses?: Record<string, string> }
    result: ClassifiedNet[]
  }
  'board.compare_stackup': { params: { board_id: string; stackup: LinkStackupLayer[] }; result: StackupCompare }
  'dc.run': { params: { board_id: string; rail: Rail }; result: { job_id: string } }
  'dc.result': { params: { job_id: string }; result: DcResultWire }
  'pdn.run': { params: { board_id: string; rail: Rail }; result: PdnResult }
  'pdn.planemap': {
    params: { board_id: string; rail: Rail; f_hz: number; n?: number }
    result: PlaneMapWire
  }
  'report.export': {
    params: { board_id: string; rail: Rail; dc_job_id: string; path: string; project_name?: string; overrides?: Record<string, NetClass> }
    result: { path: string; verdict: Verdict; warn_findings?: number }
  }
}
