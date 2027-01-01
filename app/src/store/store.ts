import { createStore, type StoreApi } from 'zustand/vanilla'
import { EngineError, type EngineClient } from '../engine/rpc'
import { decodeDcResult, decodeF32, type DcResult, type GndCombined, type Scene3D } from '../engine/decode'
import type {
  CapResult, Finding, FixResult,
  BoardInfo, ClassifiedNet, DcProgress, EffectivenessRow, JumperState, LayerGeometry, LiveProvenance, LogLine, NetClass,
  PdnProgress, PdnResult, PdnPort, PlaneMapWire, PowerTree, Rail, RailSuggestions, SiSpec, SiSuggestion, TreeCheck, TreeProgress, TreeProposal, TreeResult, View3dWire, Warning, SiProgress, TraceResult, Crosstalk, Emission, NoiseInputs,
} from '../engine/types'
import { pdnModel } from '../engine/types'
import { eng } from '../format'
import {
  appliedCheck, createFullwaveActions, freshFullwave, FULLWAVE_INITIAL, signoffPdn, staleFullwave, type FullwaveActions, type FullwaveState,
} from './fullwave'
import type { Platform } from '../platform/platform'
import { loadedRails, onTree, touchesDc } from './tree'
import { ALL, keep, record, settingsOf, type RunHistory } from './compare'
import { EMPTY_SI, pickPiece, progressText, targetsByNet, type SiColour, type SiPick, type SiRunState } from './si'
import type { Box, Camera } from '../board/camera'
import { groupBuses, type Bus } from '../nets/buses'
import { mark3d } from '../view3d/perf'
import { LinkClient, LinkError, REFILL_TIMEOUT_MS, SNAPSHOT_TIMEOUT_MS } from '../link/client'
import { samePath } from '../link/paths'
import type { LinkSlice, LinkSelectionNote } from '../link/types'
import { closeUp, currentFindings, fixOutlines, isShare, kicadLayerMapOf, kicadMapOf, kicadPlaneMapOf, kicadTraceMapOf, mapId, mapLayers, mapOf, markersOf, ofTree, topVias } from '../link/kicadItems'
import { emptyRequest, emptySelection, fromKicad, indexFor, sameSelection, toKicad } from '../link/crossprobe'

export type { DcResult, Scene3D }
export type Tab = 'classification' | 'board' | 'pdn' | 'si' | 'view3d'
export type Tool = 'select' | 'probe' | 'measure' | 'region'
export interface Layout { leftOpen: boolean; rightOpen: boolean; dockOpen: boolean; dockPx: number }
export interface ViewState {
  activeLayer: string
  visible: Record<string, boolean>
  overlay: 'none' | 'drop' | 'j'
  colormap: 'turbo' | 'jet' | 'viridis' | 'cividis'
  scale: 'percentile' | 'log' | 'linear'
  dimUnselected: boolean
  traceColour: 'layer' | 'class'
  silk: boolean
  /** With a heatmap shown, the other layers' copper (not their pours) is drawn above it, so routing reads through. */
  tracesOverHeat: boolean
  /** With the Voltage drop map shown, a thin contour where the drop crosses the rail's DC budget. */
  contour: boolean
}
export interface ProjectState {
  path?: string
  boardPath: string
  board: BoardInfo
  rails: Rail[]
  overrides: Record<string, NetClass>
  dirty: boolean
  /** A live board (`board_id` starts with `live-`): the path of the KiCad board it was read from (set by Solve live board). */
  liveSourcePath?: string
  /** The power tree (`[tree]`): with one, the DC result of every rail on it comes from one solve with a shared ground. */
  tree?: PowerTree
  /** The signal integrity settings (`[si]`). */
  si?: SiSpec
  /** Jumpers as they are on the real board, where the user said so. */
  jumpers?: Record<string, JumperState>
}
/** The latest run of the power tree; each of its rails has its own DC result beside it. */
export interface AdviceState<R> { forJob?: string; jobId?: string; busy: boolean; progress?: TreeProgress; result?: R; error?: string }
export type FixRunState = AdviceState<FixResult>
export type CapRunState = AdviceState<CapResult>
export interface TreeRunState { jobId?: string; progress?: TreeProgress; result?: TreeResult; error?: string; stale: boolean; durationMs?: number }
/** What the guided rail setup fills in; everything else keeps its default (or, for a rail of the project, its value). */
export type RailSetup = Required<Pick<Rail, 'net' | 'ref_net' | 'voltage' | 'source' | 'sinks' | 'port'>> & Pick<Rail, 'return_source'>
export type PlaneMap = Omit<PlaneMapWire, 'z_ohm'> & { z: Float32Array }
export interface Probe { id: number; layer: string; x: number; y: number }
/** `vias` holds board-geometry via indices as strings (R29): the position in `LayerGeometry.vias` of the first layer that lists them. */
export interface Selection {
  nets: string[]; parts: string[]; zones: string[]; vias: string[]; isolate: boolean
  /** what was double-clicked in the 3D view (`select3d`): the right panel shows its 3D details; any other selection drops it */
  pick3d?: Pick3d | null
  /** the finding shown on the board: its point, ringed and labelled with its id; any other selection drops it */
  mark?: { x: number; y: number; label: string } | null
}
/** A 3D view selection: a via (scene name, net, board position), a decap (ref) or a copper sheet (layer, net). */
export type Pick3d =
  | { kind: 'via'; name: string; net: string; at: [number, number] }
  | { kind: 'decap'; ref: string }
  | { kind: 'sheet'; layer: string; net: string }
/** R29: a via of the engine (DC result, 3D scene) is a board via when the positions agree within 1 µm. */
export const VIA_MATCH_MM = 1e-3

/** The board via index (R29: position in the first layer that lists vias) of the via at `at` (and on `net`, when given), or -1. */
export function boardViaIndex(geometry: Record<string, LayerGeometry>, layers: string[], at: [number, number], net?: string): number {
  for (const l of layers) {
    const v = geometry[l]?.vias
    if (v?.length) return v.findIndex(b => Math.abs(b.at[0] - at[0]) < VIA_MATCH_MM && Math.abs(b.at[1] - at[1]) < VIA_MATCH_MM && (net === undefined || b.net === net))
  }
  return -1
}
/** `center`: the world point (x, y) mm in the middle of the view area, which is `widthMm` wide (finding focus). */
export type ZoomTarget =
  | { kind: 'box'; box: Box } | { kind: 'center'; x: number; y: number; widthMm: number }
  | { kind: 'fit' } | { kind: 'in' } | { kind: 'out' } | { kind: 'selection' }
export interface DcState {
  /** `progress`: the rail solve's latest step; `returnProgress`: the GND return solve's (the two interleave, R3c). */
  jobId?: string; progress?: DcProgress; returnProgress?: DcProgress; result?: DcResult; error?: string; stale: boolean
  /** Wall time of the run that produced `result`, from dc.run to the decoded result (ms). */
  durationMs?: number
  /** The `geometry` object the result was solved on; the board view never draws a result on other geometry. */
  forGeometry?: Record<string, LayerGeometry>
  /** The rail settings the result was solved with (provenance: derived numbers use these, not later edits). */
  forRail?: Rail
  /** Set when the result was solved on a live board (KiCad's open board, via a snapshot). */
  live?: LiveProvenance
}
export interface PdnState {
  result?: PdnResult; error?: string; stale: boolean; /** wall time of the pdn.start + pdn.result calls (ms) */ durationMs?: number
  /** the engine's kept job of `result` (`pdn.start`): effectiveness, Touchstone and the report name it */
  jobId?: string
  /** the latest `pdn.progress` of the run in flight (each phase counts its own step of steps) */
  progress?: PdnProgress
  /** The rail settings the result was solved with. */
  forRail?: Rail
  /** The `geometry` object the result was solved on: its findings' positions belong to that board. */
  forGeometry?: Record<string, LayerGeometry>
  live?: LiveProvenance
}
export interface View3dShow { current: boolean; return: boolean; loops: boolean }
/** The 3D view's settings: saved with the project in its `[view3d]` table. */
export interface View3dSettings {
  /** the rail net shown; `null`: the active rail */
  rail: string | null
  /** board mm; `null`: the whole rail */
  region: Box | null
  /** the vertical exaggeration; `null`: automatic (the tab draws with `defaultZScale(scene)`, and nothing is saved) */
  zScale: number | null
  show: View3dShow
  /** the return drawn: this rail's own, or every rail's combined (`dc.gnd_combined`) */
  returnMode: 'rail' | 'all'
  /** layers hidden by the peel */
  peeled: string[]
  /** the rest of the project's `[view3d]` table as loaded (keys the app does not model, e.g. `notes_dismissed`): saved back unchanged */
  extra: Record<string, unknown>
}
/** The 3D view: its settings and the scene last loaded (`scene`, `status` and the error are never saved). */
export interface View3dState extends View3dSettings {
  scene: Scene3D | null
  status: 'idle' | 'loading' | 'ready' | 'error'
  /**
   * the engine's message when the last load failed; with `errorCode` 1004 the scene still loaded (geometry only, the
   * DC job colouring it was evicted) and this asks to run DC again
   */
  error?: string
  /** the engine's error code with `error` (1004: the DC job was evicted; 1006: the scene is over 25 MB) */
  errorCode?: number
  /**
   * the scene's currents (or its copper) are not current: they come from a DC result that is stale (a board or rail edit
   * since it was solved), or the board changed after the scene loaded. The tab greys the colouring; geometry still shows.
   */
  stale: boolean
  /** the DC job whose currents colour `scene` (absent: geometry only) */
  forJob?: string
  /** the rail settings `scene` was loaded for */
  forRail?: Rail
  /** every rail's GND return added together (`dc.gnd_combined`), for the Return "all rails" view; `null`: not loaded */
  combined: GndCombined | null
  /** the DC jobs `combined` adds, comma-joined */
  combinedJobs?: string
  /** why `combined` could not be loaded */
  combinedError?: string
  /** rails whose DC result on this copper is stale: left out of `combined` (spec §6.2: current, not stale, results only) */
  combinedStale?: string[]
}

/**
 * What the two rail switches change for one rail (the one-time note of a project saved before them), each pair from
 * engine results only: `dc` from one transient DC job (kept nowhere in the engine) with `gnd_in_budget` on (the worst load's rail drop alone and the worst
 * `load_total_v`), `pdn` from |Z| peaks up to f_max with the flat default mount and with `computed_mount_l` on. A pair
 * that could not be computed carries why. Only the pairs of the switches that are off are computed.
 */
export interface SwitchCompare {
  /** each value with the load it is at: the worst rail drop and the worst total may be different loads */
  dc?: { railOnlyV: number; railOnlyLoad: string; withReturnV: number; withReturnLoad: string } | { error: string }
  pdn?: { flatOhm: number; computedOhm: number } | { error: string }
}

/** One rail's results while another rail is shown (I8). */
export interface RailResults { dc: DcState; pdn: PdnState }
/**
 * The board pointer. `layer`: the active layer, whose map the readouts sample. `net`: the net of the copper on top under
 * the pointer, if any; `netLayer`: that copper's layer when it is not `layer` (a trace drawn over the heatmap).
 */
export type Cursor = { x: number; y: number; layer: string; net?: string; netLayer?: string }

export interface AppState extends FullwaveActions {
  engine: { status: 'starting' | 'ready' | 'stopped'; version?: string }
  project: ProjectState | null
  geometry: Record<string, LayerGeometry>
  classes: ClassifiedNet[]
  /** True while a nets.classify call is in flight. */
  classifying: boolean
  buses: Bus[]
  tab: Tab
  layout: Layout
  view: ViewState
  camera: Camera | null
  /** The board view's fit zoom (px/mm) for its current size, published for the status bar zoom %; null without a board. */
  fitZoom: number | null
  /** A zoom asked for from outside the board view (R22); the view consumes each new `seq` once. */
  zoomRequest: { seq: number; target: ZoomTarget } | null
  tool: Tool
  selection: Selection
  /** The rail shown and edited in Analysis setup; `dc`, `pdn` and the plane map are always this rail's (I8). */
  activeRail: number
  dc: DcState
  pdn: PdnState
  /** The full-wave check (`pdn.fullwave.*`): its own slice, see `store/fullwave.ts`. */
  fullwave: FullwaveState
  /**
   * The rails (by net) `project.open` reported without a `plane_model` in the file (they now run on the plane model), while the
   * one-time note about it is still to be shown: empty once `markPlaneNoteShown` ran, and for a project that already did.
   * The note's text is the UI's.
   */
  planeModelDefaulted: string[]
  /** The results of the other rails, by rail index (the active rail's entry is unused: its results are `dc` / `pdn`). */
  railResults: (RailResults | undefined)[]
  planemap?: PlaneMap
  /** The engine's message when the last `pdn.planemap` call failed (e.g. `no plane pair for VDD/GND`); cleared by the next success. */
  planemapError?: string
  cursorF?: number
  /** The load port whose |Z| the PDN tab shows (a ref of `pdn.result.other_loads`); `null`: the sign-off port. */
  pdnPort: string | null
  probes: Probe[]
  log: LogLine[]
  staleBanner: boolean
  /** What made the results stale, for the banner text: the board file changed on disk, or an in-app edit. */
  staleReason: 'edit' | 'disk'
  /** The board file changed on disk and the board on screen is the old one: the next run, or Reload, re-opens it (I17). */
  diskChange: boolean
  /** True while a board is being opened or re-opened (board.open, every layer's geometry, classify): `Opening board…`. */
  opening: boolean
  cursor: Cursor | null
  hint: string
  view3d: View3dState
  /**
   * The rails (by net) the one-time switches note lists: set when a project opens, for its rails with
   * `gnd_in_budget` or `computed_mount_l` off and not in the project's `[view3d] notes_dismissed`; a rail with both
   * switched on leaves it. Empty for a board opened as a new project.
   */
  switchNote: string[]
  /** The note's comparisons by rail net (`compareSwitches`); dropped by an edit of that rail or a board change. */
  switchCompare: Record<string, SwitchCompare>
  /** The KiCad link: always present, `off` until a hand-off or `linkConnect`. Solving never depends on it. */
  link: LinkSlice
  /** True while `link.refill` is in flight (the Refill buttons show `Refilling…`; at most one refill at a time). */
  refilling: boolean
  /** The open board's stackup differs from KiCad's (until the next board open): the status bar says so. */
  stackupDiffers: boolean
  /** A message the user must see in a dialog (a refused KiCad action); `dismissNotice` closes it. */
  notice: { title: string; text: string } | null
  /** The KiCad add-on install state: `desktop` false where the platform cannot install it (the browser). `null` until read. */
  plugin: { desktop: boolean; installed: string[] | null } | null
  /** Cross-probing with KiCad (selections both ways while the link is `linked`). On by default; kept for the session. */
  crossProbe: boolean
  setCrossProbe(on: boolean): void
  /** Select these KiCad items in KiCad and frame them. Only while `linked`; a user's button press. */
  selectInKicad(uuids: string[]): Promise<void>
  /** Select the (up to 10) connected vias with the largest |current| of the shown DC result in KiCad. */
  selectTopVias(): Promise<void>
  /** Refill every zone in KiCad (a user's button press); on a live board then solves it again. One at a time. */
  refillZones(): Promise<void>
  /** Draw a marker per positioned finding of the active rail on User.Comments (a user's menu item). */
  placeMarkers(): Promise<void>
  clearMarkers(): Promise<void>
  /** The small window beside KiCad's layout (KiCad's button opens it) instead of the workbench. */
  kicadPanel: boolean
  setKicadPanel(on: boolean): void
  /**
   * The map drawn in KiCad (`mapId`: a voltage drop, a current limit or a ground rise on a layer), or PLANE_Z for the plane
   * impedance at `f_hz`; the top of its scale (V, ohm, or a share of the limit); and what to tell the user about it.
   */
  kicadMap: { layer: string | null; note: string | null; top?: number; f_hz?: number; fix?: string }
  /** The small window shows every rail of the power tree at once, not the active one. */
  kicadWhole: boolean
  setKicadWhole(on: boolean): void
  /** Solves KiCad's board as it is now (the active rail, or the whole power tree), keeps the rails beside the board, and draws the map on the layout. */
  runInKicad(): Promise<void>
  /** Draws the map `layer` (`mapId`; default: the drop on the layer with the most of the rail's copper, or of the whole tree the layer closest to a current limit; PLANE_Z: |Z| at the cursor's frequency, else at the worst one) in KiCad. */
  showKicadMap(layer?: string, fix?: string): Promise<void>
  clearKicadMap(note?: string): Promise<void>
  /** The suggestions of the latest `fix.start`, and the job they are for: they count only while that is the shown result. */
  fixRun: FixRunState
  /** The job `suggestFixes` works on: the tree's with every rail shown, else the active rail's. Undefined without a current result. */
  fixTarget(): string | undefined
  suggestFixes(): Promise<void>
  /** Capacitor help for the shown impedance result (`cap.start`), as `fixRun` is for the current limits. */
  capRun: CapRunState
  /** The impedance job `checkCaps` works on. Undefined without a current result of the plane model. */
  capTarget(): string | undefined
  checkCaps(): Promise<void>
  /** The plane impedance around a suggested capacitor in KiCad, with its pads and vias outlined. */
  showCap(id: string): Promise<void>
  /** The current map of the suggestion's layer in KiCad, with its new vias and copper outlined. */
  showFix(id: string): Promise<void>
  /** The trace last clicked in KiCad, and whether the small window's Signal page is open: only then a click calculates it. */
  tracePick: TracePick | null
  traceOn: boolean
  setTraceOn(on: boolean): void
  traceRun: TraceRunState
  /** Calculates the trace last clicked, on KiCad's board as it is now. A newer click replaces it. */
  checkTrace(): Promise<void>
  /** The calculated trace in KiCad, dark red where its reference plane is missing; `at`: a close-up of that break. */
  showTrace(at?: number): Promise<void>
  /** The same, dark red where neighbour `k` of the crosstalk list runs beside it. */
  showNeighbour(k: number): Promise<void>
  /** Per net, for this session only. */
  noiseInputs: Record<string, NoiseInputs>
  /** Enters values for the calculated net (undefined: takes one back) and calculates what depends on them. */
  setNoiseInputs(patch: NoiseInputs): Promise<void>
  /** The runs of the small window, for the comparison before and after a change. */
  runHistory: RunHistory
  keepRun(of: string, on: boolean): void
  dismissNotice(): void
  refreshPlugin(): Promise<void>
  removePlugin(): Promise<void>

