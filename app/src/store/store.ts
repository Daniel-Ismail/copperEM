import { createStore, type StoreApi } from 'zustand/vanilla'
import { EngineError, type EngineClient } from '../engine/rpc'
import { decodeF32 } from '../engine/decode'
import type {
  BoardInfo, ClassifiedNet, DcProgress, DcResultWire, LayerGeometry, LiveProvenance, LogLine, NetClass,
  PdnResult, PlaneMapWire, Rail, Warning,
} from '../engine/types'
import { eng } from '../format'
import type { Platform } from '../platform/platform'
import type { Box, Camera } from '../board/camera'
import { groupBuses, type Bus } from '../nets/buses'
import { LinkClient, LinkError, REFILL_TIMEOUT_MS, SNAPSHOT_TIMEOUT_MS } from '../link/client'
import { samePath } from '../link/paths'
import type { LinkSlice, LinkSelectionNote } from '../link/types'
import { markersOf, topVias } from '../link/kicadItems'
import { emptyRequest, emptySelection, fromKicad, indexFor, sameSelection, toKicad } from '../link/crossprobe'

export type Tab = 'classification' | 'board' | 'pdn'
export type Tool = 'select' | 'probe' | 'measure'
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
}
export type DcResult = Omit<DcResultWire, 'drop_mv' | 'j_a_per_mm'> & { drop: Float32Array[]; j: Float32Array[] }
export type PlaneMap = Omit<PlaneMapWire, 'z_ohm'> & { z: Float32Array }
export interface Probe { id: number; layer: string; x: number; y: number }
/** `vias` holds board-geometry via indices as strings (R29): the position in `LayerGeometry.vias` of the first layer that lists them. */
export interface Selection { nets: string[]; parts: string[]; zones: string[]; vias: string[]; isolate: boolean }
/** `center`: the world point (x, y) mm in the middle of the view area, which is `widthMm` wide (finding focus). */
export type ZoomTarget =
  | { kind: 'box'; box: Box } | { kind: 'center'; x: number; y: number; widthMm: number }
  | { kind: 'fit' } | { kind: 'in' } | { kind: 'out' } | { kind: 'selection' }
export interface DcState {
  jobId?: string; progress?: DcProgress; result?: DcResult; error?: string; stale: boolean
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
  result?: PdnResult; error?: string; stale: boolean; /** wall time of the pdn.run call (ms) */ durationMs?: number
  /** The rail settings the result was solved with. */
  forRail?: Rail
  /** The `geometry` object the result was solved on: its findings' positions belong to that board. */
  forGeometry?: Record<string, LayerGeometry>
  live?: LiveProvenance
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
  /**
   * Solve live board: snapshot KiCad's open board through the link, open the snapshot as a live board and run all for the
   * active rail. Any failure logs one error line and leaves the open board and its results as they were.
   */
  solveLive(): Promise<void>
  /** The run, export or reload in progress, if any; a run, export or reload asked for meanwhile does nothing. */
  running: null | 'dc' | 'pdn' | 'all' | 'report' | 'reload' | 'live'
  /** The step executing inside `running`: the DC solve, the PDN sweep or writing the report. */
  phase: null | 'dc' | 'pdn' | 'report'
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
  /** Append a line to the solver log (for callers outside the store, such as a failed engine start). */
  logLine(level: LogLine['level'], text: string): void
}

export type AppStore = StoreApi<AppState>

/** The board caption: `LIVE` marks a board read from KiCad's open board (a snapshot of it). */
export function liveCaption(p: Pick<ProjectState, 'board' | 'boardPath' | 'liveSourcePath'>): string {
  const base = (x: string) => x.split(/[\\/]/).pop() ?? x
  return p.board.live ? `${p.liveSourcePath ? base(p.liveSourcePath) : 'KiCad board (not saved)'} · LIVE` : base(p.boardPath)
}

