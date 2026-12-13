import { createStore, type StoreApi } from 'zustand/vanilla'
import { EngineError, type EngineClient } from '../engine/rpc'
import { decodeF32 } from '../engine/decode'
import type {
  BoardInfo, ClassifiedNet, DcProgress, DcResultWire, LayerGeometry, LogLine, NetClass,
  PdnResult, PlaneMapWire, Rail, Warning,
} from '../engine/types'
import { eng } from '../format'
import type { Platform } from '../platform/platform'
import type { Box, Camera } from '../board/camera'
import { groupBuses, type Bus } from '../nets/buses'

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
}
export interface PdnState { result?: PdnResult; error?: string; stale: boolean; /** wall time of the pdn.run call (ms) */ durationMs?: number }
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
  activeRail: number
  dc: DcState
  pdn: PdnState
  planemap?: PlaneMap
  /** The engine's message when the last `pdn.planemap` call failed (e.g. `no plane pair for VDD/GND`); cleared by the next success. */
  planemapError?: string
  cursorF?: number
  probes: Probe[]
  log: LogLine[]
  staleBanner: boolean
  /** What made the results stale, for the banner text: the board file changed on disk, or an in-app edit. */
  staleReason: 'edit' | 'disk'
  cursor: Cursor | null
  hint: string

  openProject(path: string): Promise<void>
  openBoard(path: string): Promise<void>
  saveProject(path?: string): Promise<void>
  updateRail(i: number, patch: Partial<Rail>): void
  classify(): Promise<void>
  overrideClass(net: string, cls: NetClass): Promise<void>
  confirmClass(net: string): Promise<void>
  overrideClasses(map: Record<string, NetClass>): Promise<void>
  confirmClasses(nets: string[]): Promise<void>
  runDc(): Promise<void>
  runPdn(): Promise<void>
  runAll(): Promise<void>
  /** The run or export in progress, if any; a run or export action called meanwhile does nothing. */
  running: null | 'dc' | 'pdn' | 'all' | 'report'
  /** The step executing inside `running`: the DC solve, the PDN sweep or writing the report. */
  phase: null | 'dc' | 'pdn' | 'report'
  /** Ask the engine for its version (15 s timeout): ready with the version, or stopped. Once per client. */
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

const EMPTY_SELECTION: Selection = { nets: [], parts: [], zones: [], vias: [], isolate: false }
const EMPTY_RAIL: Rail = { net: '', voltage: 0, source: { ref: '' }, sinks: [] }
const PLANE_MAP_DEBOUNCE_MS = 120
const DC_EVICTED = 1004
const VERSION_TIMEOUT_MS = 15_000
const LOG_MAX = 2000

/** `0.1` -> `0.10`, `0.155` -> `0.155`, `1` -> `1.00`: cell sizes in mm. */
export function fmtMm(v: number): string {
  return v.toFixed(3).replace(/0$/, '')
}