  /** Starts the link process for KiCad's API `socket` and connects. A failure only sets the link state; it never throws. */
  linkConnect(socket: string): Promise<void>
  linkDisconnect(): Promise<void>
  /**
   * A hand-off from KiCad's button: connect, then open KiCad's board when it has a file the app does not have open. A
   * hand-off for the socket of a link that is connecting or linked is a duplicate and does nothing.
   */
  handoff(socket: string): Promise<void>
  /** The Save / Discard / Cancel question before unsaved changes would be lost (true: go on); set by the app shell. */
  setCloseGuard(g: (() => Promise<boolean>) | null): void

  /**
   * Opens a project or a board. Everything is fetched first and swapped in only on success: a failed open leaves the open
   * project, its results and its board watch as they were (I1). The board it replaced is closed in the engine.
   */
  openProject(path: string): Promise<void>
  openBoard(path: string): Promise<void>
  /** Re-opens a board that changed on disk, solving nothing (the banner's Reload). Exclusive like a run. */
  reloadBoard(): Promise<void>
  saveProject(path?: string): Promise<void>
  /** Edits rail `i`; its results (only its own) become stale (R16, per rail). */
  updateRail(i: number, patch: Partial<Rail>): void
  /** Shows rail `i`: its setup and its own results (I8). Does nothing while a run is in progress. */
  setActiveRail(i: number): void
  /** Adds a rail for a power net no rail uses yet (none left: no net) and shows it. Not while a run is in progress. */
  addRail(): void
  /** The guided rail setup window. */
  railSetupOpen: boolean
  setRailSetupOpen(open: boolean): void
  /** Rail setups read from the board, for the user to check (`rails.suggest`). Rejects when the engine does. */
  suggestRails(jumpers?: Record<string, JumperState>): Promise<RailSuggestions>
  /**
   * Puts rails set up in the guided window into the project and shows the first. A net that has a rail keeps that rail's
   * other settings; an empty rail (no net) is dropped. Not while a run is in progress.
   */
  applyRails(rails: RailSetup[], jumpers?: Record<string, JumperState>): void
  /** The Power tree window. */
  treeOpen: boolean
  setTreeOpen(open: boolean): void
  treeRun: TreeRunState
  /** The tree read from the board, for the user to check (`tree.detect`), from `supplyRef` when given. Rejects when the engine does. */
  detectTree(supplyRef?: string): Promise<TreeProposal>
  /** What keeps `tree` from being solved or signed off with these rails (`tree.check`). Rejects when the engine does. */
  checkTree(tree: PowerTree, rails: Rail[]): Promise<TreeCheck>
  /** Puts the tree into the project (`null`: takes it out) with the loads of its rails, by net. Not while a run is in progress. */
  setTree(tree: PowerTree | null, sinks?: Record<string, Rail['sinks']>): void
  /** Solves the project's power tree: the DC result of every rail on it. */
  runTree(): Promise<void>
  /** The Signal integrity setup window. */
  siOpen: boolean
  setSiOpen(open: boolean): void
  siRun: SiRunState
  siColour: SiColour
  setSiColour(by: SiColour): void
  siPick: SiPick | null
  /** Shows the cross-section of `net` nearest to `at` (its longest one without a point); a net without one clears it. */
  pickSi(net: string | null, at?: { x: number; y: number; layer?: string }): void
  /** What the names on the board say about its signals (`si.suggest`). Rejects when the engine does. */
  suggestSi(): Promise<SiSuggestion>
  /** Puts the settings into the project (`null`: takes them out). Not while a run is in progress. */
  setSi(si: SiSpec | null): void
  runSi(): Promise<void>
  /** Stops the signal integrity run in progress; the result before it stays. */
  cancelSi(): Promise<void>
  /** Accepts the broken plane at one place with a reason and judges the result again. */
  acceptBreak(net: string, layer: string, at: [number, number], reason: string): Promise<void>
  /** Writes the signal integrity report, with its data beside it; solves first when there is no current result. */
  exportSiReport(): Promise<void>
  /** Removes rail `i` and its results; the last rail stays. Not while a run is in progress. */
  removeRail(i: number): void
  classify(): Promise<void>
  overrideClass(net: string, cls: NetClass): Promise<void>
  confirmClass(net: string): Promise<void>
  overrideClasses(map: Record<string, NetClass>): Promise<void>
  confirmClasses(nets: string[]): Promise<void>
  runDc(): Promise<void>
  runPdn(): Promise<void>
  /**
   * The current PDN job's effectiveness rows at `f_hz` (`pdn.effectiveness`). An evicted job (1004) is re-run once and the call
   * repeated; rejects with the engine's message otherwise.
   */
  pdnEffectiveness(f_hz: number): Promise<{ f_hz: number; effectiveness: EffectivenessRow[]; note: string | null }>
  /** Writes the current PDN job's port matrix as Touchstone (`pdn.touchstone`); an evicted job is re-run once. */
  exportTouchstone(path: string): Promise<{ path: string; ports: PdnPort[] }>
  /**
   * Export Touchstone…: asks where (the platform's save dialog), then `exportTouchstone`. The outcome goes to the solver
   * log; the engine's refusal (a legacy-model job, a run that did not keep every frequency) is also shown as a notice.
   */
  saveTouchstone(): Promise<void>
  /** Records that the plane-model-defaulted note was shown: saved with the project (`[view3d] plane_note_shown`). */
  markPlaneNoteShown(): void
  runAll(): Promise<void>
  /**
   * Solve live board: snapshot KiCad's open board through the link, open the snapshot as a live board and run all for the
   * active rail (or the power tree; `board`: solve nothing). Any failure logs one error line and leaves the open board and its results as they were.
   */
  solveLive(what?: 'rail' | 'tree' | 'board'): Promise<void>
  /** The run, export or reload in progress, if any; a run, export or reload asked for meanwhile does nothing. */
  running: null | 'dc' | 'pdn' | 'si' | 'all' | 'report' | 'reload' | 'compare' | 'live'
  /** The step executing inside `running`: the DC solve, the PDN sweep, writing the report or the switches' comparison. */
  phase: null | 'dc' | 'pdn' | 'si' | 'report' | 'compare'
  /**
   * Ask the engine for its version: ready with the version. Without an answer in 60 s (a one-file engine unpacks itself
   * on a cold start) the engine is marked stopped and the wait ends; a late answer still makes it ready (I12).
   */
  fetchEngineVersion(): Promise<void>
  setCursorF(f: number): void
  /** Shows load port `ref`'s |Z| on the PDN tab; `null` the sign-off port's. */
  setPdnPort(ref: string | null): void
  setTab(t: Tab): void
  setLayout(l: Layout): void
  setView(patch: Partial<ViewState>): void
  setCamera(c: Camera | null): void
  setFitZoom(z: number | null): void
  /** Ask the board view to zoom; a box or selection request also switches to the board tab, which applies it once sized. */
  requestZoom(target: ZoomTarget): void
  /** Mark request `seq` as applied (a newer request is kept). */
  consumeZoom(seq: number): void
  setTool(t: Tool): void
  setCursor(c: Cursor | null): void
  setHint(h: string): void
  select(kind: 'net' | 'part' | 'zone' | 'via', id: string, opts?: { add?: boolean; /** with a net or a pour: the part that was clicked with it */ part?: string }): void
  selectBus(name: string, opts?: { add?: boolean }): void
  setIsolate(on: boolean): void
  clearSelection(): void
  /**
   * Selects what was double-clicked in the 3D view as the Board tab's selection (so the Board tab shows it): a via as its
   * board via (R29, by position) and its net, a decap as its part, a sheet as its net; `pick3d` keeps the 3D details.
   * `null` clears the selection.
   */
  select3d(p: Pick3d | null): void
  addProbe(layer: string, x: number, y: number): number
  removeProbe(id: number): void
  clearProbes(): void
  markBoardChanged(cause?: 'edit' | 'disk'): void
  exportReport(kind: 'html' | 'pdf'): Promise<void>
  restartEngine(newClient: EngineClient): Promise<void>
  /**
   * Single-flight engine restart from every entry point (status bar, menu): `create` builds the new client, then the
   * project is re-opened on it and its version fetched. A call while one is in flight joins it and does not spawn again.
   */
  restart(create: () => Promise<EngineClient>): Promise<void>
  /** Changes 3D view settings (the project becomes dirty); a new `rail` or `region` reloads the scene. */
  setView3d(patch: Partial<View3dSettings>): void
  /** Loads the 3D scene of the view's rail and region, coloured by that rail's DC result when it has one. */
  loadScene(): Promise<void>
  /** Shows `box` (board mm) in the 3D view: stores it as the region, switches to the 3D tab and loads the scene. */
  openRegionIn3d(box: Box): void
  /**
   * Loads the GND return of every rail's current DC job added together (`dc.gnd_combined`) into `view3d.combined`, for
   * the 3D view's Return "all rails". Nothing is called again while the jobs are the same.
   */
  loadGndCombined(): Promise<void>
  /** Saves a PNG image (the 3D view's Save PNG) through the platform's save dialog; the outcome goes to the solver log. */
  saveImage(png: Blob, name: string): Promise<void>
  /** Dismisses the switches note for good: its rails go to the project's `[view3d] notes_dismissed` (saved with it). */
  dismissSwitchNote(): void
  /**
   * The note's Compare for rail `i`: solves what the switches that are off need, without changing the rail or its
   * results (a DC job with `gnd_in_budget` on; PDN with `computed_mount_l` on, and flat unless the rail's own current
   * PDN result is the flat one). Exclusive like a run.
   */
  compareSwitches(i: number): Promise<void>
  /** Append a line to the solver log (for callers outside the store, such as a failed engine start). */
  logLine(level: LogLine['level'], text: string): void
}

/** A net clicked in KiCad; `item`: the uuid of the one track or arc clicked, '' for a via or several items. */
export interface TracePick { net: string; item: string }
export interface TraceRunState {
  busy: boolean; pick?: TracePick; progress?: SiProgress; result?: TraceResult; error?: string
  /** what the result belongs to */
  forGeometry?: AppState['geometry']; forSi?: SiSpec; forOverrides?: Record<string, NetClass>
  live?: LiveProvenance; stale?: boolean
  /** the engine's job of the result, and what was asked of it afterwards */
  jobId?: string
  crosstalk?: { busy: boolean; result?: Crosstalk; error?: string }
  emission?: { busy: boolean; result?: Emission; error?: string }
}
/** The board, the signal settings or the net classes changed since the trace was calculated. */
export const traceStale = (s: Pick<AppState, 'traceRun' | 'geometry' | 'project'>): boolean => {
  const t = s.traceRun
  return !!t.result && (!!t.live?.stale || t.forGeometry !== s.geometry || t.forSi !== s.project?.si || t.forOverrides !== s.project?.overrides)
}
/** `kicadMap.layer` for the clicked trace (no copper layer has this name). */
export const TRACE_MAP = '|trace|'
const BREAK_MM = 2 // half the side of a break's close-up

export type AppStore = StoreApi<AppState>

/** The board caption: `LIVE` marks a board read from KiCad's open board (a snapshot of it). */
export function liveCaption(p: Pick<ProjectState, 'board' | 'boardPath' | 'liveSourcePath'>): string {
  const base = (x: string) => x.split(/[\\/]/).pop() ?? x
  return p.board.live ? `${p.liveSourcePath ? base(p.liveSourcePath) : 'KiCad board (not saved)'} · LIVE` : base(p.boardPath)
}

const EMPTY_SELECTION: Selection = { nets: [], parts: [], zones: [], vias: [], isolate: false }
/** A rail created in the app: both new switches on (a loaded project without them keeps them off). */
/** Whether the rail's load step is the engine's default for its currents (a saved project always names one). */
export function stepIsDefault(r: Rail): boolean {
  const half = 0.5 * r.sinks.reduce((s, k) => s + k.current_a, 0)
  return r.load_step_a === undefined || Math.abs(r.load_step_a - half) <= 1e-9 * half
}

const jumpersOf = (p: { jumpers?: Record<string, JumperState> }) => (p.jumpers && Object.keys(p.jumpers).length ? { jumpers: p.jumpers } : {})

const EMPTY_RAIL: Rail = { net: '', voltage: 0, source: { ref: '' }, sinks: [], gnd_in_budget: true, computed_mount_l: true }
const PLANE_MAP_DEBOUNCE_MS = 120
const DC_EVICTED = 1004
const SI_CANCELLED = 1009
const VERSION_TIMEOUT_MS = 60_000
const LOG_MAX = 2000
const HASH_POLL_MS = 2000
const SNAPSHOT_PATH = /\.kicad_pcb\.zst$/i

/** `0.1` -> `0.10`, `0.155` -> `0.155`, `1` -> `1.00`: cell sizes in mm. */
export function fmtMm(v: number): string {
  return v.toFixed(3).replace(/0$/, '')
}

/** True when the stale banner has something to say: a DC or PDN result exists and is stale (Task 8 minor). */
export function staleResultShown(s: Pick<AppState, 'staleBanner' | 'dc' | 'pdn'>): boolean {
  return s.staleBanner && ((s.dc.result !== undefined && s.dc.stale) || (s.pdn.result !== undefined && s.pdn.stale))
}

/** True when the board changed on disk and no stale result speaks for it: the banner offers Reload (I17). */
export function diskReloadShown(s: Pick<AppState, 'staleBanner' | 'dc' | 'pdn' | 'diskChange' | 'project'>): boolean {
  return s.project !== null && s.diskChange && !staleResultShown(s)
}

function ringArea(r: [number, number][]): number {
  let a = 0
  for (let i = 0; i < r.length; i++) {
    const [x0, y0] = r[i], [x1, y1] = r[(i + 1) % r.length]
    a += x0 * y1 - x1 * y0
  }
  return Math.abs(a) / 2
}

/** Zone area per net on one layer: every ring is a separate fractured filled polygon (no holes), so the areas add. */
export function zoneAreas(g: LayerGeometry | undefined): Map<string, number> {
  const out = new Map<string, number>()
  for (const z of g?.zones ?? []) {
    const area = z.rings.reduce((s, r) => s + ringArea(r), 0)
    out.set(z.net, (out.get(z.net) ?? 0) + area)
  }
  return out
}

/** The layer where `net` has the largest zone area (summed filled polygons); the first layer if it has none. */
export function planeLayer(layers: string[], geometry: Record<string, LayerGeometry>, net: string): string {
  let best = layers[0] ?? '', bestArea = 0
  for (const l of layers) {
    const area = zoneAreas(geometry[l]).get(net) ?? 0
    if (area > bestArea) { best = l; bestArea = area }
  }
  return best
}

/** Copper area per net on one layer: the unioned rings, outer minus holes. */
export function copperAreas(g: LayerGeometry | undefined): Map<string, number> {
  const out = new Map<string, number>()
  for (const [net, rings] of Object.entries(g?.nets ?? {})) {
    const area = rings.reduce((s, r) => s + ringArea(r.outer) - r.holes.reduce((h, x) => h + ringArea(x), 0), 0)
    out.set(net, area)
  }
  return out
}

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))

const VIEW3D_KEYS = ['rail', 'region_mm', 'z_scale', 'show', 'return_mode', 'peeled']