const EMPTY_SELECTION: Selection = { nets: [], parts: [], zones: [], vias: [], isolate: false }
const EMPTY_RAIL: Rail = { net: '', voltage: 0, source: { ref: '' }, sinks: [] }
const PLANE_MAP_DEBOUNCE_MS = 120
const DC_EVICTED = 1004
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
    const allStale = (s: AppState) => ({
      dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, railResults: s.railResults.map(staleOf), staleBanner: true,
    })
    const liveStale = <T extends { live?: LiveProvenance }>(x: T): T => (x.live && !x.live.stale ? { ...x, live: { ...x.live, stale: true } } : x)
    /** `a` (every result stale) with the live provenance of every result stale too: none of them was solved on the board now open. */
    const liveAllStale = (s: AppState, a: ReturnType<typeof allStale>) => ({
      ...a, dc: liveStale(a.dc), pdn: liveStale(a.pdn), railResults: a.railResults.map(e => e && { dc: liveStale(e.dc), pdn: liveStale(e.pdn) }),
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
      set({
        geometry: {}, classes: [], classifying: false, buses: [], selection: EMPTY_SELECTION, probes: [], camera: null, activeRail: 0, railResults: [],
        running: null, phase: null, dc: { stale: false }, pdn: { stale: false }, planemap: undefined, planemapError: undefined, cursorF: undefined, staleBanner: false, staleReason: 'edit',
        cursor: null, stackupDiffers: false,
      })
    }

    interface Opened { board: BoardInfo; boardPath: string; path: string | undefined; rails: Rail[]; overrides: Record<string, NetClass>; liveSourcePath?: string }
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
          project: { path: o.path, boardPath: o.boardPath, board: o.board, rails: o.rails, overrides: o.overrides, dirty: false, ...(o.liveSourcePath !== undefined ? { liveSourcePath: o.liveSourcePath } : {}) },
          geometry, classes, buses: groupBuses(o.board.nets),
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
      if (to) { epoch++; setReopen(false); stopWatching() }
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
            ...(changed ? { zones: [], vias: [] } : {}),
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
      set(s => ({
        phase: 'dc',
        dc: { stale: s.dc.stale, jobId: undefined, progress: undefined, result: s.dc.result, forGeometry: s.dc.forGeometry, error: undefined, durationMs: s.dc.durationMs, live: s.dc.live },
      }))
      log('info', `DC solve started · ${r.net}`)
      const t0 = performance.now()
      let off: (() => void) | undefined
      try {
        off = c.onNotify('dc.progress', pr => {
          const id = get().dc.jobId
          if (my === epoch && (id === undefined || pr.job_id === id)) {
            set(s => ({ dc: { ...s.dc, progress: pr } }))
            log('info', `DC step ${pr.step}/${pr.steps} · h ${fmtMm(pr.h * 1e3)} mm`)
          }
        })
        const { job_id } = await call(() => c.call('dc.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        set(s => ({ dc: { ...s.dc, jobId: job_id } }))
        const w = await call(() => c.call('dc.result', { job_id }))
        if (my !== epoch) return false
        const n = w.grid.nx * w.grid.ny
        const result: DcResult = {
          ...w, drop: w.drop_mv.map(b => decodeF32(b, n)), j: w.j_a_per_mm.map(b => decodeF32(b, n)),
        }
        const durationMs = Math.round(performance.now() - t0)
        set(s => ({ dc: { ...s.dc, result, forGeometry: s.geometry, forRail: r, stale: false, error: undefined, durationMs, live: liveOf(p) } }))
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `DC solve ${w.converged ? 'converged' : 'did not converge'} in ${durationMs} ms · max drop ${eng(w.max_drop_v, 'V')}`)
        logWarnings('DC', w.warnings)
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
      set(s => ({ phase: 'pdn', pdn: { stale: s.pdn.stale, result: s.pdn.result, durationMs: s.pdn.durationMs, forGeometry: s.pdn.forGeometry, live: s.pdn.live } }))
      log('info', `PDN sweep started · ${r.net}`)
      const t0 = performance.now()
      try {
        const result = await call(() => c.call('pdn.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0)
        set(s => ({ pdn: { result, stale: false, durationMs, forRail: r, forGeometry: s.geometry, live: liveOf(p) } }))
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
    const allResults = (s: AppState) => [s.dc, s.pdn, ...s.railResults.flatMap(e => (e ? [e.dc, e.pdn] : []))]
    const unstaleLive = (s: AppState) => allResults(s).flatMap(x => (x.live && !x.live.stale ? [x.live] : []))
    /** The live results worth polling for: not stale for any reason (an edit or the board file makes them STALE, which is final too). */
    const currentLive = (s: AppState) => allResults(s).flatMap(x => (x.live && !x.live.stale && !x.stale ? [x.live] : []))
    /** Every live result is stale until the next Solve live board: it was not solved on KiCad's board as it is now. */
    const markLiveStale = () => {
      liveStaleFlag = true
      if (unstaleLive(get()).length === 0) return
      set(s => ({ dc: liveStale(s.dc), pdn: liveStale(s.pdn), railResults: s.railResults.map(e => e && { dc: liveStale(e.dc), pdn: liveStale(e.pdn) }) }))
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
      if (s.link !== prev.link || s.dc !== prev.dc || s.pdn !== prev.pdn || s.railResults !== prev.railResults) syncHash()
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
      if (linkClient !== c || !cpActive() || !n.items.length) return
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
      refilling: false, stackupDiffers: false, notice: null,
      plugin: platform.kicad && platform.kicad.desktop !== false ? null : { desktop: false, installed: [] }, // the platform is known at once
      diskChange: false, opening: false,

      openProject: path => opened('open project', openWith(async () => {
        const info = await call(() => client.call('project.open', { path }))
        return { board: info.board, boardPath: info.board_path, path: info.path ?? path, rails: info.rails, overrides: info.overrides }
      })),

      openBoard: path => opened('open board', openWith(async () => {
        const board = await call(() => client.call('board.open', { path }))
        return { board, boardPath: path, path: undefined, rails: [{ ...EMPTY_RAIL }], overrides: {} }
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
          const r = await call(() => client.call('project.save', {
            path: target, board: p.liveSourcePath ?? p.boardPath, rails: p.rails, overrides: p.overrides,
          }))
          set(s => (s.project ? { project: { ...s.project, path: r.path, dirty: false } } : {}))
        } catch (e) { log('error', `save failed: ${msg(e)}`); throw e }
      },

      updateRail(i, patch) {
        mutate(p => ({ ...p, rails: p.rails.map((r, k) => (k === i ? { ...r, ...patch } : r)) }))
        // R16, per rail (I8): the results computed for this rail's earlier inputs must not read as current
        if (i === get().activeRail) set(s => ({ dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, staleBanner: true, staleReason: 'edit' }))
        else set(s => ({ railResults: s.railResults.map((e, k) => (k === i ? staleOf(e) : e)) }))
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
        mutate(q => ({ ...q, rails: [...q.rails, { net, ref_net: ref, voltage: 0, source: { ref: '' }, sinks: [] }] }))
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
          ? { selection: { ...s.selection, [key]: toggle(s.selection[key], id) } }
          : { selection: { ...EMPTY_SELECTION, isolate: s.selection.isolate, [key]: [id] } })
      },
      selectBus(name, opts) {
        const bus = get().buses.find(b => b.name === name)
        if (!bus) return
        set(s => ({
          selection: { ...s.selection, nets: opts?.add ? [...new Set([...s.selection.nets, ...bus.nets])] : [...bus.nets],
            ...(opts?.add ? {} : { parts: [], zones: [], vias: [] }) },
        }))
      },
      setIsolate: isolate => set(s => ({ selection: { ...s.selection, isolate } })),
      clearSelection: () => set({ selection: EMPTY_SELECTION }),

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
        const { dc, pdn, geometry } = get()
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
      async solveLive() {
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
                return { board, boardPath: snap.path, path: undefined, rails: [{ ...EMPTY_RAIL }], overrides: {}, liveSourcePath: source }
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
          log('info', `Solving live board ${snap.sha256.slice(0, 12)} (snapshot ${snap.path})`)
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
        if (!otherBoard() && get().project) return
        // Unsaved changes are asked about first; Cancel (or a failed Save) keeps this board, and so does having no way to ask.
        if (!(closeGuard ? await closeGuard() : !get().project?.dirty)) return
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
  store.subscribe((s, prev) => {
    if (s.project !== prev.project) republishLink()
    crossProbeHook(s, prev)
    liveHook(s, prev)
    syncHook(s, prev)
  })
  return store
}