/** True when the stale banner has something to say: a DC or PDN result exists and is stale (Task 8 minor). */
export function staleResultShown(s: Pick<AppState, 'staleBanner' | 'dc' | 'pdn'>): boolean {
  return s.staleBanner && ((s.dc.result !== undefined && s.dc.stale) || (s.pdn.result !== undefined && s.pdn.stale))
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

  const store = createStore<AppState>((set, get) => {
    const log = (level: LogLine['level'], text: string, severity?: Warning['severity']) =>
      set(s => ({ log: [...s.log.slice(-(LOG_MAX - 1)), { t: Date.now(), level, text, ...(severity ? { severity } : {}) }] }))
    const logWarnings = (what: string, ws: Warning[]) => {
      for (const w of ws) log(w.severity === 'info' ? 'info' : 'warn', `${what}: ${w.text}`, w.severity)
    }

    /** Every engine call goes through here so a closed engine always flips the status. */
    const call = async <T>(f: () => Promise<T>): Promise<T> => {
      try { return await f() } catch (e) {
        if (e instanceof EngineError && e.code === -1) set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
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
      reopenNeeded = false
      epoch++
      clearTimeout(planeTimer)
      set({
        geometry: {}, classes: [], classifying: false, buses: [], selection: EMPTY_SELECTION, probes: [], camera: null, activeRail: 0,
        running: null, phase: null, dc: { stale: false }, pdn: { stale: false }, planemap: undefined, planemapError: undefined, cursorF: undefined, staleBanner: false, staleReason: 'edit',
        cursor: null,
      })
    }

    const load = async (board: BoardInfo, boardPath: string, path: string | undefined, rails: Rail[],
      overrides: Record<string, NetClass>, my: number) => {
      const geoms = await Promise.all(board.layers.map(l => call(() => client.call('board.geometry', { board_id: board.board_id, layer: l }))))
      const classes = await call(() => client.call('nets.classify', { board_id: board.board_id, overrides }))
      if (my !== epoch) return
      const geometry: Record<string, LayerGeometry> = {}
      board.layers.forEach((l, i) => { geometry[l] = geoms[i] })
      set(s => ({
        project: { path, boardPath, board, rails, overrides, dirty: false },
        geometry, classes, buses: groupBuses(board.nets),
        view: {
          ...s.view,
          activeLayer: planeLayer(board.layers, geometry, rails[0]?.net ?? ''),
          visible: Object.fromEntries(board.layers.map(l => [l, true])),
        },
      }))
      watchBoard(boardPath)
    }

    /**
     * Re-opens the open project's board in the engine (`board.open` + geometry + classify) and swaps the result in, keeping
     * rails, class overrides, unsaved edits and the camera. Board ids belong to an engine process and the engine caches
     * parsed boards by id, so this is how a restarted engine, or a board file changed on disk, gets current copper.
     * Selection and probes naming things the board no longer has are dropped; with `changed` (the file's content differs)
     * so are zone and via selections (positional ids) and the layer state follows the new layer list. Every result is
     * marked stale: none of them was solved on this copper.
     */
    const reopenBoard = async (changed: boolean): Promise<void> => {
      const p = get().project, my = epoch
      if (!p) return
      const board = await call(() => client.call('board.open', { path: p.boardPath }))
      const geoms = await Promise.all(board.layers.map(l => call(() => client.call('board.geometry', { board_id: board.board_id, layer: l }))))
      const classes = await call(() => client.call('nets.classify', { board_id: board.board_id, overrides: get().project?.overrides ?? p.overrides }))
      if (my !== epoch) return
      const geometry: Record<string, LayerGeometry> = {}
      board.layers.forEach((l, i) => { geometry[l] = geoms[i] })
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
            ...(changed ? { zones: [], vias: [] } : {}),
          },
          probes: changed ? s.probes.filter(pr => layers.has(pr.layer)) : s.probes,
          dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, staleBanner: true,
        }
      })
    }

    /** Before any run or export: a board changed on disk is re-opened first, so nothing is solved on the cached old copper. */
    const refreshFromDisk = async (): Promise<boolean> => {
      if (!reopenNeeded) return true
      reopenNeeded = false // a change that lands while this runs sets it again and is not lost
      try {
        log('info', 'Board file changed on disk: re-opening it')
        await reopenBoard(true)
        return true
      } catch (e) {
        reopenNeeded = true
        log('error', `cannot re-open the changed board: ${msg(e)}`)
        return false
      }
    }

    const opened = (what: string, p: Promise<void>) =>
      p.catch(e => { log('error', `${what}: ${msg(e)}`); throw e })

    const runDcInner = async (): Promise<boolean> => {
      const st = get(), p = st.project, r = rail(), my = epoch
      if (!p || !r) return false
      set(s => ({
        phase: 'dc',
        dc: { stale: s.dc.stale, jobId: undefined, progress: undefined, result: s.dc.result, forGeometry: s.dc.forGeometry, error: undefined, durationMs: s.dc.durationMs },
      }))
      log('info', `DC solve started · ${r.net}`)
      const t0 = performance.now()
      let off: (() => void) | undefined
      try {
        off = client.onNotify('dc.progress', pr => {
          const id = get().dc.jobId
          if (my === epoch && (id === undefined || pr.job_id === id)) {
            set(s => ({ dc: { ...s.dc, progress: pr } }))
            log('info', `DC step ${pr.step}/${pr.steps} · h ${fmtMm(pr.h * 1e3)} mm`)
          }
        })
        const { job_id } = await call(() => client.call('dc.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        set(s => ({ dc: { ...s.dc, jobId: job_id } }))
        const w = await call(() => client.call('dc.result', { job_id }))
        if (my !== epoch) return false
        const n = w.grid.nx * w.grid.ny
        const result: DcResult = {
          ...w, drop: w.drop_mv.map(b => decodeF32(b, n)), j: w.j_a_per_mm.map(b => decodeF32(b, n)),
        }
        const durationMs = Math.round(performance.now() - t0)
        set(s => ({ dc: { ...s.dc, result, forGeometry: s.geometry, stale: false, error: undefined, durationMs } }))
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `DC solve ${w.converged ? 'converged' : 'did not converge'} in ${durationMs} ms · max drop ${eng(w.max_drop_v, 'V')}`)
        logWarnings('DC', w.warnings)
        return true
      } catch (e) {
        if (my === epoch) {
          set(s => ({ dc: { stale: s.dc.stale, jobId: s.dc.jobId, result: undefined, error: msg(e) } }))
          log('error', `DC run failed: ${msg(e)}`)
        }
        return false
      } finally {
        off?.()
        if (my === epoch) set({ phase: null })
      }
    }

    const runPdnInner = async (): Promise<boolean> => {
      const p = get().project, r = rail(), my = epoch
      if (!p || !r) return false
      set(s => ({ phase: 'pdn', pdn: { stale: s.pdn.stale, result: s.pdn.result, durationMs: s.pdn.durationMs } }))
      log('info', `PDN sweep started · ${r.net}`)
      const t0 = performance.now()
      try {
        const result = await call(() => client.call('pdn.run', { board_id: p.board.board_id, rail: r }))
        if (my !== epoch) return false
        const durationMs = Math.round(performance.now() - t0)
        set({ pdn: { result, stale: false, durationMs } })
        set(s => ({ staleBanner: s.staleBanner && (s.dc.stale || s.pdn.stale) }))
        log('info', `PDN sweep done in ${durationMs} ms · ${result.f.length} points to ${eng(result.f_max, 'Hz')}`)
        logWarnings('PDN', result.warnings)
        return true
      } catch (e) {
        if (my === epoch) {
          set({ pdn: { stale: get().pdn.stale, result: undefined, error: msg(e) } })
          log('error', `PDN run failed: ${msg(e)}`)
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
      camera: null, fitZoom: null, zoomRequest: null, tool: 'select', selection: EMPTY_SELECTION, activeRail: 0,
      dc: { stale: false }, pdn: { stale: false }, probes: [], log: [], staleBanner: false, staleReason: 'edit', cursor: null, hint: '',

      openProject: path => opened('open project', (async () => {
        resetForOpen(); const my = epoch
        const info = await call(() => client.call('project.open', { path }))
        await load(info.board, info.board_path, info.path ?? path, info.rails, info.overrides, my)
      })()),

      openBoard: path => opened('open board', (async () => {
        resetForOpen(); const my = epoch
        const board = await call(() => client.call('board.open', { path }))
        await load(board, path, undefined, [{ ...EMPTY_RAIL }], {}, my)
      })()),

      async saveProject(path) {
        const p = get().project
        if (!p) return
        const target = path ?? p.path ?? await platform.saveFileDialog('project')
        if (!target) return
        try {
          const r = await call(() => client.call('project.save', {
            path: target, board: p.boardPath, rails: p.rails, overrides: p.overrides,
          }))
          set(s => (s.project ? { project: { ...s.project, path: r.path, dirty: false } } : {}))
        } catch (e) { log('error', `save failed: ${msg(e)}`); throw e }
      },

      updateRail(i, patch) {
        mutate(p => ({ ...p, rails: p.rails.map((r, k) => (k === i ? { ...r, ...patch } : r)) }))
        get().markBoardChanged() // R16: results computed for other rail inputs must not read as current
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
          const p = get().project, r = rail(), my = epoch
          if (!p || !r) return
          try {
            const w = await call(() => client.call('pdn.planemap', { board_id: p.board.board_id, rail: r, f_hz: f }))
            if (my !== epoch || get().cursorF !== f) return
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

      markBoardChanged: (cause = 'edit') => { if (cause === 'disk') reopenNeeded = true; set(s => ({ dc: { ...s.dc, stale: true }, pdn: { ...s.pdn, stale: true }, staleBanner: true, staleReason: cause })) },

      /** Exclusive like the runs (T14 minor): nothing else runs while the report (and its DC re-run) is produced. */
      exportReport: kind => exclusive('report', async () => {
        const p = get().project, r = rail()
        if (!p || !r) return
        const path = await platform.saveFileDialog('report-html')
        if (!path) return
        if (!get().dc.result || !get().dc.jobId || get().dc.stale) {
          if (!await runDcInner()) return
        }
        const doExport = async () => {
          set({ phase: 'report' })
          try {
            await call(() => client.call('report.export', { board_id: p.board.board_id, rail: r, dc_job_id: get().dc.jobId!, path }))
          } finally { set({ phase: null }) }
        }
        try {
          try { await doExport() } catch (e) {
            if (!(e instanceof EngineError && e.code === DC_EVICTED)) throw e
            log('info', 'DC result was evicted by the engine; re-running DC and retrying the export')
            if (!await runDcInner()) return
            await doExport()
          }
          log('info', `report written to ${path}`)
          if (kind === 'pdf') await platform.printReport(path)
        } catch (e) { log('error', `report export failed: ${msg(e)}`); throw e }
      }),

      async fetchEngineVersion() {
        const c = client
        set(s => (s.engine.status === 'stopped' ? {} : { engine: { ...s.engine, status: 'starting' } }))
        try {
          const { version } = await call(() => c.call('engine.version', {}, { timeoutMs: VERSION_TIMEOUT_MS }))
          if (c === client) set({ engine: { status: 'ready', version } })
        } catch (e) {
          if (c !== client) return
          set(s => ({ engine: { ...s.engine, status: 'stopped' } }))
          log('error', `engine did not answer engine.version: ${msg(e)}`)
        }
      },

      logLine: log,
      async restartEngine(newClient) {
        // R15: swap the client and re-open the board, keeping every unsaved in-memory edit.
        // R43: the old client is closed first (its listeners dropped, its transport released), so nothing is orphaned
        // and its closing is not reported as the engine stopping.
        unsubClose?.(); unsubClose = null
        const old = client
        if (old !== newClient) { try { old.close() } catch (e) { log('warn', `closing the old engine client failed: ${msg(e)}`) } }
        client = newClient
        subscribeClose()
        if (!get().project) { set({ engine: { status: 'ready' } }); return }
        // The flag is cleared before the re-open: a change that lands while the new engine parses is not lost (it sets the
        // flag again). A failure restores it, as refreshFromDisk does.
        const changed = reopenNeeded
        reopenNeeded = false
        try {
          await reopenBoard(changed)
          set({ engine: { status: 'ready' } }) // a new process: its version is asked for by fetchEngineVersion
        } catch (e) {
          reopenNeeded = reopenNeeded || changed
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
