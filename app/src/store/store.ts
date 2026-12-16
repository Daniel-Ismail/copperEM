import { createStore, type StoreApi } from 'zustand/vanilla'
import { EngineError, type EngineClient } from '../engine/rpc'
import { decodeDcResult, decodeF32, type DcResult, type GndCombined, type Scene3D } from '../engine/decode'
import type {
  BoardInfo, ClassifiedNet, DcProgress, LayerGeometry, LogLine, NetClass,
  PdnResult, PlaneMapWire, Rail, View3dWire, Warning,
} from '../engine/types'
import { eng } from '../format'
import type { Platform } from '../platform/platform'
import type { Box, Camera } from '../board/camera'
import { groupBuses, type Bus } from '../nets/buses'
import { mark3d } from '../view3d/perf'

export type { DcResult, Scene3D }
export type Tab = 'classification' | 'board' | 'pdn' | 'view3d'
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
}
export type PlaneMap = Omit<PlaneMapWire, 'z_ohm'> & { z: Float32Array }
export interface Probe { id: number; layer: string; x: number; y: number }
/** `vias` holds board-geometry via indices as strings (R29): the position in `LayerGeometry.vias` of the first layer that lists them. */
export interface Selection {
  nets: string[]; parts: string[]; zones: string[]; vias: string[]; isolate: boolean
  /** what was double-clicked in the 3D view (`select3d`): the right panel shows its 3D details; any other selection drops it */
  pick3d?: Pick3d | null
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
}
export interface PdnState {
  result?: PdnResult; error?: string; stale: boolean; /** wall time of the pdn.run call (ms) */ durationMs?: number
  /** The rail settings the result was solved with. */
  forRail?: Rail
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

export interface AppState {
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
  /** The results of the other rails, by rail index (the active rail's entry is unused: its results are `dc` / `pdn`). */
  railResults: (RailResults | undefined)[]
  planemap?: PlaneMap
  /** The engine's message when the last `pdn.planemap` call failed (e.g. `no plane pair for VDD/GND`); cleared by the next success. */
  planemapError?: string
  cursorF?: number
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
  /** Removes rail `i` and its results; the last rail stays. Not while a run is in progress. */
  removeRail(i: number): void
  classify(): Promise<void>
  overrideClass(net: string, cls: NetClass): Promise<void>
  confirmClass(net: string): Promise<void>
  overrideClasses(map: Record<string, NetClass>): Promise<void>
  confirmClasses(nets: string[]): Promise<void>
  runDc(): Promise<void>
  runPdn(): Promise<void>
  runAll(): Promise<void>
  /** The run, export or reload in progress, if any; a run, export or reload asked for meanwhile does nothing. */
  running: null | 'dc' | 'pdn' | 'all' | 'report' | 'reload' | 'compare'
  /** The step executing inside `running`: the DC solve, the PDN sweep, writing the report or the switches' comparison. */
  phase: null | 'dc' | 'pdn' | 'report' | 'compare'
  /**
   * Ask the engine for its version: ready with the version. Without an answer in 60 s (a one-file engine unpacks itself
   * on a cold start) the engine is marked stopped and the wait ends; a late answer still makes it ready (I12).
   */
  fetchEngineVersion(): Promise<void>
  setCursorF(f: number): void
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
  select(kind: 'net' | 'part' | 'zone' | 'via', id: string, opts?: { add?: boolean }): void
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

export type AppStore = StoreApi<AppState>

const EMPTY_SELECTION: Selection = { nets: [], parts: [], zones: [], vias: [], isolate: false }
/** A rail created in the app: both new switches on (a loaded project without them keeps them off). */
const EMPTY_RAIL: Rail = { net: '', voltage: 0, source: { ref: '' }, sinks: [], gnd_in_budget: true, computed_mount_l: true }
const PLANE_MAP_DEBOUNCE_MS = 120
const DC_EVICTED = 1004
const VERSION_TIMEOUT_MS = 60_000
const LOG_MAX = 2000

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