/** The 3D view state of a project's `[view3d]` table (`null`: defaults); unknown keys go to `extra` (and unknown `show` keys stay in `show`). */
export function view3dFromWire(w: View3dWire | null | undefined): View3dState {
  const r = w?.region_mm
  return {
    rail: w?.rail ?? null,
    region: r ? { x0: r[0], y0: r[1], x1: r[2], y1: r[3] } : null,
    zScale: w?.z_scale ?? null,
    show: { current: true, return: true, loops: true, ...w?.show },
    returnMode: w?.return_mode ?? 'rail',
    peeled: [...(w?.peeled ?? [])],
    extra: Object.fromEntries(Object.entries(w ?? {}).filter(([k]) => !VIEW3D_KEYS.includes(k))),
    scene: null, status: 'idle', stale: false, combined: null,
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
const DEFAULT_VIEW3D = view3dFromWire(null)
const view3dIsDefault = (v: View3dSettings) =>
  v.rail === null && v.region === null && v.zScale === null && same(v.show, DEFAULT_VIEW3D.show) &&
  v.returnMode === DEFAULT_VIEW3D.returnMode && v.peeled.length === 0 && Object.keys(v.extra).length === 0

/**
 * The `[view3d]` table to save: the settings only, no `null` (TOML has none: a whole-rail view has no `region_mm`, an
 * automatic z scale no `z_scale`). `null` when every setting is the default and nothing else was loaded: no table is
 * written, so a project that never had one is saved as before.
 */
export function view3dToWire(v: View3dSettings): View3dWire | null {
  if (view3dIsDefault(v)) return null
  return {
    ...(v.rail !== null ? { rail: v.rail } : {}),
    ...(v.region ? { region_mm: [v.region.x0, v.region.y0, v.region.x1, v.region.y1] as [number, number, number, number] } : {}),
    ...(v.zScale !== null ? { z_scale: v.zScale } : {}),
    show: { ...v.show }, return_mode: v.returnMode, peeled: [...v.peeled],
    ...v.extra,
  }
}

/** Rails of a just-opened project the switches note lists: a switch off and not dismissed. */
export function switchNoteRails(rails: Rail[], v: View3dWire | null | undefined): string[] {
  const d = v?.notes_dismissed
  const dismissed = new Set(Array.isArray(d) ? d.filter((x): x is string => typeof x === 'string') : [])
  return rails.filter(r => r.net && !(r.gnd_in_budget && r.computed_mount_l) && !dismissed.has(r.net)).map(r => r.net)
}

/** The highest |Z| up to f_max (the band the target applies to), ohm; null when no sweep frequency is in that band. */
export function zPeak(r: Pick<PdnResult, 'f' | 'z' | 'f_max'>): number | null {
  let peak: number | null = null
  r.f.forEach((f, k) => { if (f <= r.f_max && (peak === null || r.z[k] > peak)) peak = r.z[k] })
  return peak
}

/** The load with the highest value, or null when there is none. */
function worstLoad(v: Record<string, number>): { load: string; v: number } | null {
  let w: { load: string; v: number } | null = null
  for (const [load, x] of Object.entries(v)) if (w === null || x > w.v) w = { load, v: x }
  return w
}

/** The DC result of one rail of the latest tree run: what it was solved on, and whether that is still so, holds for the whole run. */
export function treeDc(s: Pick<AppState, 'treeRun' | 'dc' | 'railResults' | 'activeRail'>): DcState | undefined {
  const jobs = new Set(Object.values(s.treeRun.result?.dc_job_ids ?? {}))
  return [s.dc, ...s.railResults.map((e, i) => (i === s.activeRail ? undefined : e?.dc))].find((d) => d?.jobId !== undefined && d.result && jobs.has(d.jobId))
}
/** Every rail's findings of the latest tree run, with those of the nets that are no rail. */
export function treeFindings(s: Pick<AppState, 'treeRun' | 'dc' | 'railResults' | 'activeRail'>): Finding[] {
  const jobs = new Set(Object.values(s.treeRun.result?.dc_job_ids ?? {}))
  const rails = [s.dc, ...s.railResults.map((e, i) => (i === s.activeRail ? undefined : e?.dc))]
  return [...rails.flatMap((d) => (d?.jobId !== undefined && jobs.has(d.jobId) ? d.result?.findings ?? [] : [])), ...(s.treeRun.result?.findings ?? [])]
}

/** `kicadMap.layer` for the plane impedance map (no copper layer has this name). */
export const PLANE_Z = '|Z|'
const MAP_REST_MS = 500
/** Where |Z| is largest up to f_max (the target is one level, so also furthest above it): the frequency worth a first look. */
export function worstF(r: Pick<PdnResult, 'f' | 'z' | 'f_max'>): number {
  let k = 0
  r.f.forEach((f, i) => { if (f <= r.f_max && r.z[i] > r.z[k]) k = i })
  return r.f[k]
}
const TRACE_STALE = 'The board or the settings changed, so the drawing was removed. Calculate the trace again.'
const MAP_STALE = 'The board or the rail changed since the last run, so the map was removed. Run again.'

export function createAppStore(initialClient: EngineClient, platform: Platform): AppStore {
  let client = initialClient
  let unsubClose: (() => void) | null = null
  let epoch = 0 // bumped on open; async results of older opens are dropped
  let probeId = 0
  let planeTimer: ReturnType<typeof setTimeout> | undefined
  let unwatch: (() => void) | null = null // the board file watch of the open project
  let watchSeq = 0
  let reopenNeeded = false // the board file changed on disk: the engine's cached parse is of the old file
  let restarting: Promise<void> | null = null
  let openSeq = 0 // the newest open; an older one that finishes later is dropped
  let opens = 0 // opens and re-opens in flight
  let sceneSeq = 0 // the newest view3d.scene call; an older answer is dropped
  let combinedSeq = 0 // the newest dc.gnd_combined call; an older answer is dropped
  let compareGen = 0 // bumped by every board change: a switch comparison solved across one is dropped
  const retired = new WeakSet<EngineClient>() // clients the store closed itself (restart): their failures are not stops
  let closeGuard: (() => Promise<boolean>) | null = null
  let republishLink = () => {}
  const kicadClasses = new Map<string, Record<string, string>>() // the KiCad net classes by board id, of the current link connection
  const ncArg = (boardId: string) => { const c = kicadClasses.get(boardId); return c ? { netclasses: c } : {} }
  let classifySeq = 0 // the newest nets.classify of the user or the KiCad sync: an older one that lands later is dropped
  let refillBusy = false
  let syncHook: (s: AppState, prev: AppState) => void = () => {}
  let solvingLive = false // Solve live board is between its guard and its run
  let liveGen = 0 // bumped by an engine restart or a link replaced: a Solve live or refill waiting on the old link is dropped
  let liveStaleFlag = false // KiCad's board is known to differ from the live board shown: its next results are stale at once
  let hashTimer: ReturnType<typeof setInterval> | undefined
  let hashFor: LinkClient | null = null // the link client with a link.board_hash request in flight (at most one, across re-solves too)
  let syncHash = () => {}
  let liveHook: (s: AppState, prev: AppState) => void = () => {}
  let crossProbeHook: (s: AppState, prev: AppState) => void = () => {}

  const store = createStore<AppState>((set, get) => {
    const log = (level: LogLine['level'], text: string, severity?: Warning['severity'], code?: string) =>
      set(s => ({ log: [...s.log.slice(-(LOG_MAX - 1)), { t: Date.now(), level, text, ...(severity ? { severity } : {}), ...(code ? { code } : {}) }] }))
    const logWarnings = (what: string, ws: Warning[]) => {
      for (const w of ws) log(w.severity === 'info' ? 'info' : 'warn', `${what}: ${w.text}`, w.severity, w.code)
    }

    /**
     * Every engine call goes through here so a closed engine always flips the status; a client the store retired itself
     * (a restart) or one already replaced does not.
     */
    const call = async <T>(f: () => Promise<T>): Promise<T> => {
      const c = client
      try { return await f() } catch (e) {
        if (e instanceof EngineError && e.code === -1 && c === client && !retired.has(c)) set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
        throw e
      }
    }

    /** Closes the current client on purpose (a restart): its listeners go first, so its end is not reported as a stop. */
    const retire = () => {
      unsubClose?.(); unsubClose = null
      const old = client
      if (retired.has(old)) return
      retired.add(old)
      try { old.close() } catch (e) { log('warn', `closing the old engine client failed: ${msg(e)}`) }
    }

    const setReopen = (v: boolean) => { reopenNeeded = v; if (get().diskChange !== v) set({ diskChange: v }) }

    /** Runs an open or re-open with `opening` set (the status bar's `Opening board…`). */
    const whileOpening = async <T>(f: () => Promise<T>): Promise<T> => {
      if (opens++ === 0) set({ opening: true })
      try { return await f() } finally { if (--opens === 0) set({ opening: false }) }
    }

    /** Drops a parsed board in the engine (I14). Never the board on screen; a failure only means there was nothing to drop. */
    const closeBoard = (id: string | undefined) => {
      if (!id || id === get().project?.board.board_id) return
      client.call('board.close', { board_id: id }).catch(() => { /* gone with its engine, or never opened */ })
    }

    /**
     * Every layer's geometry and the classes of an opened board. On failure the half-opened board is dropped in the engine,
     * unless another open is in flight (it may be loading the same content, which has the same id).
     */
    const fetchBoard = async (board: BoardInfo, overrides: Record<string, NetClass>) => {
      try {
        const geoms = await Promise.all(board.layers.map(l => call(() => client.call('board.geometry', { board_id: board.board_id, layer: l }))))
        const classes = await call(() => client.call('nets.classify', { board_id: board.board_id, overrides, ...ncArg(board.board_id) }))
        const geometry: Record<string, LayerGeometry> = {}
        board.layers.forEach((l, i) => { geometry[l] = geoms[i] })
        return { geometry, classes }
      } catch (e) {
        if (opens <= 1) closeBoard(board.board_id)
        throw e
      }
    }

    const subscribeClose = () => {
      unsubClose?.()
      unsubClose = client.onClose(reason => {
        void reason // the client logs "engine stopped: <reason>" itself (once, and not for a deliberate close)
        if (restarting) return // the engine being replaced ends as part of the restart, which reports its own outcome
        set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
      })
    }
    subscribeClose()

    const rail = (): Rail | undefined => get().project?.rails[get().activeRail]
    const FRESH: RailResults = { dc: { stale: false }, pdn: { stale: false } }
    const staleOf = (e: RailResults | undefined): RailResults | undefined =>
      e && { dc: { ...e.dc, stale: true }, pdn: { ...e.pdn, stale: true } }
    /** Every rail's results stale (a board change: none was solved on this copper). */
    const allStale = (s: AppState) => (compareGen++, {
      dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, fullwave: staleFullwave(s.fullwave), railResults: s.railResults.map(staleOf), staleBanner: true,
      view3d: { ...s.view3d, stale: true }, switchCompare: {}, treeRun: { ...s.treeRun, stale: true }, siRun: { ...s.siRun, stale: true },
    })
    /** `f` applied to the DC state of every rail with a net in `nets`. */
    const mapDc = (s: AppState, nets: (net: string) => boolean, f: (dc: DcState, r: Rail) => DcState) => {
      const rails = s.project?.rails ?? [], active = rails[s.activeRail]
      return {
        dc: active && nets(active.net) ? f(s.dc, active) : s.dc,
        railResults: rails.map((r, i): RailResults | undefined => {
          const e = s.railResults[i]
          return i === s.activeRail || !nets(r.net) ? e : { dc: f(e?.dc ?? { stale: false }, r), pdn: e?.pdn ?? { stale: false } }
        }),
      }
    }
    /** An edit on the tree reaches every rail of it through the shared ground: all their DC results are stale. */
    const staleTree = (tree: PowerTree | undefined) => {
      if (!tree) return
      set(s => {
        const m = mapDc(s, n => onTree(tree, n), dc => ({ ...dc, stale: true }))
        const shown = onTree(tree, s.project?.rails[s.activeRail]?.net) && !!s.dc.result
        const scene = s.view3d.forJob && onTree(tree, s.view3d.forRail?.net) ? { view3d: { ...s.view3d, stale: true } } : {}
        return { ...m, ...scene, treeRun: { ...s.treeRun, stale: true }, ...(shown ? { staleBanner: true, staleReason: 'edit' as const } : {}) }
      })
    }
    const staleSi = () => set(s => (s.siRun.result ? { siRun: { ...s.siRun, stale: true } } : {}))
    const liveStale = <T extends { live?: LiveProvenance }>(x: T): T => (x.live && !x.live.stale ? { ...x, live: { ...x.live, stale: true } } : x)
    /** `a` (every result stale) with the live provenance of every result stale too: none of them was solved on the board now open. */
    const liveAllStale = (s: AppState, a: ReturnType<typeof allStale>) => ({
      ...a, dc: liveStale(a.dc), pdn: liveStale(a.pdn), siRun: liveStale(a.siRun), traceRun: liveStale(s.traceRun), railResults: a.railResults.map(e => e && { dc: liveStale(e.dc), pdn: liveStale(e.pdn) }),
    })
    const fw = createFullwaveActions({
      get, set: f => set(f), client: () => client, epoch: () => epoch, call, log, retired: c => retired.has(c), askOpenEms: () => platform.openFileDialog('openems'),
    })
    /** Shows rail `i` with `results` as its own; the plane map and cursor frequency belonged to the rail shown before. */
    const show = (i: number, results: RailResults, stash: (RailResults | undefined)[]) => {
      clearTimeout(planeTimer)
      stash[i] = undefined
      fw.dropFullwaveRun() // the check of the rail left is cancelled in the engine at once
      set(s => ({
        activeRail: i, railResults: stash, dc: results.dc, pdn: results.pdn, fullwave: freshFullwave(s.fullwave), // a check belongs to the PDN job of the rail it ran on
        staleBanner: results.dc.stale || results.pdn.stale,
        planemap: undefined, planemapError: undefined, cursorF: undefined, pdnPort: null,
        // the rail's plane, as on open; a rail without a net has none, and the layer stays
        view: s.project?.rails[i]?.net ? { ...s.view, activeLayer: planeLayer(s.project.board.layers, s.geometry, s.project.rails[i].net) } : s.view,
      }))
      // a 3D view that follows the active rail now shows another rail
      const v = get().view3d
      if (v.rail === null && v.status !== 'idle') void get().loadScene()
    }
    const mutate = (fn: (p: ProjectState) => ProjectState) =>
      set(s => (s.project ? { project: { ...fn(s.project), dirty: true } } : {}))

    const stopWatching = () => { watchSeq++; unwatch?.(); unwatch = null }
    /** Watches the board file of the open project (Task 17): a change on disk marks every result stale. */
    const watchBoard = (boardPath: string) => {
      stopWatching()
      const seq = watchSeq
      platform.watchFile(boardPath, () => { if (seq === watchSeq) get().markBoardChanged('disk') }).then(
        stop => { if (seq === watchSeq) unwatch = stop; else stop() },
        e => log('warn', `cannot watch ${boardPath}: ${msg(e)}`),
      )
    }

    const resetForOpen = () => {
      stopWatching()
      setReopen(false)
      epoch++
      liveStaleFlag = false
      clearTimeout(planeTimer)
      fw.dropFullwaveRun()
      set({
        geometry: {}, classes: [], classifying: false, buses: [], selection: EMPTY_SELECTION, probes: [], camera: null, activeRail: 0, railResults: [],
        running: null, phase: null, dc: { stale: false }, pdn: { stale: false }, fullwave: freshFullwave(get().fullwave), planemap: undefined, planemapError: undefined, cursorF: undefined, pdnPort: null, staleBanner: false, staleReason: 'edit',
        cursor: null, switchCompare: {}, stackupDiffers: false, treeRun: { stale: false }, treeOpen: false, siRun: { stale: false }, siOpen: false, siPick: null, traceRun: { busy: false }, tracePick: null,
      })
    }

    interface Opened {
      board: BoardInfo; boardPath: string; path: string | undefined; rails: Rail[]; overrides: Record<string, NetClass>
      view3d: View3dWire | null; liveSourcePath?: string; planeModelDefaulted?: string[]; tree?: PowerTree; si?: SiSpec; jumpers?: Record<string, JumperState>
    }
    /**
     * I1: an open fetches everything first (`fetch` and then every layer and the classes) and swaps the state only on
     * success; until then the open project, its results and its board watch are untouched, so a failed open changes
     * nothing. The swap closes the board it replaced in the engine (I14). An open overtaken by a newer one is dropped.
     */
    const openWith = (fetch: () => Promise<Opened>) => {
      const token = ++openSeq
      return whileOpening(async () => {
        const o = await fetch()
        const { geometry, classes } = await fetchBoard(o.board, o.overrides)
        if (token !== openSeq) return
        const replaced = get().project?.board.board_id
        resetForOpen()
        set(s => ({
          project: { path: o.path, boardPath: o.boardPath, board: o.board, rails: o.rails, overrides: o.overrides, dirty: false, ...(o.liveSourcePath !== undefined ? { liveSourcePath: o.liveSourcePath } : {}), ...(o.tree ? { tree: o.tree } : {}), ...(o.si ? { si: o.si } : {}), ...(o.jumpers ? { jumpers: o.jumpers } : {}) },
          geometry, classes, buses: groupBuses(o.board.nets), view3d: view3dFromWire(o.view3d),
          switchNote: o.path === undefined ? [] : switchNoteRails(o.rails, o.view3d),
          planeModelDefaulted: o.path === undefined || o.view3d?.plane_note_shown === true ? [] : [...(o.planeModelDefaulted ?? [])],
          view: {
            ...s.view,
            activeLayer: planeLayer(o.board.layers, geometry, o.rails[0]?.net ?? ''),
            visible: Object.fromEntries(o.board.layers.map(l => [l, true])),
          },
        }))
        if (!o.board.live) watchBoard(o.boardPath) // a live board is a snapshot of KiCad's, not a file that changes on disk
        closeBoard(replaced)
        logWarnings('Board', o.board.warnings) // with their codes: a stale or missing zone fill gets its Refill button
      })
    }

    /**
     * Re-opens the open project's board in the engine (`board.open` + geometry + classify) and swaps the result in, keeping
     * rails, class overrides, unsaved edits and the camera. Board ids belong to an engine process and the engine caches
     * parsed boards by id, so this is how a restarted engine, or a board file changed on disk, gets current copper.
     * Selection and probes naming things the board no longer has are dropped; with `changed` (the file's content differs)
     * so are zone and via selections (positional ids) and the layer state follows the new layer list. Every result is
     * marked stale: none of them was solved on this copper. With `closeReplaced` the board it replaced is closed in the
     * engine (not after a restart: the new engine never had the old process's ids).
     */
    const reopenBoard = (changed: boolean, closeReplaced = true, to?: { path: string; liveSourcePath?: string }): Promise<void> => whileOpening(async () => {
      const p = get().project, my = epoch
      if (!p) return
      // a live board is re-opened live (its path is the snapshot): the engine's id and its not-signed-off verdict depend on it
      const live = to ? true : p.board.live
      const board = await call(() => client.call('board.open', { path: to?.path ?? p.boardPath, ...(live ? { live: true } : {}) }))
      const { geometry, classes } = await fetchBoard(board, get().project?.overrides ?? p.overrides)
      if (my !== epoch) return
      // a live re-open replaces the results' board: whatever was in flight for the old one (a run, a hash answer) is dropped,
      // and the snapshot is not a file that changes on disk (a change seen on the KiCad file before is no longer pending)
      if (to) { epoch++; setReopen(false); stopWatching(); fw.dropFullwaveRun() }
      set(s => {
        const nets = new Set(board.nets), parts = new Set(board.footprints.map(f => f.ref)), layers = new Set(board.layers)
        const view = !changed ? s.view : {
          ...s.view,
          activeLayer: layers.has(s.view.activeLayer) ? s.view.activeLayer : planeLayer(board.layers, geometry, s.project?.rails[s.activeRail]?.net ?? ''),
          visible: Object.fromEntries(board.layers.map(l => [l, s.view.visible[l] ?? true])),
        }
        return {
          project: s.project ? { ...s.project, board, ...(to ? { boardPath: to.path, liveSourcePath: to.liveSourcePath } : {}) } : s.project,
          geometry, classes, buses: groupBuses(board.nets), view,
          selection: {
            ...s.selection,
            nets: s.selection.nets.filter(n => nets.has(n)),
            parts: s.selection.parts.filter(r => parts.has(r)),
            ...(changed ? { zones: [], vias: [], pick3d: null } : {}),
          },
          probes: changed ? s.probes.filter(pr => layers.has(pr.layer)) : s.probes,
          ...(to ? liveAllStale(s, allStale(s)) : allStale(s)),
        }
      })
      if (to) liveStaleFlag = false
      if (closeReplaced && p.board.board_id !== board.board_id) closeBoard(p.board.board_id)
      logWarnings('Board', board.warnings)
    })

    /** Before any run or export: a board changed on disk is re-opened first, so nothing is solved on the cached old copper. */
    const refreshFromDisk = async (): Promise<boolean> => {
      if (!reopenNeeded) return true
      setReopen(false) // a change that lands while this runs sets it again and is not lost
      try {
        log('info', 'Board file changed on disk: re-opening it')
        await reopenBoard(true)
        return true
      } catch (e) {
        setReopen(true)
        log('error', `cannot re-open the changed board: ${msg(e)}`)
        return false
      }
    }

    const opened = (what: string, p: Promise<void>) =>
      p.catch(e => { log('error', `${what}: ${msg(e)}`); throw e })

    /** A run's failure: R12 clears its result. A run stopped by a restart (I6) says so rather than reporting an error. */
    const runFailed = (c: EngineClient, what: string, e: unknown) => {
      const stopped = retired.has(c)
      log(stopped ? 'info' : 'error', stopped ? `${what} stopped by the engine restart` : `${what} failed: ${msg(e)}`)
      return stopped ? 'stopped by the engine restart' : msg(e)
    }

    /** The provenance of a result solved on the open board when that is a live board. */
    const liveOf = (p: ProjectState): LiveProvenance | undefined =>
      p.board.live ? { sha256: p.board.sha256, snapshotPath: p.boardPath, stale: liveStaleFlag || get().link.state !== 'linked' } : undefined

    const runDcInner = async (): Promise<boolean> => {
      const st = get(), p = st.project, r = rail(), my = epoch, c = client
      if (!p || !r) return false
      if (onTree(p.tree, r.net)) return runTreeInner() // solved with the rails it shares the ground with
      set(s => ({
        phase: 'dc',
        dc: { stale: s.dc.stale, jobId: undefined, progress: undefined, returnProgress: undefined, result: s.dc.result, forGeometry: s.dc.forGeometry, error: undefined, durationMs: s.dc.durationMs, live: s.dc.live },
      }))
      log('info', `DC solve started · ${r.net}`)
      const t0 = performance.now()
      let off: (() => void) | undefined
      try {
        off = c.onNotify('dc.progress', pr => {
          const id = get().dc.jobId
          if (my === epoch && (id === undefined || pr.job_id === id)) {
            // R3c: the rail and its GND return count their own steps and interleave; each keeps its own progress
            const ret = pr.phase === 'return'
            set(s => ({ dc: { ...s.dc, ...(ret ? { returnProgress: pr } : { progress: pr }) } }))
            log('info', `DC ${ret ? 'GND return step' : 'step'} ${pr.step}/${pr.steps} · h ${fmtMm(pr.h * 1e3)} mm`)
          }
        })
        const { job_id } = await call(() => c.call('dc.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        set(s => ({ dc: { ...s.dc, jobId: job_id } }))
        const w = await call(() => c.call('dc.result', { job_id }))
        if (my !== epoch) return false
        const result = decodeDcResult(w)
        const durationMs = Math.round(performance.now() - t0)
        set(s => ({ dc: { ...s.dc, result, forGeometry: s.geometry, forRail: r, stale: false, error: undefined, durationMs, live: liveOf(p) } }))
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `DC solve ${w.converged ? 'converged' : 'did not converge'} in ${durationMs} ms · max drop ${eng(w.max_drop_v, 'V')}`)
        logWarnings('DC', w.warnings)
        // a 3D scene of this rail now has a newer job to colour it
        const v = get().view3d
        if (v.status !== 'idle' && (v.rail ?? rail()?.net) === r.net) void get().loadScene()
        else if (v.returnMode === 'all' && v.scene) void get().loadGndCombined() // another rail's return changed the sum
        return true
      } catch (e) {
        if (my === epoch) {
          const error = runFailed(c, 'DC run', e)
          set(s => ({ dc: { stale: s.dc.stale, jobId: s.dc.jobId, result: undefined, error } }))
        }
        return false
      } finally {
        off?.()
        if (my === epoch) set({ phase: null })
      }
    }

    /** Solves the project's tree and shares its results out: one DC result per rail. True when the active rail has a new one, or is not on the tree. */
    const runTreeInner = async (): Promise<boolean> => {
      const p = get().project, tree = p?.tree, my = epoch, c = client
      if (!p || !tree) return false
      const nets = (n: string) => onTree(tree, n)
      set(s => ({
        phase: 'dc', treeRun: { stale: s.treeRun.stale, result: s.treeRun.result, durationMs: s.treeRun.durationMs },
        ...mapDc(s, nets, dc => ({ ...dc, progress: undefined, returnProgress: undefined, error: undefined })),
      }))
      log('info', `Power tree solve started · one ground for every rail`)
      const t0 = performance.now()
      let off: (() => void) | undefined
      try {
        off = c.onNotify('tree.progress', pr => {
          const id = get().treeRun.jobId
          if (my !== epoch || (id !== undefined && pr.job_id !== id)) return
          set(s => ({ treeRun: { ...s.treeRun, progress: pr } }))
          log('info', `Power tree step ${pr.step}/${pr.steps} · ${pr.text}`)
        })
        const { job_id } = await call(() => c.call('tree.run', {
          board_id: p.board.board_id, tree, rails: loadedRails(p.rails), overrides: p.overrides, ...ncArg(p.board.board_id), ...jumpersOf(p),
        }))
        if (my !== epoch) return false
        set(s => ({ treeRun: { ...s.treeRun, jobId: job_id } }))
        const w = await call(() => c.call('tree.result', { job_id }))
        const solved: Record<string, DcResult> = {}
        for (const [net, id] of Object.entries(w.dc_job_ids)) {
          if (my !== epoch) return false
          solved[net] = decodeDcResult(await call(() => c.call('dc.result', { job_id: id })))
        }
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0)
        set(s => {
          // an edit made while it ran: these are the results of the settings before it
          const now = s.project!, edited = now.tree !== tree || now.rails !== p.rails
          return {
            treeRun: { jobId: job_id, result: w, stale: edited, durationMs },
            ...mapDc(s, nets, (dc, r) => (solved[r.net]
              ? { result: solved[r.net], jobId: w.dc_job_ids[r.net], forGeometry: s.geometry, forRail: p.rails.find(x => x.net === r.net), stale: edited, durationMs, live: liveOf(p) }
              : { stale: dc.stale, error: `${r.net} has no load current, so the power tree has nothing to solve on it` })),
          }
        })
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        const over = Object.entries(w.rails).filter(([, x]) => !x.passed).map(([net]) => net)
        log('info', `Power tree solved in ${durationMs} ms · ${Object.keys(solved).length} rails, ${over.length ? `over budget: ${over.join(', ')}` : 'all within budget'}`)
        logWarnings('Power tree', w.warnings)
        const v = get().view3d
        if (v.status !== 'idle' && nets(v.rail ?? rail()?.net ?? '')) void get().loadScene()
        else if (v.returnMode === 'all' && v.scene) void get().loadGndCombined()
        const r = rail()
        return !r || !nets(r.net) || !!solved[r.net]
      } catch (e) {
        if (my === epoch) {
          const error = runFailed(c, 'Power tree run', e)
          set(s => ({ treeRun: { stale: s.treeRun.stale, error }, ...mapDc(s, nets, dc => ({ stale: dc.stale, error })) }))
        }
        return false
      } finally {
        off?.()
        if (my === epoch) set({ phase: null })
      }
    }

    /** Solves and judges the project's signals. True with a new result. */
    const runSiInner = async (): Promise<boolean> => {
      const p = get().project, si = p?.si, my = epoch, c = client, before = get().siRun.jobId
      if (!p || !si) return false
      set(s => ({ phase: 'si', siRun: { ...s.siRun, jobId: undefined, progress: undefined, error: undefined } }))
      log('info', 'Signal integrity run started')
      const t0 = performance.now()
      let off: (() => void) | undefined, step = ''
      try {
        off = c.onNotify('si.progress', pr => {
          const id = get().siRun.jobId
          if (my !== epoch || (id !== undefined && pr.job_id !== id)) return
          set(s => ({ siRun: { ...s.siRun, progress: pr } }))
          if (pr.step !== step) { step = pr.step; log('info', `Signal integrity: ${progressText(pr)}`) }
        })
        const { job_id } = await call(() => c.call('si.run', { board_id: p.board.board_id, si, overrides: p.overrides, ...ncArg(p.board.board_id) }))
        if (my !== epoch) return false
        set(s => ({ siRun: { ...s.siRun, jobId: job_id } }))
        const result = await call(() => c.call('si.result', { job_id }))
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0), now = get().project!
        set(s => ({
          siRun: { jobId: job_id, result, durationMs, forGeometry: s.geometry, forSpec: si, stale: now.si !== si || now.overrides !== p.overrides, live: liveOf(p) },
          siPick: s.siPick ? pickPiece(result, s.siPick.net) : null,
        }))
        const n = (st: string) => result.checks.filter(x => x.status === st).length
        log('info', `Signal integrity solved in ${durationMs} ms · ${result.checks.length} checks: ${n('pass') + n('warn')} pass, ${n('fail')} fail, ${n('held')} not signed off`)
        logWarnings('Signal integrity', result.warnings)
        return true
      } catch (e) {
        if (my === epoch) {
          const cancelled = e instanceof EngineError && e.code === SI_CANCELLED
          if (cancelled) log('info', 'Signal integrity run cancelled')
          const error = cancelled ? undefined : runFailed(c, 'Signal integrity run', e)
          set(s => ({ siRun: { ...s.siRun, jobId: before, progress: undefined, error } }))
        }
        return false
      } finally {
        off?.()
        if (my === epoch) set({ phase: null })
      }
    }

    const runPdnInner = async (): Promise<boolean> => {
      const p = get().project, r = rail(), my = epoch, c = client
      if (!p || !r) return false
      set(s => ({
        phase: 'pdn',
        pdn: { stale: s.pdn.stale, jobId: undefined, progress: undefined, result: s.pdn.result, durationMs: s.pdn.durationMs, forGeometry: s.pdn.forGeometry, live: s.pdn.live },
      }))
      log('info', `PDN sweep started · ${r.net}`)
      const t0 = performance.now()
      let off: (() => void) | undefined
      try {
        off = c.onNotify('pdn.progress', pr => {
          const id = get().pdn.jobId
          if (my === epoch && (id === undefined || pr.job_id === id)) {
            set(s => ({ pdn: { ...s.pdn, progress: pr } }))
            log('info', `PDN ${pr.phase} step ${pr.step}/${pr.steps}`)
          }
        })
        const { job_id } = await call(() => c.call('pdn.start', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        set(s => ({ pdn: { ...s.pdn, jobId: job_id } }))
        const result = await call(() => c.call('pdn.result', { job_id }))
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0)
        // a new job: a full-wave result belongs to the job it ran on, and a running check is cancelled at once
        fw.dropFullwaveRun()
        set(s => ({ pdn: { result, jobId: job_id, stale: false, durationMs, forRail: r, forGeometry: s.geometry, live: liveOf(p) }, fullwave: freshFullwave(s.fullwave) }))
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `PDN sweep done in ${durationMs} ms · ${result.f.length} points to ${eng(result.f_max, 'Hz')}${pdnModel(result) === 'cavity' ? ' · cavity model' : ''}`)
        logWarnings('PDN', result.warnings)
        return true
      } catch (e) {
        if (my === epoch) {
          const error = runFailed(c, 'PDN run', e)
          fw.dropFullwaveRun()
          set(s => ({ pdn: { stale: s.pdn.stale, result: undefined, error }, fullwave: freshFullwave(s.fullwave) }))
        }
        return false
      } finally {
        off?.()
        if (my === epoch) set({ phase: null })
      }
    }

    /**
     * A call on the current PDN job (effectiveness, Touchstone). The job is kept by the engine for a while only: an evicted job
     * (1004) is run again, as the DC path does for its job, and the call repeated once with the new job.
     */
    const onPdnJob = async <T,>(what: string, f: (jobId: string) => Promise<T>): Promise<T> => {
      const c = client
      const jobId = get().pdn.jobId
      if (!jobId || !get().pdn.result) throw new Error('run the PDN analysis first')
      try { return await call(() => f(jobId)) } catch (e) {
        if (!(e instanceof EngineError && e.code === DC_EVICTED)) throw e
        log('info', `PDN job was evicted by the engine; re-running PDN and retrying ${what}`)
        await exclusive('pdn', async () => { await runPdnInner() })
        const again = get().pdn.jobId
        if (!again || again === jobId || client !== c) throw new Error(`${what}: the PDN job was evicted and could not be re-run`)
        return call(() => f(again))
      }
    }

    const exclusive = async (kind: NonNullable<AppState['running']>, f: () => Promise<void>) => {
      if (get().running || get().opening || opens > 0) return
      const my = epoch
      set({ running: kind })
      try {
        if (!await refreshFromDisk()) return
        await f()
      } finally {
        if (my === epoch) {
          set({ running: null, phase: null })
          if (reopenNeeded) get().markBoardChanged('disk') // the file changed again during the run: its result is not current
        }
      }
    }

    /** Applies 3D view settings; true when the scene shown no longer matches them (another rail or region). */
    const applyView3d = (patch: Partial<View3dSettings>): boolean => {
      const before = get().view3d
      const changed = (Object.keys(patch) as (keyof View3dSettings)[]).filter(k => !same(patch[k] ?? null, before[k] ?? null))
      if (!changed.length) return false // a no-op leaves the project clean
      set(s => ({ view3d: { ...s.view3d, ...patch }, ...(s.project ? { project: { ...s.project, dirty: true } } : {}) }))
      return changed.includes('rail') || changed.includes('region')
    }

    // ---- the KiCad link (its own process: nothing below touches the engine client) ---------------------------------
    type RawLink = { state: 'off' | 'connecting' | 'linked' | 'lost' | 'unsupported'; kicadVersion?: string; board?: { name: string; path: string | null }; unsupported: string[]; error?: string }
    let raw: RawLink = { state: 'off', unsupported: [] }
    let linkClient: LinkClient | null = null
    let linkOff: (() => void)[] = []
    let linkSocket: string | null = null
    let linkSeq = 0
    const LINK_CONNECT_TIMEOUT_MS = 30_000

    /** Linked to a KiCad board other than the open board: a file with another path, or an unsaved board while a file board is open. */
    const otherBoard = (): boolean => {
      const kp = raw.board?.path, p = get().project
      if (raw.state !== 'linked' || !p || !raw.board) return false
      // KiCad's board has no file yet: only a live board of an unsaved board is that board
      if (!kp) return !(p.board.live && p.liveSourcePath === undefined)
      if (samePath(p.boardPath, kp)) return false
      return !(p.board.board_id.startsWith('live-') && p.liveSourcePath !== undefined && samePath(p.liveSourcePath, kp))
    }
    const publishLink = () => {
      const link: LinkSlice = { ...raw, state: otherBoard() ? 'other-board' : raw.state }
      const cur = get().link
      if (cur.state === link.state && cur.kicadVersion === link.kicadVersion && cur.board === link.board && cur.error === link.error
        && cur.unsupported === link.unsupported) return
      set({ link })
    }
    republishLink = publishLink
    const setRaw = (r: RawLink) => { raw = r; publishLink() }
    // ---- live boards: staleness by hash polling and by link state ---------------------------------------------------------
    const allResults = (s: AppState): { live?: LiveProvenance; stale?: boolean }[] => [s.dc, s.pdn, s.traceRun, ...s.railResults.flatMap(e => (e ? [e.dc, e.pdn] : []))]
    const unstaleLive = (s: AppState) => allResults(s).flatMap(x => (x.live && !x.live.stale ? [x.live] : []))
    /** The live results worth polling for: not stale for any reason (an edit or the board file makes them STALE, which is final too). */
    const currentLive = (s: AppState) => allResults(s).flatMap(x => (x.live && !x.live.stale && !x.stale ? [x.live] : []))
    /** Every live result is stale until the next Solve live board: it was not solved on KiCad's board as it is now. */
    const markLiveStale = () => {
      liveStaleFlag = true
      if (unstaleLive(get()).length === 0) return
      set(s => ({ dc: liveStale(s.dc), pdn: liveStale(s.pdn), traceRun: liveStale(s.traceRun), railResults: s.railResults.map(e => e && { dc: liveStale(e.dc), pdn: liveStale(e.pdn) }) }))
    }
    const hashTick = () => {
      const c = linkClient
      if (!c || hashFor === c) return
      hashFor = c
      const my = epoch
      c.boardHash().then(r => {
        if (my !== epoch || linkClient !== c || !r.fresh) return
        if (currentLive(get()).some(l => l.sha256 !== r.sha256)) markLiveStale()
      }, () => { /* a failed hash is ignored: a lost link reports itself through the link state */ }).finally(() => { if (hashFor === c) hashFor = null })
    }
    syncHash = () => {
      const want = get().link.state === 'linked' && linkClient !== null && currentLive(get()).length > 0
      if (want && hashTimer === undefined) hashTimer = setInterval(hashTick, HASH_POLL_MS)
      else if (!want && hashTimer !== undefined) { clearInterval(hashTimer); hashTimer = undefined } // an open request stays counted until it answers
    }
    liveHook = (s, prev) => {
      if (s.link.state !== prev.link.state && s.link.state !== 'linked') markLiveStale()
      if (s.link !== prev.link || s.dc !== prev.dc || s.pdn !== prev.pdn || s.railResults !== prev.railResults || s.traceRun !== prev.traceRun) syncHash()
    }

    // ---- cross-probe: app selection -> KiCad (debounced), KiCad selection -> app --------------------------------------
    const CROSSPROBE_DEBOUNCE_MS = 100
    let cpTimer: ReturnType<typeof setTimeout> | undefined
    let cpLastSent: Selection | null = null // the app's own last sent selection: the echo of it is ignored
    let cpLastReq: Set<string> | null = null // the uuids of the last request sent: KiCad reporting just those is an echo too
    let cpLastErr: string | null = null // the select error already logged: repeats stay quiet until a send succeeds or the link state changes
    const cpResetBaseline = () => { cpLastSent = null; cpLastReq = null }
    let cpApplying = false // an incoming KiCad selection is being applied: it is not sent back
    const cpActive = () => get().crossProbe && get().link.state === 'linked' && linkClient !== null
    const cpCancel = () => { if (cpTimer !== undefined) { clearTimeout(cpTimer); cpTimer = undefined } }
    const cpIndex = () => { const s = get(); return indexFor(s.geometry, s.project?.board.footprints ?? []) }
    const cpSend = () => {
      cpTimer = undefined
      const c = linkClient
      if (!c || !cpActive()) return
      const sel = get().selection
      const req = toKicad(sel, cpIndex())
      if (emptyRequest(req)) { cpResetBaseline(); return } // an empty selection (or nothing mappable) never clears KiCad's
      cpLastSent = sel
      cpLastReq = new Set(req.uuids)
      c.select({ ...req, zoom: true }).then(() => { if (linkClient === c) cpLastErr = null }, e => {
        const text = `KiCad link: select in KiCad failed: ${msg(e)}`
        if (text === cpLastErr) return
        cpLastErr = text
        log('info', text)
      })
    }
    crossProbeHook = (s, prev) => {
      if (s.crossProbe !== prev.crossProbe || s.link.state !== prev.link.state) { cpResetBaseline(); cpLastErr = null }
      if (s.project !== prev.project || s.geometry !== prev.geometry) cpResetBaseline()
      if (s.selection !== prev.selection && !cpApplying && (emptySelection(s.selection) || emptyRequest(toKicad(s.selection, cpIndex())))) cpResetBaseline()
      if (!s.crossProbe || s.link.state !== 'linked') { if (s.crossProbe !== prev.crossProbe || s.link.state !== prev.link.state) cpCancel(); return }
      if (s.selection === prev.selection || cpApplying || sameSelection(s.selection, prev.selection)) return
      cpCancel()
      cpTimer = setTimeout(cpSend, CROSSPROBE_DEBOUNCE_MS)
    }
    const onKicadSelection = (c: LinkClient, n: LinkSelectionNote) => {
      if (linkClient !== c || !n.items.length) return
      const traces = n.items.filter(i => i.net && (i.kind === 'track' || i.kind === 'arc' || i.kind === 'via'))
      const own = cpLastReq?.size === n.items.length && n.items.every(i => cpLastReq!.has(i.uuid)) // selected by the app
      if (traces.length && !own) {
        const pick = { net: traces[0].net!, item: traces.length === 1 && traces[0].kind !== 'via' ? traces[0].uuid : '' }
        if (!same(get().tracePick, pick) || traceStale(get()) || get().traceRun.error) {
          set({ tracePick: pick })
          if (get().traceOn) void get().checkTrace()
        }
      }
      if (!cpActive()) return
      const sel = fromKicad(n.items, cpIndex())
      if (emptySelection(sel)) return // nothing the app knows
      if (cpLastSent && sameSelection(sel, cpLastSent)) return // KiCad showing what the app sent
      if (cpLastReq?.size && n.items.length === cpLastReq.size && n.items.every(i => cpLastReq!.has(i.uuid))) return // the same items, as sent
      cpCancel() // a pending send is of a selection that is replaced now
      cpLastSent = sel
      cpLastReq = null // the request sent earlier is no longer what KiCad shows
      cpApplying = true
      try { set(s => ({ selection: { ...sel, isolate: s.selection.isolate } })) } finally { cpApplying = false }
      get().requestZoom({ kind: 'selection' })
    }


    // ---- KiCad net classes and stackup: read once per (board, link connection), never blocking -------------------------
    const syncDone = new Set<string>() // keys of syncs that completed
    const syncing = new Set<string>() // keys of syncs in flight
    const syncKicad = async (c: LinkClient, boardId: string): Promise<boolean> => {
      const my = epoch
      const current = () => linkClient === c && my === epoch && get().link.state === 'linked' && get().project?.board.board_id === boardId
      const failed = (what: string, e: unknown) => log('info', `KiCad link: ${what} not read from KiCad: ${msg(e)}`)
      try {
        const { classes } = await c.netclasses()
        if (current() && Object.keys(classes).length > 0) {
          if (!same(kicadClasses.get(boardId) ?? {}, classes)) staleSi()
          kicadClasses.set(boardId, classes)
          const seq = ++classifySeq
          set({ classifying: true })
          try {
            // the overrides of the moment it is sent; a classify started after this one wins
            const res = await call(() => client.call('nets.classify', { board_id: boardId, overrides: get().project!.overrides, netclasses: classes }))
            if (current() && seq === classifySeq) set({ classes: res })
          } finally { if (my === epoch && seq === classifySeq) set({ classifying: false }) }
        }
      } catch (e) { if (current()) failed('net classes', e) }
      try {
        const { layers } = await c.stackup()
        if (!current()) return false
        const r = await call(() => client.call('board.compare_stackup', { board_id: boardId, stackup: layers }))
        if (!current()) return false
        if (!r.same) {
          for (const d of r.differences) log('warn', `Stackup differs from KiCad: ${d}`)
          set({ stackupDiffers: true })
        }
        return true
      } catch (e) { if (!current()) return false; failed('stackup', e) }
      return current()
    }
    syncHook = () => {
      const st = get(), c = linkClient, id = st.project?.board.board_id
      if (!c || !id || st.link.state !== 'linked') return
      const key = `${id}|${linkSeq}`
      if (syncDone.has(key) || syncing.has(key)) return
      syncing.add(key)
      void syncKicad(c, id).then(done => { if (done) syncDone.add(key) }, () => {}).finally(() => { syncing.delete(key) })
    }

    // ---- actions on KiCad: each only from a user's button or menu item ------------------------------------------------
    const kicadReady = (): LinkClient | null => (get().link.state === 'linked' ? linkClient : null)
    /** Works out suggestions for the job `forJob` (`fix.*` or `cap.*`) into `slot`. They are dropped when another job is asked for. */
    let traceSeq = 0 // the newest trace asked for: an older one's answer is dropped
    /** Asks the trace's job for its crosstalk or its emission; the newest question of each kind counts. */
    const noiseSeq = { crosstalk: 0, emission: 0 }
    const noise = async (kind: 'crosstalk' | 'emission') => {
      const c = client, { result, jobId } = get().traceRun, seq = ++noiseSeq[kind]
      if (!result || !jobId) return
      const mine = () => get().traceRun.result === result && noiseSeq[kind] === seq
      const put = (x: TraceRunState['crosstalk'] & TraceRunState['emission']) => { if (mine()) set(s => ({ traceRun: { ...s.traceRun, [kind]: x } })) }
      const v = get().noiseInputs[result.net] ?? {}
      put({ busy: true, result: get().traceRun[kind]?.result as never })
      if (kind === 'crosstalk') set(s => ({ traceRun: { ...s.traceRun, progress: undefined } }))
      // a drawing of a neighbour belongs to the list it was picked from: another rise time can sort it differently
      if (kind === 'crosstalk' && get().kicadMap.layer === TRACE_MAP && get().kicadMap.fix?.startsWith('beside ')) void get().clearKicadMap()
      const off = kind === 'crosstalk' ? c.onNotify('si.progress', pr => { if (mine() && pr.job_id === jobId) set(s => ({ traceRun: { ...s.traceRun, progress: pr } })) }) : undefined
      try {
        const got = await call<Crosstalk | Emission>(() => kind === 'crosstalk'
          ? c.call('si.crosstalk', { job_id: jobId, ...(v.neighbour_rise_ps ? { rise_ps: v.neighbour_rise_ps } : {}) })
          : c.call('si.emission', { job_id: jobId, ...(v.swing_v ? { swing_v: v.swing_v } : {}), ...(v.rise_ps ? { rise_ps: v.rise_ps } : {}), ...(v.freq_mhz ? { freq_mhz: v.freq_mhz } : {}) }))
        put({ busy: false, result: got as never })
      } catch (e) { put({ busy: false, error: msg(e) }) } finally { off?.() }
    }
    const drawTrace = async (at?: number, beside?: number): Promise<void> => {
      const c = kicadReady(), st = get(), run = st.traceRun, r = run.result
      if (!c || !r || !run.live || traceStale(st)) return
      const mark = beside === undefined ? undefined : run.crosstalk?.result?.neighbours[beside]
      if (beside !== undefined && !mark) return
      const seq = ++mapSeq, fix = at !== undefined ? `break ${at}` : mark ? `beside ${mark.nets.join(' ')}` : undefined
      try {
        const whole = kicadTraceMapOf(r, run.live.sha256, mark), near = whole && at !== undefined ? closeUp(whole, r.breaks[at].at_mm, BREAK_MM) : whole
        if (!near) return
        const { shown } = await c.showMap({ ...near, ...(at === undefined ? {} : { rings_mm: [] }), zoom: true }) // close up a ring would cover the trace
        if (seq !== mapSeq) return
        if (!shown) { markLiveStale(); await get().clearKicadMap(TRACE_STALE); return }
        set({ kicadMap: { layer: TRACE_MAP, note: null, top: 1, ...(fix ? { fix } : {}) } })
        if (get().traceRun.result !== r || traceStale(get())) await get().clearKicadMap(TRACE_STALE)
      } catch (e) {
        log('error', `The trace was not drawn in KiCad: ${msg(e)}`)
        if (seq === mapSeq) set(s => ({ kicadMap: { ...s.kicadMap, note: `The trace was not drawn in KiCad: ${msg(e)}` } }))
      }
    }
    let reading: Promise<boolean> | null = null
    /** KiCad's board as it is now is the open one, read again only when it changed. False when it could not be read. */
    const freshBoard = (): Promise<boolean> => (reading ??= (async () => {
      const c = linkClient, current = () => { const p = get().project; return p?.board.live ? p.board.sha256 : undefined }
      if (!c || get().link.state !== 'linked') return false
      if (current() && !liveStaleFlag && (await c.boardHash()).sha256 === current()) return true
      const before = get().project?.board
      await get().solveLive('board')
      return !!current() && !liveStaleFlag && get().project!.board !== before
    })().finally(() => { reading = null }))
    const advise = async (slot: 'fixRun' | 'capRun', kind: 'fix' | 'cap', forJob: string | undefined, failed: string) => {
      const my = epoch, c = client, put = (v: AdviceState<unknown>) => set({ [slot]: v } as Partial<AppState>)
      if (!forJob || get().fixRun.busy || get().capRun.busy || get().running) return
      put({ forJob, busy: true })
      const mine = () => my === epoch && get()[slot].forJob === forJob
      let off: (() => void) | undefined
      try {
        off = c.onNotify('fix.progress', pr => {
          const id = get()[slot].jobId
          if (mine() && (id === undefined || id === pr.job_id)) put({ ...get()[slot], progress: pr })
        })
        const { job_id } = await call(() => c.call(`${kind}.start`, { job_id: forJob }))
        if (mine()) put({ ...get()[slot], jobId: job_id })
        const result = await call(() => c.call(`${kind}.result`, { job_id }))
        if (mine()) put({ forJob, jobId: job_id, busy: false, result })
      } catch (e) {
        log('error', `${failed}: ${msg(e)}`)
        if (mine()) put({ forJob, busy: false, error: msg(e) })
      } finally {
        off?.()
        if (get()[slot].busy && !mine()) put({ busy: false })
      }
    }
    const selectIn = async (uuids: string[]) => {
      const c = kicadReady()
      if (!c || uuids.length === 0) return
      cpLastSent = null; cpLastReq = new Set(uuids) // KiCad showing this back is not a selection to apply
      try { await c.select({ uuids, zoom: true }) } catch (e) { log('error', `Select in KiCad failed: ${msg(e)}`) }
    }
    let pluginErr = ''
    const refreshPlugin = async () => {
      const k = platform.kicad!
      if (k.desktop === false) { set({ plugin: { desktop: false, installed: [] } }); return }
      try {
        const r = await k.pluginStatus()
        pluginErr = ''
        set({ plugin: { desktop: true, installed: r.installed } })
      } catch (e) {
        // still the desktop app: the status is unknown (Remove stays enabled and reports what it finds)
        if (msg(e) !== pluginErr) log('info', `KiCad plugin status not read: ${msg(e)}`)
        pluginErr = msg(e)
        set({ plugin: { desktop: true, installed: null } })
      }
    }

    // ---- the small window beside KiCad --------------------------------------------------------------------------------
    let mapSeq = 0 // the newest draw or clear: an answer of an older draw says nothing about what is on the board
    const projectBeside = (board: string) => board.replace(/\.kicad_pcb$/i, '') + '.project.toml'
    /** KiCad's board with the rails kept beside it, when that file is there and is of this board; else the board alone. */
    const openBesideBoard = async (board: string) => {
      const path = projectBeside(board)
      let info: Awaited<ReturnType<typeof readProject>> | null = null
      try { info = await readProject(path) } catch (e) { log('info', `No rails kept for this board yet (${msg(e)})`) }
      if (info && samePath(info.board_path, board)) await get().openProject(path)
      else await get().openBoard(board)
      set(s => ({ kicadWhole: !!s.project?.tree, runHistory: {}, fixRun: { busy: false }, capRun: { busy: false } })) // rails that share a ground are shown together
    }
    const readProject = (path: string) => call(() => client.call('project.open', { path }))
    /** After a run in the small window: its result, for the comparison with the next one. */
    const remember = (of: string | undefined) => {
      const s = get(), d = of === ALL ? treeDc(s) : s.dc, p = s.project
      if (!of || !p || !d?.result || !d.live || d.stale || d.live.stale || d.forGeometry !== s.geometry) return
      const r = d.result, z = s.pdn.stale || s.pdn.forGeometry !== s.geometry ? undefined : s.pdn.result
      const loads = of === ALL
        ? Object.entries(s.treeRun.result!.rails).flatMap(([net, x]) => x.loads.map(l => ({ net, ref: l.ref, total_v: l.total_v, budget_v: x.budget_v })))
        : Object.entries(r.load_total_v ?? r.load_drops).map(([ref, total_v]) => ({ net: of, ref, total_v, budget_v: r.budget_v }))
      const peak = z && of !== ALL ? z.z[z.f.indexOf(worstF(z))] : undefined
      set({ runHistory: record(s.runHistory, {
        of, at: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }), sha256: d.live.sha256, settings: settingsOf(p.tree, p.rails, of), loads,
        over: currentFindings(of === ALL ? treeFindings(s) : r.findings).length, ...(peak !== undefined ? { peak_ohm: peak } : {}),
      }) })
    }
    /** After a run in the small window: the rails go beside the board. A file already there is never overwritten unseen. */
    const keepRailsBesideBoard = async () => {
      const p = get().project
      if (!p?.dirty || !p.rails.some(r => r.net) || !p.liveSourcePath) return
      if (p.path) { await get().saveProject().catch(() => { /* logged; still unsaved */ }); return }
      try {
        const r = await call(() => client.call('project.save', { path: projectBeside(p.liveSourcePath!), board: p.liveSourcePath!, rails: p.rails, overrides: p.overrides, ...(p.tree ? { tree: p.tree } : {}), ...(p.si ? { si: p.si } : {}), ...jumpersOf(p), create: true }))
        set(s => (s.project && s.project.rails === p.rails && s.project.overrides === p.overrides && s.project.si === p.si ? { project: { ...s.project, path: r.path, dirty: false } } : {}))
      } catch (e) { log('warn', `The rails were not kept beside the board: ${msg(e)}`) }
    }

    const wireBoard = (b: { name: string; path: string | null } | null | undefined) => (b ? { name: b.name, path: b.path } : undefined)

    /** An engine restart or a link replaced: a Solve live or refill still waiting on the link is dropped, and Run all, Export,
     * Solve live and Refill are available again at once (a link failure never blocks solving). */
    const dropLiveWork = () => {
      liveGen++
      solvingLive = false
      refillBusy = false
      set(s => ({ refilling: false, ...(s.running === 'live' ? { running: null, phase: null } : {}) }))
    }

    const dropLink = () => {
      dropLiveWork()
      linkSeq++
      kicadClasses.clear()
      for (const f of linkOff) f()
      linkOff = []
      const c = linkClient
      linkClient = null; linkSocket = null
      cpResetBaseline(); cpLastErr = null
      if (c) { try { c.close() } catch (e) { log('warn', `closing the link failed: ${msg(e)}`) } }
      return c
    }

    const linkConnect = async (socket: string) => {
      const kicad = platform.kicad
      if (!kicad) return
      void dropLink() // link_start replaces a running link itself: no stop here (it could reorder and kill the new link)
      const seq = linkSeq
      linkSocket = socket
      setRaw({ state: 'connecting', unsupported: [] })
      let c: LinkClient | null = null
      try {
        const transport = await kicad.startLink(socket, line => log('info', `KiCad link: ${line}`))
        if (seq !== linkSeq) {
          // ended (disconnect) or replaced while starting: detach, and stop the process unless a newer link owns it now
          transport.close()
          if (linkSocket === null) void kicad.stopLink?.().catch(() => {})
          return
        }
        c = new LinkClient(transport, l => log(l.level, l.text))
        const mine = c
        linkClient = mine
        linkOff = [
          mine.onSelection(n => onKicadSelection(mine, n)),
          () => cpCancel(),
          mine.onState(n => {
            if (linkClient !== mine) return
            if (n.state === 'linked') setRaw({ state: 'linked', kicadVersion: n.kicad_version ?? raw.kicadVersion, board: wireBoard(n.board), unsupported: raw.unsupported })
            else if (n.state === 'lost') { log('warn', `KiCad link lost${n.reason ? `: ${n.reason}` : ''}`); setRaw({ state: 'lost', kicadVersion: raw.kicadVersion, unsupported: raw.unsupported, error: n.reason }) }
            else setRaw({ state: 'off', unsupported: [] })
          }),
          mine.onClose(reason => {
            if (linkClient !== mine) return
            linkClient = null; linkSocket = null // the one log line of this exit is the client's own `link stopped: …`
            setRaw({ state: 'lost', kicadVersion: raw.kicadVersion, unsupported: raw.unsupported, error: reason })
          }),
        ]
        const r = await mine.connect(socket, { timeoutMs: LINK_CONNECT_TIMEOUT_MS })
        if (seq !== linkSeq) return
        setRaw({ state: 'linked', kicadVersion: r.kicad_version, board: wireBoard(r.board), unsupported: [] })
        log('info', `KiCad link: KiCad ${r.kicad_version}${r.board ? ` · ${r.board.name || 'unsaved board'}` : ''}`)
        mine.status().then(st => { if (linkClient === mine && raw.state !== 'off') setRaw({ ...raw, unsupported: st.unsupported }) }, () => { /* the link reports its own loss */ })
      } catch (e) {
        if (seq !== linkSeq) return
        if (c && c.state === 'stopped') return // the link process ended: onClose set `lost` and the client logged it
        const m = msg(e)
        dropLink()
        void kicad.stopLink?.().catch(() => {})
        if (e instanceof LinkError && e.code === -2) {
          log('warn', `KiCad link: the link did not answer within ${LINK_CONNECT_TIMEOUT_MS / 1000} s`)
          setRaw({ state: 'off', unsupported: [], error: 'KiCad link did not answer' })
        } else if (e instanceof LinkError && e.code === 2002) {
          log('warn', m)
          setRaw({ state: 'unsupported', kicadVersion: /KiCad (\d+(?:\.\d+)*)/.exec(m)?.[1], unsupported: [], error: m })
        } else {
          log('warn', `KiCad link: ${m}`)
          setRaw({ state: 'off', unsupported: [], error: m })
        }
      }
    }

    const toggle = (list: string[], id: string) => (list.includes(id) ? list.filter(x => x !== id) : [...list, id])

    return {
      engine: { status: client.state === 'ready' ? 'ready' : client.state === 'stopped' ? 'stopped' : 'starting' },
      project: null, geometry: {}, classes: [], classifying: false, buses: [],
      tab: 'board',
      layout: { leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 },
      view: {
        activeLayer: '', visible: {}, overlay: 'none', colormap: 'turbo', scale: 'percentile',
        dimUnselected: true, traceColour: 'layer', silk: true, tracesOverHeat: true, contour: true,
      },
      camera: null, fitZoom: null, zoomRequest: null, tool: 'select', selection: EMPTY_SELECTION, activeRail: 0, railResults: [],
      dc: { stale: false }, pdn: { stale: false }, probes: [], log: [], staleBanner: false, staleReason: 'edit', cursor: null, hint: '', link: { state: 'off', unsupported: [] }, crossProbe: true,
      refilling: false, stackupDiffers: false, notice: null, pdnPort: null,
      plugin: platform.kicad && platform.kicad.desktop !== false ? null : { desktop: false, installed: [] }, // the platform is known at once
      diskChange: false, opening: false, view3d: view3dFromWire(null), switchNote: [], switchCompare: {}, fullwave: FULLWAVE_INITIAL, planeModelDefaulted: [],

      openProject: path => opened('open project', openWith(async () => {
        const info = await call(() => client.call('project.open', { path }))
        return { board: info.board, boardPath: info.board_path, path: info.path ?? path, rails: info.rails, overrides: info.overrides, view3d: info.view3d ?? null, planeModelDefaulted: info.plane_model_defaulted, tree: info.tree, si: info.si, jumpers: info.jumpers }
      })),

      openBoard: path => opened('open board', openWith(async () => {
        const board = await call(() => client.call('board.open', { path }))
        return { board, boardPath: path, path: undefined, rails: [{ ...EMPTY_RAIL }], overrides: {}, view3d: null }
      })),

      reloadBoard: () => exclusive('reload', async () => { /* exclusive re-opens a board changed on disk first */ }),

      async saveProject(path) {
        const p = get().project
        if (!p) return
        // A project points at a board file, never at a snapshot: an unsaved KiCad board has no file to point at.
        if ((p.board.live && p.liveSourcePath === undefined) || SNAPSHOT_PATH.test(p.liveSourcePath ?? p.boardPath)) {
          log('error', 'Save the board in KiCad first: a project cannot point at an unsaved KiCad board')
          return
        }
        const target = path ?? p.path ?? await platform.saveFileDialog('project')
        if (!target) return
        try {
          const view3d = view3dToWire(get().view3d)
          const r = await call(() => client.call('project.save', {
            path: target, board: p.liveSourcePath ?? p.boardPath, rails: p.rails, overrides: p.overrides, ...(view3d ? { view3d } : {}), ...(p.tree ? { tree: p.tree } : {}), ...(p.si ? { si: p.si } : {}), ...jumpersOf(p),
          }))
          set(s => (s.project ? { project: { ...s.project, path: r.path, dirty: false } } : {}))
        } catch (e) { log('error', `save failed: ${msg(e)}`); throw e }
      },

      updateRail(i, patch) {
        const st = get(), old = st.project?.rails[i], v = st.view3d
        // a load step that was only the default (half the total current) follows the new currents: a step left behind
        // would relax the impedance target
        if (old && patch.sinks && !('load_step_a' in patch) && stepIsDefault(old)) patch = { ...patch, load_step_a: undefined }
        // the 3D view's rail, by the rails before this edit: the active one, or the one it names
        const sceneRail = v.rail === null ? st.activeRail : st.project?.rails.findIndex(r => r.net === v.rail)
        mutate(p => ({ ...p, rails: p.rails.map((r, k) => (k === i ? { ...r, ...patch } : r)) }))
        if (old) {
          const now = get().project!.rails[i]
          set(s => {
            const { [old.net]: _, ...rest } = s.switchCompare
            // a rail with both switches on has nothing left for the note to say
            const note = now.gnd_in_budget && now.computed_mount_l ? s.switchNote.filter(n => n !== old.net) : s.switchNote.map(n => (n === old.net ? now.net : n))
            return { switchCompare: rest, switchNote: note }
          })
        }
        if (old && i === sceneRail) {
          const now = get().project!.rails[i]
          const renamed = now.net !== old.net, reference = (now.ref_net ?? 'GND') !== (old.ref_net ?? 'GND')
          // the view names the rail by its net: a rename follows it (not a project edit of its own)
          if (renamed && v.rail !== null) set(s => ({ view3d: { ...s.view3d, rail: now.net } }))
          if (v.status !== 'idle' && (renamed || reference)) void get().loadScene() // another net is drawn
          else if (v.forJob) set(s => ({ view3d: { ...s.view3d, stale: true } })) // same copper, currents of the old settings: greyed
        }
        // R16, per rail (I8): the results computed for this rail's earlier inputs must not read as current
        if (i === get().activeRail) set(s => ({ dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, fullwave: staleFullwave(s.fullwave), staleBanner: true, staleReason: 'edit' }))
        else set(s => ({ railResults: s.railResults.map((e, k) => (k === i ? staleOf(e) : e)) }))
        const tree = get().project?.tree, net = get().project?.rails[i]?.net
        if (old && net && touchesDc(patch)) staleTree(tree) // off the tree too: its current is what the sign-off waits for
        // Return "all rails": the sum leaves stale rails out, so a rail's edit changes it
        if (get().view3d.returnMode === 'all' && get().view3d.scene) void get().loadGndCombined()
      },

      setActiveRail(i) {
        const st = get(), n = st.project?.rails.length ?? 0
        if (st.running || i === st.activeRail || i < 0 || i >= n) return
        const stash = [...st.railResults]
        stash[st.activeRail] = { dc: st.dc, pdn: st.pdn }
        show(i, stash[i] ?? FRESH, stash)
      },

      addRail() {
        const st = get(), p = st.project
        if (st.running || !p) return
        const ref = p.rails[st.activeRail]?.ref_net ?? 'GND'
        const used = new Set(p.rails.map(r => r.net))
        const net = st.classes.find(c => c.cls === 'power' && !used.has(c.net) && c.net !== ref)?.net ?? ''
        mutate(q => ({ ...q, rails: [...q.rails, { ...EMPTY_RAIL, net, ref_net: ref }] }))
        get().setActiveRail(p.rails.length)
      },

      railSetupOpen: false,
      setRailSetupOpen: open => set({ railSetupOpen: open }),

      async suggestRails(jumpers) {
        const p = get().project
        if (!p) return { rails: [], skipped: [] }
        return call(() => client.call('rails.suggest', { board_id: p.board.board_id, overrides: p.overrides, ...ncArg(p.board.board_id), ...jumpersOf(jumpers ? { jumpers } : p) }))
      },

      applyRails(list, jumpers) {
        if (get().running || !get().project || !list.length) return
        if (jumpers && !same(jumpers, get().project!.jumpers ?? {})) {
          mutate(q => ({ ...q, jumpers }))
          staleTree(get().project!.tree) // what hangs on the tree follows the jumpers
        }
        for (const r of list) {
          const rails = get().project!.rails, i = rails.findIndex(x => x.net === r.net)
          if (i < 0) {
            mutate(q => ({ ...q, rails: [...q.rails, { ...EMPTY_RAIL, ...r }] }))
            staleTree(get().project!.tree)
            continue
          }
          // the window has one current per load: a lowest current given in the Power tree window stays, up to the new one
          const low = new Map(rails[i].sinks.map(k => [k.ref, k.min_a]))
          get().updateRail(i, { ...r, sinks: r.sinks.map(k => {
            const m = low.get(k.ref)
            return m === undefined ? k : { ...k, min_a: Math.min(m, k.current_a) }
          }) })
        }
        for (let i = get().project!.rails.length - 1; i >= 0; i--) if (get().project!.rails[i].net === '') get().removeRail(i)
        get().setActiveRail(get().project!.rails.findIndex(r => r.net === list[0].net))
      },

      treeOpen: false,
      setTreeOpen: open => set({ treeOpen: open }),
      treeRun: { stale: false },

      async detectTree(supplyRef) {
        const p = get().project
        if (!p) return { tree: null, supplies: [], reasons: {}, questions: [], alternatives: [] }
        return call(() => client.call('tree.detect', {
          board_id: p.board.board_id, overrides: p.overrides, ...ncArg(p.board.board_id), ...jumpersOf(p), ...(supplyRef ? { supply_ref: supplyRef } : {}),
        }))
      },

      async checkTree(tree, rails) {
        const p = get().project
        if (!p) return { error: null, missing: [], idle: [], open: [], fingerprints: {}, changed: [] }
        return call(() => client.call('tree.check', {
          board_id: p.board.board_id, tree, rails: loadedRails(rails), overrides: p.overrides, ...ncArg(p.board.board_id), ...jumpersOf(p),
        }))
      },

      setTree(tree, sinks = {}) {
        const p = get().project
        if (get().running || !p) return
        p.rails.forEach((r, i) => { if (sinks[r.net] && !same(sinks[r.net], r.sinks)) get().updateRail(i, { sinks: sinks[r.net] }) })
        if (same(tree ?? null, p.tree ?? null)) return
        staleTree(p.tree)
        mutate(({ tree: _, ...q }) => (tree ? { ...q, tree } : q))
        staleTree(tree ?? undefined)
        if (!tree) set({ treeRun: { stale: false } })
      },

      runTree: () => exclusive('dc', async () => { await runTreeInner() }),

      siOpen: false,
      setSiOpen: open => set({ siOpen: open }),
      siRun: { stale: false },
      siColour: 'target',
      setSiColour: by => set({ siColour: by }),
      siPick: null,
      pickSi(net, at) {
        const r = get().siRun.result
        set({ siPick: net !== null && r ? pickPiece(r, net, at) : null })
      },

      async suggestSi() {
        const p = get().project
        if (!p) return { targets: [], groups: [], series: [], pairs: [], signals: [], references: [], netclasses: {} }
        return call(() => client.call('si.suggest', { board_id: p.board.board_id, overrides: p.overrides, ...ncArg(p.board.board_id) }))
      },

      setSi(si) {
        const p = get().project
        if (get().running || !p || same(si ?? null, p.si ?? null)) return
        mutate(({ si: _, ...q }) => (si ? { ...q, si } : q))
        if (si) staleSi()
        else set({ siRun: { stale: false }, siPick: null })
      },

      runSi: () => exclusive('si', async () => { await runSiInner() }),

      async cancelSi() {
        const id = get().siRun.jobId, c = client
        if (get().phase !== 'si' || !id) return
        try { await call(() => c.call('si.cancel', { job_id: id })) } catch (e) { log('warn', `cancel failed: ${msg(e)}`) }
      },

      async acceptBreak(net, layer, at, reason) {
        const st = get(), si = st.project?.si ?? EMPTY_SI, current = !st.siRun.stale
        if (st.running || !reason.trim()) return
        const near = (x: number, y: number) => Math.hypot(x - at[0], y - at[1]) < 0.01
        const found = st.siRun.result?.paths.flatMap((p) => p.breaks).find((b) => b.net === net && b.layer === layer && near(...b.at_mm))
        if (!found) return
        // one accepted before at this place, for a shorter break, is replaced
        const others = si.accepted.filter((a) => !(a.net === net && a.layer === layer && Math.hypot(a.x_mm - at[0], a.y_mm - at[1]) <= 0.5))
        st.setSi({ ...si, accepted: [...others, { net, layer, x_mm: at[0], y_mm: at[1], length_mm: found.length_mm, reason: reason.trim() }] })
        // the engine keeps the calculation: only the verdict is made again. A stale result needs a whole run, which is the user's to start
        if (current) await get().runSi()
      },

      exportSiReport: () => exclusive('report', async () => {
        const c = client
        if (!get().project?.si) return
        const path = await platform.saveFileDialog('report-html')
        if (!path) return
        const solved = () => { const r = get().siRun; return !!r.result && !!r.jobId && !r.stale }
        for (let attempt = 0; ; attempt++) {
          if (!solved() && !await runSiInner()) return
          set({ phase: 'report' })
          try {
            const out = await call(() => c.call('si.report', { job_id: get().siRun.jobId!, path, data: true }))
            log('info', `Signal integrity report written: ${out.path} · ${out.verdict}${out.data ? ` · data: ${out.data}` : ''}`)
            return
          } catch (e) {
            if (e instanceof EngineError && e.code === DC_EVICTED && attempt === 0) { set(s => ({ siRun: { ...s.siRun, jobId: undefined } })); continue }
            log('error', `report failed: ${msg(e)}`)
            return
          } finally { set({ phase: null }) }
        }
      }),

      removeRail(i) {
        const st = get(), p = st.project
        if (st.running || !p || p.rails.length <= 1 || i < 0 || i >= p.rails.length) return
        const stash = [...st.railResults]
        stash[st.activeRail] = { dc: st.dc, pdn: st.pdn }
        stash.splice(i, 1)
        mutate(q => ({ ...q, rails: q.rails.filter((_, k) => k !== i) }))
        if (i === st.activeRail) {
          const next = Math.min(i, p.rails.length - 2)
          show(next, stash[next] ?? FRESH, stash)
        } else {
          const active = i < st.activeRail ? st.activeRail - 1 : st.activeRail
          stash[active] = undefined
          set({ activeRail: active, railResults: stash })
        }
        staleTree(p.tree) // its loads no longer draw through the shared ground
      },

      async classify() {
        const p = get().project, my = epoch
        if (!p) return
        const seq = ++classifySeq
        try {
          const classes = await call(() => client.call('nets.classify', { board_id: p.board.board_id, overrides: p.overrides, ...ncArg(p.board.board_id) }))
          if (my === epoch && seq === classifySeq) set({ classes })
        } catch (e) { log('error', `classify failed: ${msg(e)}`) }
      },

      /** One mutation and one whole-board classify for any number of nets. Logs and rethrows a failure. */
      async overrideClasses(map) {
        if (Object.keys(map).length === 0) return
        mutate(p => ({ ...p, overrides: { ...p.overrides, ...map } }))
        staleSi() // a class decides which nets are planes
        const p = get().project, my = epoch
        if (!p) return
        const seq = ++classifySeq
        set({ classifying: true })
        try {
          const classes = await call(() => client.call('nets.classify', { board_id: p.board.board_id, overrides: p.overrides, ...ncArg(p.board.board_id) }))
          if (my === epoch && seq === classifySeq) set({ classes })
        } catch (e) {
          log('error', `classify failed: ${msg(e)}`)
          throw e
        } finally {
          if (my === epoch && seq === classifySeq) set({ classifying: false })
        }
      },

      async confirmClasses(nets) {
        const byNet = new Map(get().classes.map(c => [c.net, c.cls]))
        const map: Record<string, NetClass> = {}
        for (const n of nets) { const cls = byNet.get(n); if (cls) map[n] = cls }
        await get().overrideClasses(map)
      },

      overrideClass: (net, cls) => get().overrideClasses({ [net]: cls }),
      confirmClass: (net) => get().confirmClasses([net]),

      running: null,
      phase: null,
      runDc: () => exclusive('dc', async () => { await runDcInner() }),
      runPdn: () => exclusive('pdn', async () => { await runPdnInner() }),
      runAll: () => exclusive('all', async () => { await runDcInner(); await runPdnInner() }),
      pdnEffectiveness: f_hz => onPdnJob('effectiveness', id => client.call('pdn.effectiveness', { job_id: id, f_hz })),
      exportTouchstone: path => onPdnJob('the Touchstone export', id => client.call('pdn.touchstone', { job_id: id, path })),
      async saveTouchstone() {
        const r = get().pdn.result
        if (!r || !get().pdn.jobId || get().running) return
        const path = await platform.saveFileDialog('touchstone', r.ports?.length)
        if (!path) return
        try {
          const out = await get().exportTouchstone(path)
          log('info', `Touchstone written to ${out.path} (${out.ports.length} ports)`)
        } catch (e) {
          log('error', `Touchstone export failed: ${msg(e)}`)
          set({ notice: { title: 'Export Touchstone', text: msg(e) } })
        }
      },
      ...fw,

      markPlaneNoteShown() {
        if (!get().planeModelDefaulted.length) return
        const st = get()
        applyView3d({ extra: { ...st.view3d.extra, plane_note_shown: true } })
        set({ planeModelDefaulted: [] })
      },

      setPdnPort: ref => set({ pdnPort: ref }),

      setCursorF(f) {
        set({ cursorF: f })
        clearTimeout(planeTimer)
        planeTimer = setTimeout(async () => {
          const p = get().project, r = rail(), my = epoch, ri = get().activeRail
          if (!p || !r) return
          try {
            const w = await call(() => client.call('pdn.planemap', { board_id: p.board.board_id, rail: r, f_hz: f }))
            if (my !== epoch || get().cursorF !== f || get().activeRail !== ri) return // a map of another rail is never shown
            const { z_ohm, ...rest } = w
            set({ planemap: { ...rest, z: decodeF32(z_ohm, rest.nx * rest.ny) }, planemapError: undefined })
          } catch (e) { log('warn', `plane map: ${msg(e)}`); set({ planemap: undefined, planemapError: msg(e) }) }
        }, PLANE_MAP_DEBOUNCE_MS)
      },

      setTab: tab => set({ tab }),
      setLayout: layout => set({ layout }),
      setView: patch => set(s => ({ view: { ...s.view, ...patch } })),
      setCamera: camera => set({ camera }),
      setFitZoom: fitZoom => set({ fitZoom }),
      requestZoom: target => set(s => ({
        zoomRequest: { seq: (s.zoomRequest?.seq ?? 0) + 1, target },
        ...(target.kind === 'box' || target.kind === 'selection' || target.kind === 'center' ? { tab: get().tab === 'si' ? 'si' as const : 'board' as const } : {}),
      })),
      consumeZoom: seq => set(s => (s.zoomRequest?.seq === seq ? { zoomRequest: null } : {})),
      setTool: tool => set({ tool }),
      setCursor: cursor => set({ cursor }),
      setHint: hint => set({ hint }),

      select(kind, id, opts) {
        const key = kind === 'net' ? 'nets' : kind === 'part' ? 'parts' : kind === 'zone' ? 'zones' : 'vias'
        set(s => opts?.add
          ? { selection: { ...s.selection, [key]: toggle(s.selection[key], id), pick3d: null } }
          : { selection: { ...EMPTY_SELECTION, isolate: s.selection.isolate, [key]: [id], ...(opts?.part ? { parts: [opts.part] } : {}) } })
      },
      selectBus(name, opts) {
        const bus = get().buses.find(b => b.name === name)
        if (!bus) return
        set(s => ({
          selection: { ...s.selection, nets: opts?.add ? [...new Set([...s.selection.nets, ...bus.nets])] : [...bus.nets],
            ...(opts?.add ? {} : { parts: [], zones: [], vias: [], pick3d: null }) },
        }))
      },
      setIsolate: isolate => set(s => ({ selection: { ...s.selection, isolate } })),
      clearSelection: () => set({ selection: EMPTY_SELECTION }),
      select3d(p) {
        if (!p) { set({ selection: EMPTY_SELECTION }); return }
        set(s => {
          const sel: Selection = { ...EMPTY_SELECTION, isolate: s.selection.isolate, pick3d: p }
          if (p.kind === 'decap') sel.parts = [p.ref]
          else if (p.kind === 'sheet') sel.nets = [p.net]
          else {
            // a via the Board tab draws: only the via (as a 2D via pick); else (another board revision, a plated-hole
            // barrel, which is a pad there) its net, and for a barrel "pad U1.3" its part
            const i = boardViaIndex(s.geometry, s.project?.board.layers ?? Object.keys(s.geometry), p.at, p.net)
            if (i >= 0) sel.vias = [String(i)]
            else sel.nets = [p.net]
            const pad = /^pad (.+)\.[^.]+$/.exec(p.name)
            if (pad) sel.parts = [pad[1]]
          }
          return { selection: sel }
        })
      },

      addProbe(layer, x, y) {
        const id = ++probeId
        set(s => ({ probes: [...s.probes, { id, layer, x, y }] }))
        return id
      },
      removeProbe: id => set(s => ({ probes: s.probes.filter(p => p.id !== id) })),
      clearProbes: () => set({ probes: [] }),

      markBoardChanged: (cause = 'edit') => { if (cause === 'disk') setReopen(true); set(s => ({ ...allStale(s), staleReason: cause })) },

      /** Exclusive like the runs (T14 minor): nothing else runs while the report (and its DC re-run) is produced. */
      exportReport: kind => exclusive('report', async () => {
        const p = get().project, r = rail(), c = client
        if (!p || !r) return
        const path = await platform.saveFileDialog('report-html')
        if (!path) return
        if (!get().dc.result || !get().dc.jobId || get().dc.stale) {
          if (!await runDcInner()) return
        }
        let verdict: string | undefined, passedPdn = false, passedFw: string | undefined
        const doExport = async () => {
          set({ phase: 'report' })
          try {
            // the kept PDN job of the result on screen: the engine writes the report from it, nothing solved again; without
            // one (no PDN run, or a stale result) the engine runs the rail's PDN itself
            const pdn = get().pdn
            const pdn_job_id = pdn.result && pdn.jobId && !pdn.stale ? pdn.jobId : undefined
            passedPdn = pdn_job_id !== undefined
            // the full-wave check applied to that result signs off in the report as on screen (spec §7.3): its fw_job_id
            const fw_job_id = pdn_job_id ? appliedCheck(get())?.fullwave?.fw_job_id : undefined
            passedFw = fw_job_id
            // the project's class overrides: the report signs off only a rail whose net class is confirmed, as the app (R65)
            const out = await call(() => c.call('report.export', {
              board_id: p.board.board_id, rail: r, dc_job_id: get().dc.jobId!, ...(pdn_job_id ? { pdn_job_id } : {}), ...(fw_job_id ? { fw_job_id } : {}),
              path, overrides: get().project?.overrides ?? p.overrides,
            }))
            verdict = out.verdict === 'PASS' && out.warn_findings ? `PASS · ${out.warn_findings} warning${out.warn_findings === 1 ? '' : 's'}` : out.verdict
          } finally { set({ phase: null }) }
        }
        try {
          // 1004 quotes the evicted job's id (`job 'abc': result no longer available; run again`, DC and PDN alike): only that job is
          // run again, then the export retried. The engine checks the DC job first, so a second 1004 for the PDN job can follow;
          // at most three re-runs, and an id that is neither job is answered once by running both.
          let unnamed = false
          for (let attempt = 0; ; attempt++) {
            try { await doExport(); break } catch (e) {
              if (!(e instanceof EngineError && e.code === DC_EVICTED) || attempt >= 3) throw e
              // the full-wave check is no longer kept: it is no longer applied (on screen too), and the report is written
              // from the PDN job alone; the check is run again only when the person asks
              if (passedFw !== undefined && /fw_job_id '([^']*)'/.exec(e.message)?.[1] === passedFw) {
                fw.dropAppliedFullwave('the engine no longer keeps the check, run it again')
                log('info', 'the full-wave check was evicted by the engine: the report is written without it (run the check again to apply it)')
                continue
              }
              const id = /job '([^']*)'/.exec(e.message)?.[1]
              const isDc = id !== undefined && id === get().dc.jobId, isPdn = id !== undefined && id === get().pdn.jobId
              if (!isDc && !isPdn) { if (unnamed) throw e; unnamed = true }
              log('info', `${isDc ? 'DC' : isPdn ? 'PDN' : 'DC and PDN'} result was evicted by the engine; re-running it and retrying the export`)
              if ((isDc || !isPdn) && !await runDcInner()) return
              if ((isPdn || !isDc) && passedPdn) {
                if (!await runPdnInner()) return
                // the new PDN job has no check: the one applied is dropped with the old job (freshFullwave), as on screen
                if (passedFw !== undefined) {
                  log('info', 'the full-wave check applied to the PDN result no longer applies: the PDN analysis was run again, so the report is written without it (run the check again to apply it)')
                  passedFw = undefined
                }
              }
            }
          }
          log('info', `report written to ${path}${verdict ? `: ${verdict}` : ''}`)
          if (kind === 'pdf') await platform.printReport(path)
        } catch (e) {
          if (retired.has(c)) { log('info', 'Report export stopped by the engine restart'); return }
          log('error', `report export failed: ${msg(e)}`); throw e
        }
      }),

      async fetchEngineVersion() {
        const c = client
        set(s => (s.engine.status === 'stopped' ? {} : { engine: { ...s.engine, status: 'starting' } }))
        let late = false, timer: ReturnType<typeof setTimeout> | undefined
        const answer = call(() => c.call('engine.version', {})).then(({ version }) => {
          if (c !== client) return
          if (late) log('info', `engine answered late (engine.version ${version}): ready`)
          set({ engine: { status: 'ready', version } })
        }, e => {
          if (c !== client || late) return // after the timeout the client's own close reports a stop
          set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
          log('error', `engine did not answer engine.version: ${msg(e)}`)
        })
        const limit = new Promise<void>(res => {
          timer = setTimeout(() => {
            late = true
            if (c === client && get().engine.status === 'starting') {
              set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
              log('error', `engine did not answer engine.version within ${VERSION_TIMEOUT_MS / 1000} s: marked stopped until it answers`)
            }
            res()
          }, VERSION_TIMEOUT_MS)
        })
        await Promise.race([answer, limit])
        clearTimeout(timer)
      },

      setView3d(patch) {
        const wasAll = get().view3d.returnMode === 'all'
        if (applyView3d(patch) && get().project) void get().loadScene()
        else if (!wasAll && get().view3d.returnMode === 'all' && get().view3d.scene) void get().loadGndCombined()
      },

      openRegionIn3d(box) {
        applyView3d({ region: box })
        set({ tab: 'view3d' })
        void get().loadScene()
      },

      async loadScene() {
        const st = get(), p = st.project, v = st.view3d
        if (!p) return
        const my = ++sceneSeq, ep = epoch
        const idx = v.rail === null ? st.activeRail : p.rails.findIndex(r => r.net === v.rail)
        const r = p.rails[idx]
        if (!r?.net) {
          set(s => ({ view3d: { ...s.view3d, scene: null, status: 'error', error: v.rail === null ? 'No rail is set up: pick a rail net in Analysis setup' : `Rail ${v.rail} is not in the project`, errorCode: undefined } }))
          return
        }
        // The rail's kept DC job colours the scene, only when it was solved on this board's copper (a re-opened board has a
        // new board_id: the engine refuses the old job) and for the same net and reference (refused otherwise). A stale
        // result of this copper (a rail or board edit since) is still sent: its currents are drawn greyed (spec §4).
        const dc = idx === st.activeRail ? st.dc : st.railResults[idx]?.dc
        const job = dc?.result && dc.jobId && dc.forGeometry === st.geometry && dc.forRail?.net === r.net && dc.forRail.ref_net === r.ref_net
          ? dc.jobId : undefined
        const forRail = r, staleCurrents = !!job && !!dc?.stale
        set(s => ({ view3d: { ...s.view3d, status: 'loading', error: undefined, errorCode: undefined } }))
        const fetch = (dcJob: string | undefined) => call(() => client.view3dScene({
          board_id: p.board.board_id, rail: r, ...(v.region ? { region_mm: v.region } : {}), ...(dcJob ? { dc_job_id: dcJob } : {}),
        }))
        // a board changed on disk and not re-opened yet: the engine still holds the old copper
        const ready = (scene: Scene3D, forJob: string | undefined, extra: Partial<View3dState> = {}) => {
          set(s => ({ view3d: { ...s.view3d, scene, status: 'ready', stale: reopenNeeded || (!!forJob && staleCurrents), forJob, forRail, ...extra } }))
          if (get().view3d.returnMode === 'all') void get().loadGndCombined()
        }
        const failed = (e: unknown) => {
          log('warn', `3D view: ${msg(e)}`)
          set(s => ({ view3d: { ...s.view3d, scene: null, status: 'error', error: msg(e), errorCode: e instanceof EngineError ? e.code : undefined, forJob: undefined, forRail } }))
        }
        try {
          mark3d('request')
          const scene = await fetch(job)
          if (my !== sceneSeq || ep !== epoch) return
          mark3d('payload', { bytes: scene.bytes })
          ready(scene, job)
        } catch (e) {
          if (my !== sceneSeq || ep !== epoch) return
          if (!(job && e instanceof EngineError && e.code === DC_EVICTED)) { failed(e); return }
          // the DC job was evicted: the geometry still shows, uncoloured, and the tab asks for a new run (code 1004 kept)
          log('info', `3D view: the DC result of ${r.net} was evicted by the engine: run DC again to colour the scene`)
          try {
            const scene = await fetch(undefined)
            if (my !== sceneSeq || ep !== epoch) return
            ready(scene, undefined, { error: `The DC result of ${r.net} was evicted by the engine: run DC again to see current`, errorCode: DC_EVICTED })
          } catch (e2) {
            if (my !== sceneSeq || ep !== epoch) return
            failed(e2)
          }
        }
      },

      async loadGndCombined() {
        const st = get(), p = st.project
        if (!p) return
        // every rail's DC job solved on this copper (the engine names the ones it leaves out, and why)
        // stale ones (a rail edit since) are left out and named: the sum shows current results only (spec §6.2)
        const jobs: string[] = [], staleRails: string[] = []
        p.rails.forEach((r, i) => {
          const dc = i === st.activeRail ? st.dc : st.railResults[i]?.dc
          if (!(dc?.result && dc.jobId && dc.forGeometry === st.geometry)) return
          if (dc.stale) staleRails.push(r.net)
          else jobs.push(dc.jobId)
        })
        const key = jobs.join(',')
        const sameStale = (a: string[] | undefined) => !!a && a.join('\n') === staleRails.join('\n')
        if (!jobs.length) {
          combinedSeq++
          const error = staleRails.length ? 'every DC result is stale: re-run DC' : 'no DC result to combine: run DC'
          set(s => ({ view3d: { ...s.view3d, combined: null, combinedJobs: undefined, combinedError: error, combinedStale: staleRails } }))
          return
        }
        if (st.view3d.combinedJobs === key && st.view3d.combined) {
          if (!sameStale(st.view3d.combinedStale)) set(s => ({ view3d: { ...s.view3d, combinedStale: staleRails } }))
          return
        }
        const ep = epoch, my = ++combinedSeq
        try {
          const combined = await call(() => client.gndCombined(p.board.board_id, jobs))
          if (ep !== epoch || my !== combinedSeq) return
          set(s => ({ view3d: { ...s.view3d, combined, combinedJobs: key, combinedError: undefined, combinedStale: staleRails } }))
        } catch (e) {
          if (ep !== epoch || my !== combinedSeq) return
          log('warn', `3D view: the combined GND return could not be loaded: ${msg(e)}`)
          set(s => ({ view3d: { ...s.view3d, combined: null, combinedJobs: undefined, combinedError: msg(e), combinedStale: staleRails } }))
        }
      },

      dismissSwitchNote() {
        const st = get(), nets = st.switchNote
        if (!nets.length) return
        const prev = st.view3d.extra.notes_dismissed
        const kept = Array.isArray(prev) ? prev.filter((x): x is string => typeof x === 'string') : []
        applyView3d({ extra: { ...st.view3d.extra, notes_dismissed: [...new Set([...kept, ...nets])] } })
        set({ switchNote: [] })
      },

      compareSwitches: i => exclusive('compare', async () => {
        const st = get(), p = st.project, r = p?.rails[i], my = epoch, gen = compareGen, c = client
        if (!p || !r?.net) return
        const out: SwitchCompare = {}
        set({ phase: 'compare' })
        log('info', `Comparing the rail switches · ${r.net}`)
        const fail = (what: string, e: unknown) => { log('error', `${what} failed: ${msg(e)}`); return { error: msg(e) } }
        if (!r.gnd_in_budget) {
          try {
            // the engine's own per-load totals: a DC job with the GND return in the budget, transient so that it takes
            // neither a kept-result slot nor the rail's kept return (the rail's own results stay served)
            const { job_id } = await call(() => c.call('dc.run', { board_id: p.board.board_id, rail: { ...r, gnd_in_budget: true }, transient: true }))
            const w = await call(() => c.call('dc.result', { job_id }))
            const drop = worstLoad(w.load_drops), total = worstLoad(w.load_total_v ?? {})
            out.dc = !w.load_total_v ? { error: `GND return not solved${w.return_error ? `: ${w.return_error}` : ''}` }
              : drop && total ? { railOnlyV: drop.v, railOnlyLoad: drop.load, withReturnV: total.v, withReturnLoad: total.load }
                : { error: 'no load drops in the result' }
          } catch (e) { out.dc = fail('compare DC', e) }
        }
        if (!r.computed_mount_l && my === epoch) {
          try {
            // the rail's own PDN result is the flat one when it is current and of these settings
            const own = i === get().activeRail ? get().pdn : get().railResults[i]?.pdn
            const flat = own?.result && !own.stale && same(own.forRail, r) ? own.result
              : await call(() => c.call('pdn.run', { board_id: p.board.board_id, rail: r }))
            const computed = await call(() => c.call('pdn.run', { board_id: p.board.board_id, rail: { ...r, computed_mount_l: true } }))
            const flatOhm = zPeak(flat), computedOhm = zPeak(computed)
            out.pdn = flatOhm !== null && computedOhm !== null ? { flatOhm, computedOhm }
              : { error: `no sweep frequency at or below f_max (${eng((flatOhm === null ? flat : computed).f_max, 'Hz')})` }
          } catch (e) { out.pdn = fail('compare PDN', e) }
        }
        if (my !== epoch) return
        set({ phase: null })
        // the rail edited or the board changed meanwhile: the numbers are of what was, and are not shown
        if (gen !== compareGen || !same(get().project?.rails[i], r)) { log('info', `Switch comparison of ${r.net} dropped: the rail or the board changed meanwhile`); return }
        set(s => ({ switchCompare: { ...s.switchCompare, [r.net]: out } }))
      }),

      async saveImage(png, name) {
        if (!platform.savePng) { log('warn', 'Saving images is not available on this platform'); return }
        try {
          const path = await platform.savePng(png, name)
          if (path) log('info', `3D view image saved: ${path}`)
        } catch (e) {
          log('error', `3D view image not saved: ${msg(e)}`)
        }
      },

      logLine: log,
      linkConnect,
      setCrossProbe: on => { cpCancel(); set({ crossProbe: on }) },
      selectInKicad: selectIn,
      async selectTopVias() {
        if (!kicadReady()) return
        const { dc, geometry } = get()
        const vias = topVias(dc.result && dc.forGeometry === geometry ? dc.result.vias : []) // never the vias of a result drawn for other geometry
        if (vias.length === 0) { log('info', 'No vias with a KiCad item to select in the DC result'); return }
        await selectIn(vias.map(v => v.uuid))
      },
      async refillZones() {
        const c = kicadReady(), st = get()
        if (!c || refillBusy || st.running || st.opening || opens > 0) return
        refillBusy = true; set({ refilling: true })
        const gen = liveGen
        let ok = false
        try { await c.refill(); ok = true } catch (e) {
          if (gen !== liveGen) { /* dropped by a restart or a new link: nothing to report */ }
          else if (e instanceof LinkError && e.code === -2) log('warn', `Refill zones in KiCad: the KiCad link did not answer within ${REFILL_TIMEOUT_MS / 1000} s`)
          else if (e instanceof LinkError && e.code === 2006) log('warn', 'Refill zones in KiCad did not finish within 60 s: KiCad may still be filling')
          else log('error', `Refill zones in KiCad failed: ${msg(e)}`)
        } finally { if (gen === liveGen) { refillBusy = false; set({ refilling: false }) } }
        if (!ok || gen !== liveGen) return
        if (get().project?.board.board_id.startsWith('live-')) {
          log('info', 'Zones refilled in KiCad: solving the live board again')
          const now = get()
          const why = !linkClient || (now.link.state !== 'linked' && now.link.state !== 'other-board') ? 'KiCad is no longer linked'
            : solvingLive || now.running || now.opening || opens > 0 ? 'another run or open is in progress' : null
          if (why) log('info', `Solve live board skipped: ${why}`)
          else await get().solveLive()
        }
        else log('info', 'Zones refilled in KiCad: save the board in KiCad to update the file')
      },
      async placeMarkers() {
        const c = kicadReady()
        if (!c) return
        const { dc, geometry } = get(), pdn = signoffPdn(get())
        // never the findings of a result drawn for other geometry: their positions are not on this board
        const findings = (x: DcState | PdnState) => (x.result && x.forGeometry === geometry ? x.result.findings : [])
        const markers = markersOf([...findings(dc), ...findings(pdn)])
        if (markers.length === 0) { log('info', 'No findings with a board position to mark in KiCad'); return }
        try {
          const r = await c.placeMarkers(markers)
          log('info', `Placed ${r.placed} marker${r.placed === 1 ? '' : 's'} in KiCad (User.Comments)`)
        } catch (e) {
          log('error', `Place markers in KiCad failed: ${msg(e)}`)
          if (e instanceof LinkError && e.code === 2005) set({ notice: { title: 'Place markers in KiCad', text: e.message } })
        }
      },
      async clearMarkers() {
        const c = kicadReady()
        if (!c) return
        try { const r = await c.clearMarkers(); log('info', `Removed ${r.removed} marker item${r.removed === 1 ? '' : 's'} from KiCad`) }
        catch (e) { log('error', `Clear markers in KiCad failed: ${msg(e)}`) }
      },
      kicadPanel: false,
      setKicadPanel: on => set({ kicadPanel: on }),
      kicadWhole: false,
      setKicadWhole(on) {
        if (get().kicadWhole === on) return
        set({ kicadWhole: on })
        if (get().kicadMap.layer !== null) void get().clearKicadMap() // it belongs to what was shown before
      },
      kicadMap: { layer: null, note: null },
      async runInKicad() {
        if (get().running || !linkClient) return
        const whole = get().kicadWhole
        if (whole && !get().project?.tree) return
        await get().clearKicadMap()
        await get().solveLive(whole ? 'tree' : 'rail')
        remember(whole ? ALL : rail()?.net)
        await keepRailsBesideBoard()
        await get().showKicadMap()
      },
      runHistory: {},
      keepRun: (of, on) => set(s => ({ runHistory: keep(s.runHistory, of, on) })),
      fixRun: { busy: false },
      fixTarget() {
        const s = get(), whole = s.kicadWhole, d = whole ? treeDc(s) : s.dc
        if (!d?.result || d.stale || d.live?.stale || d.forGeometry !== s.geometry || (whole && s.treeRun.stale) || (!whole && d.result.tree)) return undefined
        return whole ? s.treeRun.jobId : d.jobId
      },
      suggestFixes: () => advise('fixRun', 'fix', get().fixTarget(), 'The fixes were not worked out'),
      capRun: { busy: false },
      capTarget() {
        const { kicadWhole, pdn: z, geometry } = get()
        if (kicadWhole || !z.result || pdnModel(z.result) !== '2d' || z.stale || z.live?.stale || z.forGeometry !== geometry) return undefined
        return z.jobId
      },
      checkCaps: () => advise('capRun', 'cap', get().capTarget(), 'The capacitors were not checked'),
      async showCap(id) {
        const s = get()
        if (s.capRun.forJob === s.capTarget() && s.capRun.result?.fixes.some(x => x.id === id)) await s.showKicadMap(PLANE_Z, id)
      },
      async showFix(id) {
        const s = get(), f = s.fixRun.result?.fixes.find(x => x.id === id)
        if (!f || s.fixRun.forJob !== s.fixTarget()) return
        await s.showKicadMap(mapId(s.kicadWhole ? 'tree' : f.net === rail()?.net ? 'current' : 'return', f.layers[0]), id)
      },
      tracePick: null,
      traceOn: false,
      setTraceOn(on) {
        if (get().traceOn === on) return
        set({ traceOn: on })
        const { tracePick, traceRun } = get()
        if (on && tracePick && !same(traceRun.pick, tracePick)) void get().checkTrace()
      },
      traceRun: { busy: false },
      async checkTrace() {
        const pick = get().tracePick ?? get().traceRun.pick, seq = ++traceSeq, last = () => seq === traceSeq
        if (!pick) return
        if (get().kicadMap.layer === TRACE_MAP) await get().clearKicadMap() // it belongs to the trace before
        if (!last()) return
        if (get().running && !reading) { set({ traceRun: { busy: false, pick, error: 'A run is in progress. Calculate this trace when it is done.' } }); return }
        set({ traceRun: { busy: true, pick } })
        let off: (() => void) | undefined
        try {
          if (!await freshBoard()) throw new Error('KiCad\u2019s board could not be read')
          const p = get().project, my = epoch, c = client, mine = () => last() && my === epoch
          if (!last() || !p) return
          let id: string | undefined
          off = c.onNotify('si.progress', pr => { if (mine() && pr.job_id === id) set(s => ({ traceRun: { ...s.traceRun, progress: pr } })) })
          const live = liveOf(p), geometry = get().geometry
          id = (await call(() => c.call('si.trace', { board_id: p.board.board_id, ...pick, ...(p.si ? { si: p.si } : {}), overrides: p.overrides, ...ncArg(p.board.board_id) }))).job_id
          const result = await call(() => c.call('si.trace_result', { job_id: id! }))
          if (!mine()) return
          // the board can have changed in KiCad while it was calculated
          const now = live && (liveStaleFlag || get().link.state !== 'linked') ? { ...live, stale: true } : live
          set({ traceRun: { busy: false, pick, result, live: now, forGeometry: geometry, forSi: p.si, forOverrides: p.overrides, jobId: id } })
          void noise('crosstalk'); void noise('emission')
        } catch (e) {
          if (last()) set({ traceRun: { busy: false, pick, error: msg(e) } })
        } finally {
          off?.()
          if (last() && get().traceRun.busy) set({ traceRun: { busy: false, pick, error: 'The board was opened again meanwhile. Calculate the trace again.' } })
        }
      },
      noiseInputs: {},
      async setNoiseInputs(patch) {
        const net = get().traceRun.result?.net
        if (!net) return
        set(s => ({ noiseInputs: { ...s.noiseInputs, [net]: { ...s.noiseInputs[net], ...patch } } }))
        await Promise.all([
          ...('neighbour_rise_ps' in patch ? [noise('crosstalk')] : []),
          ...('swing_v' in patch || 'rise_ps' in patch || 'freq_mhz' in patch ? [noise('emission')] : []),
        ])
      },
      showTrace: (at) => drawTrace(at),
      showNeighbour: (k) => drawTrace(undefined, k),
      async showKicadMap(layer, fix) {
        const c = kicadReady(), st = get(), { dc, pdn, geometry, project: p, treeRun } = st
        const closest = [...(treeRun.result?.layers ?? [])].sort((a, b) => b.max_share - a.max_share)[0]
        const l = layer ?? (st.kicadWhole ? closest && mapId('tree', closest.layer) : dc.result && mapLayers(dc.result)[0])
        if (l === undefined) return
        const z = l === PLANE_Z, tree = !z && ofTree(l), source = (s: AppState) => (z ? s.pdn : tree ? treeDc(s) : s.dc), x = source(st)
        if (!c || !p || !x?.result || !x.live || x.forGeometry !== geometry) return
        if (x.stale || x.live.stale || (tree && treeRun.stale)) { set({ kicadMap: { layer: null, note: MAP_STALE } }); return }
        const m = mapOf(l), job = tree ? treeRun.jobId : dc.jobId
        const seq = ++mapSeq
        const f_hz = z ? get().cursorF ?? worstF(pdn.result!) : undefined
        try {
          const whole = z ? kicadPlaneMapOf(await call(() => client.call('pdn.planemap', { board_id: p.board.board_id, rail: rail()!, f_hz: f_hz! })), x.live.sha256)
            : m.kind === 'drop' ? kicadMapOf(dc.result!, l, x.live.sha256)
              : kicadLayerMapOf(await call(() => client.call('dc.layer_map', { job_id: job!, layer: m.layer, kind: isShare(l) ? 'current' : 'rise', of: m.kind === 'return' ? 'return' : 'rail' })),
                currentFindings(tree ? treeFindings(st) : dc.result!.findings), x.live.sha256)
          if (seq !== mapSeq) return
          const sketch = fix === undefined ? undefined : [...(get().fixRun.result?.fixes ?? []), ...(get().capRun.result?.fixes ?? [])].find(x => x.id === fix)
          const near = whole && sketch ? closeUp(whole, sketch.at_mm) : null
          const map = near && sketch ? { ...near, rings_mm: [], outlines_mm: fixOutlines(sketch, z ? sketch.layers[0] : m.layer), zoom: true } : whole
          if (!map) { set(s => ({ kicadMap: { ...s.kicadMap, note: 'There is no copper to draw a map on.' } })); return }
          const { shown } = await c.showMap(map)
          if (seq !== mapSeq) return
          if (!shown) { markLiveStale(); await get().clearKicadMap(MAP_STALE); return }
          set({ kicadMap: { layer: l, note: null, top: m.kind === 'drop' && !z ? map.top / 1000 : map.top, ...(z ? { f_hz } : {}), ...(sketch ? { fix } : {}) } })
          // an edit or another rail while it was drawn: this map is not the shown result's any more
          const now = source(get())
          if (now?.result !== x.result || now?.stale || now?.live?.stale) await get().clearKicadMap(MAP_STALE)
        } catch (e) {
          log('error', `The map was not drawn in KiCad: ${msg(e)}`)
          if (seq === mapSeq) set(s => ({ kicadMap: { ...s.kicadMap, note: `The map was not drawn in KiCad: ${msg(e)}` } }))
        }
      },
      async clearKicadMap(note) {
        const c = linkClient
        mapSeq++
        if (!c || get().link.state !== 'linked') { set({ kicadMap: { layer: null, note: note ?? null } }); return }
        try {
          await c.clearMap()
          set({ kicadMap: { layer: null, note: note ?? null } })
        } catch (e) {
          log('error', `The map was not removed from KiCad: ${msg(e)}`)
          set(s => ({ kicadMap: { ...s.kicadMap, note: `The map is still in KiCad: ${msg(e)}` } }))
        }
      },
      dismissNotice: () => set({ notice: null }),
      refreshPlugin: () => (platform.kicad ? refreshPlugin() : Promise.resolve(void set({ plugin: { desktop: false, installed: [] } }))),
      async removePlugin() {
        const k = platform.kicad
        if (!k || get().plugin?.installed?.length === 0) return
        try {
          const r = await k.removePlugin()
          log('info', r.removed.length ? `Removed KiCad plugin: ${r.removed.join(', ')}` : 'KiCad plugin: nothing to remove')
        } catch (e) { log('error', `Remove KiCad plugin failed: ${msg(e)}`) }
        await refreshPlugin()
      },
      async solveLive(what = 'rail') {
        const kicad = platform.kicad, c = linkClient, st = get()
        if (!kicad || !c || solvingLive || refillBusy || st.running || st.opening || opens > 0) return
        if (st.link.state !== 'linked' && st.link.state !== 'other-board') return
        solvingLive = true
        const gen = liveGen
        set({ running: 'live' }) // Run all, Export and Solve live are unavailable until the live board is open
        try {
          // KiCad's board as a live board of the open board keeps the rails, overrides and edits (as on a re-open)
          const sameBoard = () => {
            const kp = raw.board?.path ?? null, cur = get().project
            return !!cur && (kp !== null
              ? samePath(cur.boardPath, kp) || (cur.liveSourcePath !== undefined && samePath(cur.liveSourcePath, kp))
              : cur.board.live && cur.liveSourcePath === undefined)
          }
          // Another board replaces the open one, so unsaved changes are asked about first (before the snapshot, so it is not
          // older than the dialog); Cancel (or a failed Save) changes nothing. The same board keeps its edits: nothing to ask.
          let asked = false
          const ask = async () => { asked = true; return closeGuard ? await closeGuard() : !get().project?.dirty }
          if (!sameBoard() && !await ask()) return
          let snap: Awaited<ReturnType<LinkClient['snapshot']>>
          try {
            const dir = await kicad.snapshotDir(get().project?.path ?? null)
            snap = await c.snapshot(dir)
            if (gen !== liveGen) return // an engine restart or a new link dropped this Solve live meanwhile
            const same = sameBoard()
            if (!same && !asked && !await ask()) return // KiCad's board changed while the snapshot was taken
            const source = raw.board?.path ?? undefined
            if (same) await reopenBoard(true, true, { path: snap.path, liveSourcePath: source })
            else {
              await openWith(async () => {
                const board = await call(() => client.call('board.open', { path: snap.path, live: true }))
                return { board, boardPath: snap.path, path: undefined, rails: [{ ...EMPTY_RAIL }], overrides: {}, view3d: null, liveSourcePath: source }
              })
              set({ running: 'live' }) // the open reset the run state
            }
          } catch (e) {
            if (gen !== liveGen) return
            if (e instanceof LinkError && e.code === -2) log('warn', `Solve live board: the KiCad link did not answer within ${SNAPSHOT_TIMEOUT_MS / 1000} s`)
            else log('error', `Solve live board failed: ${msg(e)}`)
            return
          }
          const p = get().project
          if (!p || p.boardPath !== snap.path) return // overtaken by another open
          if (what === 'board') { log('info', `Read live board ${snap.sha256.slice(0, 12)}`); return }
          log('info', `Solving live board ${snap.sha256.slice(0, 12)} (snapshot ${snap.path})`)
          if (what === 'tree') { set({ running: null, phase: null }); await get().runTree(); return }
          if (!rail()?.net) { log('info', 'Live board open: choose the rail net, then Run all'); return }
          set({ running: null, phase: null })
          await get().runAll()
        } finally {
          if (gen === liveGen) {
            solvingLive = false
            if (get().running === 'live') set({ running: null, phase: null })
          }
        }
      },

      async linkDisconnect() {
        // Invalidate first: a connect still in flight must not end `linked`, and a start still pending stops its own process.
        const c = linkClient
        linkSeq++
        kicadClasses.clear()
        for (const f of linkOff) f()
        linkOff = []
        linkClient = null; linkSocket = null
        setRaw({ state: 'off', unsupported: [] })
        if (c) {
          let t: ReturnType<typeof setTimeout> | undefined
          await Promise.race([c.disconnect(), new Promise(r => { t = setTimeout(r, 2000) })]).catch(() => { /* the link is going away */ })
          clearTimeout(t)
          try { c.close() } catch (e) { log('warn', `closing the link failed: ${msg(e)}`) }
        }
        void platform.kicad?.stopLink?.().catch(() => {})
      },
      setCloseGuard(g) { closeGuard = g },
      async handoff(socket) {
        // The hand-off listener and the start-up take can deliver one hand-off twice: the same socket as a link that is
        // connecting changes nothing. Linked to it already skips the connect but still opens KiCad's board (the user may press
        // "Open in CopperEM" again after opening another board). Off, lost, unsupported or another socket start or replace the link.
        if (linkSocket === socket && raw.state === 'connecting') return
        if (!(linkSocket === socket && raw.state === 'linked')) await linkConnect(socket) // linked to it already: only the open step runs
        const kb = raw.state === 'linked' ? raw.board : undefined
        if (!kb) return
        if (kb.path === null) { log('info', 'KiCad board is not saved yet: use Solve live board'); return }
        if (get().kicadPanel) await get().clearKicadMap() // a map left by an earlier window
        if (!otherBoard() && get().project) return
        // Unsaved changes are asked about first; Cancel (or a failed Save) keeps this board, and so does having no way to ask.
        if (!(closeGuard ? await closeGuard() : !get().project?.dirty)) return
        try { if (get().kicadPanel) { await openBesideBoard(kb.path); return } } catch { return }
        try { await get().openBoard(kb.path) } catch { /* openBoard logged it; the link says another board is open */ }
      },
      async restartEngine(newClient) {
        // R15: swap the client and re-open the board, keeping every unsaved in-memory edit.
        // R43: the old client is closed first (its listeners dropped, its transport released), so nothing is orphaned
        // and its closing is not reported as the engine stopping (restart() has closed it already, before create: I16).
        if (newClient !== client) retire()
        client = newClient
        subscribeClose()
        if (!get().project) { set({ engine: { status: 'ready' } }); return }
        // The flag is cleared before the re-open: a change that lands while the new engine parses is not lost (it sets the
        // flag again). A failure restores it, as refreshFromDisk does.
        const changed = reopenNeeded
        setReopen(false)
        try {
          await reopenBoard(changed, false)
          set({ engine: { status: 'ready' } }) // a new process: its version is asked for by fetchEngineVersion
        } catch (e) {
          setReopen(reopenNeeded || changed)
          set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
          log('error', `engine restart failed: ${msg(e)}`)
          throw e
        }
      },

      restart(create) {
        if (restarting) return restarting
        // started on a microtask so `restarting` is set before `create` runs (the old engine may close inside it)
        const run = Promise.resolve().then(async () => {
          try {
            // I16: the old client is closed before the new engine is created (the shell's engine_restart ends the old
            // process), so its exit can never be taken for a stop. I6: a run in progress rejects and R12 clears its result.
            if (get().running) log('info', 'Stopping the run in progress and restarting the engine')
            dropLiveWork()
            retire()
            let c: EngineClient
            try { c = await create() } catch (e) {
              set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
              log('error', `engine restart failed: ${msg(e)}`)
              throw e
            }
            await get().restartEngine(c)
            await get().fetchEngineVersion()
          } finally { restarting = null }
        })
        restarting = run
        return run
      },
    }
  })
  let mapTimer: ReturnType<typeof setTimeout> | undefined
  store.subscribe((s, prev) => {
    if (s.project !== prev.project) republishLink()
    crossProbeHook(s, prev)
    liveHook(s, prev)
    // a map never outlives the result it shows: an edit, a changed board or another rail takes it off the layout
    const id = s.kicadMap.layer, z = id === PLANE_Z
    if (id === TRACE_MAP) {
      if (s.traceRun !== prev.traceRun || s.geometry !== prev.geometry || s.project !== prev.project) { if (!s.traceRun.result || traceStale(s)) void s.clearKicadMap(TRACE_STALE) }
      syncHook(s, prev)
      return
    }
    const of = (x: AppState) => (z ? x.pdn : id !== null && ofTree(id) ? treeDc(x) : x.dc)
    const now = of(s), was = of(prev)
    if (id !== null && now !== was && (now?.result !== was?.result || now?.stale || now?.live?.stale)) {
      void s.clearKicadMap(now?.stale || now?.live?.stale ? MAP_STALE : undefined)
    } else if (z && s.kicadPanel && s.cursorF !== prev.cursorF) { // the impedance map follows the plot's cursor once it rests
      clearTimeout(mapTimer)
      mapTimer = setTimeout(() => { const g = store.getState(); if (g.kicadMap.layer === PLANE_Z && g.cursorF !== g.kicadMap.f_hz) void g.showKicadMap(PLANE_Z) }, MAP_REST_MS)
    }
    syncHook(s, prev)
  })
  return store
}