  const store = createStore<AppState>((set, get) => {
    const log = (level: LogLine['level'], text: string, severity?: Warning['severity']) =>
      set(s => ({ log: [...s.log.slice(-(LOG_MAX - 1)), { t: Date.now(), level, text, ...(severity ? { severity } : {}) }] }))
    const logWarnings = (what: string, ws: Warning[]) => {
      for (const w of ws) log(w.severity === 'info' ? 'info' : 'warn', `${what}: ${w.text}`, w.severity)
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
        const classes = await call(() => client.call('nets.classify', { board_id: board.board_id, overrides }))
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
      dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, railResults: s.railResults.map(staleOf), staleBanner: true,
      view3d: { ...s.view3d, stale: true }, switchCompare: {},
    })
    /** Shows rail `i` with `results` as its own; the plane map and cursor frequency belonged to the rail shown before. */
    const show = (i: number, results: RailResults, stash: (RailResults | undefined)[]) => {
      clearTimeout(planeTimer)
      stash[i] = undefined
      set(s => ({
        activeRail: i, railResults: stash, dc: results.dc, pdn: results.pdn,
        staleBanner: results.dc.stale || results.pdn.stale,
        planemap: undefined, planemapError: undefined, cursorF: undefined,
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
      clearTimeout(planeTimer)
      set({
        geometry: {}, classes: [], classifying: false, buses: [], selection: EMPTY_SELECTION, probes: [], camera: null, activeRail: 0, railResults: [],
        running: null, phase: null, dc: { stale: false }, pdn: { stale: false }, planemap: undefined, planemapError: undefined, cursorF: undefined, staleBanner: false, staleReason: 'edit',
        cursor: null, switchCompare: {},
      })
    }

    interface Opened {
      board: BoardInfo; boardPath: string; path: string | undefined; rails: Rail[]; overrides: Record<string, NetClass>
      view3d: View3dWire | null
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
          project: { path: o.path, boardPath: o.boardPath, board: o.board, rails: o.rails, overrides: o.overrides, dirty: false },
          geometry, classes, buses: groupBuses(o.board.nets), view3d: view3dFromWire(o.view3d),
          switchNote: o.path === undefined ? [] : switchNoteRails(o.rails, o.view3d),
          view: {
            ...s.view,
            activeLayer: planeLayer(o.board.layers, geometry, o.rails[0]?.net ?? ''),
            visible: Object.fromEntries(o.board.layers.map(l => [l, true])),
          },
        }))
        watchBoard(o.boardPath)
        closeBoard(replaced)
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
    const reopenBoard = (changed: boolean, closeReplaced = true): Promise<void> => whileOpening(async () => {
      const p = get().project, my = epoch
      if (!p) return
      const board = await call(() => client.call('board.open', { path: p.boardPath }))
      const { geometry, classes } = await fetchBoard(board, get().project?.overrides ?? p.overrides)
      if (my !== epoch) return
      set(s => {
        const nets = new Set(board.nets), parts = new Set(board.footprints.map(f => f.ref)), layers = new Set(board.layers)
        const view = !changed ? s.view : {
          ...s.view,
          activeLayer: layers.has(s.view.activeLayer) ? s.view.activeLayer : planeLayer(board.layers, geometry, s.project?.rails[s.activeRail]?.net ?? ''),
          visible: Object.fromEntries(board.layers.map(l => [l, s.view.visible[l] ?? true])),
        }
        return {
          project: s.project ? { ...s.project, board } : s.project,
          geometry, classes, buses: groupBuses(board.nets), view,
          selection: {
            ...s.selection,
            nets: s.selection.nets.filter(n => nets.has(n)),
            parts: s.selection.parts.filter(r => parts.has(r)),
            ...(changed ? { zones: [], vias: [], pick3d: null } : {}),
          },
          probes: changed ? s.probes.filter(pr => layers.has(pr.layer)) : s.probes,
          ...allStale(s),
        }
      })
      if (closeReplaced && p.board.board_id !== board.board_id) closeBoard(p.board.board_id)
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

    const runDcInner = async (): Promise<boolean> => {
      const st = get(), p = st.project, r = rail(), my = epoch, c = client
      if (!p || !r) return false
      set(s => ({
        phase: 'dc',
        dc: { stale: s.dc.stale, jobId: undefined, progress: undefined, returnProgress: undefined, result: s.dc.result, forGeometry: s.dc.forGeometry, error: undefined, durationMs: s.dc.durationMs },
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
        set(s => ({ dc: { ...s.dc, result, forGeometry: s.geometry, forRail: r, stale: false, error: undefined, durationMs } }))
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

    const runPdnInner = async (): Promise<boolean> => {
      const p = get().project, r = rail(), my = epoch, c = client
      if (!p || !r) return false
      set(s => ({ phase: 'pdn', pdn: { stale: s.pdn.stale, result: s.pdn.result, durationMs: s.pdn.durationMs } }))
      log('info', `PDN sweep started · ${r.net}`)
      const t0 = performance.now()
      try {
        const result = await call(() => c.call('pdn.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0)
        set({ pdn: { result, stale: false, durationMs, forRail: r } })
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `PDN sweep done in ${durationMs} ms · ${result.f.length} points to ${eng(result.f_max, 'Hz')}`)
        logWarnings('PDN', result.warnings)
        return true
      } catch (e) {
        if (my === epoch) {
          const error = runFailed(c, 'PDN run', e)
          set({ pdn: { stale: get().pdn.stale, result: undefined, error } })
        }
        return false
      } finally {
        if (my === epoch) set({ phase: null })
      }
    }

    const exclusive = async (kind: NonNullable<AppState['running']>, f: () => Promise<void>) => {
      if (get().running) return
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
      dc: { stale: false }, pdn: { stale: false }, probes: [], log: [], staleBanner: false, staleReason: 'edit', cursor: null, hint: '',
      diskChange: false, opening: false, view3d: view3dFromWire(null), switchNote: [], switchCompare: {},

      openProject: path => opened('open project', openWith(async () => {
        const info = await call(() => client.call('project.open', { path }))
        return { board: info.board, boardPath: info.board_path, path: info.path ?? path, rails: info.rails, overrides: info.overrides, view3d: info.view3d ?? null }
      })),

      openBoard: path => opened('open board', openWith(async () => {
        const board = await call(() => client.call('board.open', { path }))
        return { board, boardPath: path, path: undefined, rails: [{ ...EMPTY_RAIL }], overrides: {}, view3d: null }
      })),

      reloadBoard: () => exclusive('reload', async () => { /* exclusive re-opens a board changed on disk first */ }),

      async saveProject(path) {
        const p = get().project
        if (!p) return
        const target = path ?? p.path ?? await platform.saveFileDialog('project')
        if (!target) return
        try {
          const view3d = view3dToWire(get().view3d)
          const r = await call(() => client.call('project.save', {
            path: target, board: p.boardPath, rails: p.rails, overrides: p.overrides, ...(view3d ? { view3d } : {}),
          }))
          set(s => (s.project ? { project: { ...s.project, path: r.path, dirty: false } } : {}))
        } catch (e) { log('error', `save failed: ${msg(e)}`); throw e }
      },

      updateRail(i, patch) {
        const st = get(), old = st.project?.rails[i], v = st.view3d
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
        if (i === get().activeRail) set(s => ({ dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, staleBanner: true, staleReason: 'edit' }))
        else set(s => ({ railResults: s.railResults.map((e, k) => (k === i ? staleOf(e) : e)) }))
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
      },

      async classify() {
        const p = get().project, my = epoch
        if (!p) return
        try {
          const classes = await call(() => client.call('nets.classify', { board_id: p.board.board_id, overrides: p.overrides }))
          if (my === epoch) set({ classes })
        } catch (e) { log('error', `classify failed: ${msg(e)}`) }
      },

      /** One mutation and one whole-board classify for any number of nets. Logs and rethrows a failure. */
      async overrideClasses(map) {
        if (Object.keys(map).length === 0) return
        mutate(p => ({ ...p, overrides: { ...p.overrides, ...map } }))
        const p = get().project, my = epoch
        if (!p) return
        set({ classifying: true })
        try {
          const classes = await call(() => client.call('nets.classify', { board_id: p.board.board_id, overrides: p.overrides }))
          if (my === epoch) set({ classes })
        } catch (e) {
          log('error', `classify failed: ${msg(e)}`)
          throw e
        } finally {
          if (my === epoch) set({ classifying: false })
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
        ...(target.kind === 'box' || target.kind === 'selection' || target.kind === 'center' ? { tab: 'board' as const } : {}),
      })),
      consumeZoom: seq => set(s => (s.zoomRequest?.seq === seq ? { zoomRequest: null } : {})),
      setTool: tool => set({ tool }),
      setCursor: cursor => set({ cursor }),
      setHint: hint => set({ hint }),

      select(kind, id, opts) {
        const key = kind === 'net' ? 'nets' : kind === 'part' ? 'parts' : kind === 'zone' ? 'zones' : 'vias'
        set(s => opts?.add
          ? { selection: { ...s.selection, [key]: toggle(s.selection[key], id), pick3d: null } }
          : { selection: { ...EMPTY_SELECTION, isolate: s.selection.isolate, [key]: [id] } })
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
        let verdict: string | undefined
        const doExport = async () => {
          set({ phase: 'report' })
          try {
            // the project's class overrides: the report signs off only a rail whose net class is confirmed, as the app (R65)
            const out = await call(() => c.call('report.export', { board_id: p.board.board_id, rail: r, dc_job_id: get().dc.jobId!, path, overrides: get().project?.overrides ?? p.overrides }))
            verdict = out.verdict === 'PASS' && out.warn_findings ? `PASS · ${out.warn_findings} warning${out.warn_findings === 1 ? '' : 's'}` : out.verdict
          } finally { set({ phase: null }) }
        }
        try {
          try { await doExport() } catch (e) {
            if (!(e instanceof EngineError && e.code === DC_EVICTED)) throw e
            log('info', 'DC result was evicted by the engine; re-running DC and retrying the export')
            if (!await runDcInner()) return
            await doExport()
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
  return store
}
