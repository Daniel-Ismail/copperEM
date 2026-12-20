// The full-wave check's slice of the store (`pdn.fullwave.*`, docs/rpc.md "Full-wave check"). Self-contained: the store
// touches it in four places only (state `fullwave`, `allStale` / `show` / `resetForOpen` via `staleFullwave` /
// `freshFullwave`, and the actions spread from `createFullwaveActions`). Remove or change the check by deleting this file
// and those lines.
import { EngineError, type EngineClient } from '../engine/rpc'
import { isRefused } from '../engine/types'
import type {
  FullwaveEstimate, FullwaveLocate, FullwaveMode, FullwavePhase, FullwavePreset, FullwaveProgress, FullwaveResultWire, LogLine,
} from '../engine/types'
import type { AppState } from './store'

/** The engine's codes of a failed and of a cancelled check (docs/rpc.md, Errors). */
export const FULLWAVE_FAILED = 1007
export const FULLWAVE_CANCELLED = 1008

/** A check in flight: its request, then the latest `pdn.fullwave.progress` (all `null` until the first one says). */
export interface FullwaveRunning {
  fwJobId: string
  mode: FullwaveMode
  preset: FullwavePreset | null
  /** the limit it runs under (s); `null`: the engine's default */
  timeLimitS: number | null
  phase: FullwavePhase | null
  run: number | null
  runs: number | null
  /** the port excited */
  excite: string | null
  step: number | null
  /** the run's bound, which a run that rings down never reaches */
  steps: number | null
  /** a run's steps by the check's own estimate (its first progress says), against which a run's progress is shown */
  planSteps: number | null
  /** s to the end of the runs; `null` where it does not apply or while a run is past the estimate's steps */
  etaS: number | null
  /** the run was served by the engine's run cache */
  cached: boolean
}
/** A check that ended cancelled (by Cancel, or by the engine: 1008): its message and how many of its runs had finished. */
export interface FullwaveCancelled { message: string; finished: number | null; runs: number | null }

export interface FullwaveState {
  /** the openEMS executable the engine found (or `found: false`); engine-wide, kept across projects */
  openems?: FullwaveLocate
  locating?: boolean
  locateError?: string
  /** the person's settings: kept across PDN jobs, rails and projects */
  mode: FullwaveMode
  /** the time limit the person set (s); absent: the engine's default, which each estimate says (`time_limit_s`) */
  timeLimitS?: number
  /** the preset the person picked; absent: the estimate's `default` (which may be none) */
  pick?: FullwavePreset
  /** the latest estimate of the current PDN job (its `mode` and `time_limit_s` say what it is for) */
  estimate?: FullwaveEstimate
  estimating?: boolean
  estimateError?: string
  /** a run asked for whose `pdn.fullwave.run` has not answered yet */
  starting?: boolean
  running?: FullwaveRunning
  result?: FullwaveResultWire
  /** the PDN job the result is for */
  forPdnJob?: string
  cancelled?: FullwaveCancelled
  /** the check's own failure (the run call or its result) */
  error?: string
  /** the board or rail changed since the result was solved (like `pdn.stale`); a stale result never affects the verdict */
  stale: boolean
}

export const FULLWAVE_INITIAL: FullwaveState = { mode: 'quick', stale: false }

/** A board or rail change: the result is stale, as the PDN result is. */
export const staleFullwave = (f: FullwaveState): FullwaveState => (f.stale ? f : { ...f, stale: true })
/** Another project, rail or PDN job: nothing of the old check, but what is known about openEMS and the person's settings. */
export const freshFullwave = (f: FullwaveState): FullwaveState => ({
  stale: false, mode: f.mode,
  ...(f.openems ? { openems: f.openems } : {}),
  ...(f.timeLimitS !== undefined ? { timeLimitS: f.timeLimitS } : {}),
})

/** The preset a run uses: the person's pick unless the estimate refused it, else the estimate's default; `null`: none. */
export function selectedPreset(f: FullwaveState): FullwavePreset | null {
  const rows = f.estimate?.presets
  if (f.pick && (!rows || rows.some((r) => r.preset === f.pick && !isRefused(r)))) return f.pick
  return f.estimate?.default ?? null
}
/** The time limit a run or an estimate asks for (s): the person's, else the last estimate's; `undefined`: the engine's default. */
export const timeLimitOf = (f: FullwaveState): number | undefined => f.timeLimitS ?? f.estimate?.time_limit_s

/** How a finished check reads: PASS, FLAG or not compared. */
export function verdictOf(r: FullwaveResultWire): 'PASS' | 'FLAG' | 'NOT COMPARED' {
  return !r.comparison || !r.comparison.compared ? 'NOT COMPARED' : r.comparison.passed ? 'PASS' : 'FLAG'
}

/** A run the store dropped (`running` cleared by a PDN re-run, rail switch or open) without its own `cancelFullwave`. */
export interface FullwaveDrop { dropFullwaveRun(): void }

export interface FullwaveActions {
  /** Asks the engine for the openEMS executable (`path` to try one, remembered by the engine when found). */
  locateOpenEms(path?: string): Promise<void>
  /** Locate…: the platform's file dialog for the executable, then `locateOpenEms(path)`. */
  locateOpenEmsDialog(): Promise<void>
  /** Quick or full; an estimate on screen is made again for the new mode, which preselects its own default. */
  setFullwaveMode(mode: FullwaveMode): void
  /** The time limit (s, a positive number; anything else is ignored); an estimate on screen is made again with it. */
  setFullwaveTimeLimit(seconds: number): void
  /** The preset the person picks (any one the engine did not refuse; over the limit it stops at the limit); kept over
   * a limit change, dropped by a mode change. */
  pickFullwavePreset(preset: FullwavePreset): void
  /** What the check of the current PDN job would cost per preset (`pdn.fullwave.estimate`), in the mode and limit set. */
  estimateFullwave(): Promise<void>
  /** Runs the check (mode, selected preset, time limit) on the current, not stale PDN job and waits for its result. */
  runFullwave(): Promise<void>
  /** Stops the running check at once; its finished runs stay cached in the engine. */
  cancelFullwave(): Promise<void>
}

/** What the slice needs of the store. */
export interface FullwaveHost {
  get(): AppState
  set(f: (s: AppState) => Partial<AppState>): void
  client(): EngineClient
  epoch(): number
  call<T>(f: () => Promise<T>): Promise<T>
  log(level: LogLine['level'], text: string): void
  /** the client was closed by the store itself (an engine restart) */
  retired(c: EngineClient): boolean
  /** the platform's file dialog for the openEMS executable (`null`: cancelled) */
  askOpenEms(): Promise<string | null>
}

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))
const notFound = (e: unknown) => e instanceof EngineError && e.code === FULLWAVE_FAILED && e.message.startsWith('openEMS not found')
const NOT_FOUND: FullwaveLocate = { found: false, path: null, version: null }

/** Runs of a check that had finished when it stopped, by its last progress. */
function finishedRuns(r: FullwaveRunning | undefined): number | null {
  if (!r || r.runs === null) return r?.phase === 'estimate' || r?.phase === null ? 0 : null
  if (r.phase === 'compare') return r.runs
  if (r.run === null || r.run < 1) return 0
  return r.phase === 'run' && r.cached ? r.run : r.run - 1
}

interface Run { c: EngineClient; id?: string; dropped: boolean; sent: boolean; settled: Promise<void>; settle(): void }

export function createFullwaveActions(h: FullwaveHost): FullwaveActions & FullwaveDrop {
  const patch = (f: (x: FullwaveState) => FullwaveState) => h.set(s => ({ fullwave: f(s.fullwave) }))
  const cancelled = new Set<string>()
  /** the PDN job the check can run on: the current, not stale PDN result's */
  const pdnJob = (): string | undefined => {
    const { pdn } = h.get()
    return pdn.result && pdn.jobId && !pdn.stale ? pdn.jobId : undefined
  }
  let current: Run | undefined // the run in flight that is not yet dropped
  const orphans = new Set<Run>() // dropped runs whose cancel the engine has not yet answered
  const sendCancel = (r: Run) => {
    if (r.id === undefined || r.sent) return
    r.sent = true
    h.log('info', 'full-wave check dropped: the PDN job or rail changed while it ran')
    const fw = r.id
    cancelled.add(fw)
    void h.call(() => r.c.call('pdn.fullwave.cancel', { fw_job_id: fw })).catch(() => undefined).finally(() => { cancelled.delete(fw); r.settle() })
  }
  const needPdn = 'run the PDN analysis first: the full-wave check runs on a current PDN result'
  let estSeq = 0 // only the latest estimate request is shown

  const actions: FullwaveActions & FullwaveDrop = {
    /** Called by the store where it drops `fullwave.running`: the engine run is cancelled at once, its later events are ignored. */
    dropFullwaveRun() {
      const r = current
      if (!r) return
      current = undefined
      r.dropped = true; orphans.add(r)
      sendCancel(r)
    },

    async locateOpenEms(path) {
      const c = h.client(), my = h.epoch()
      patch(f => ({ ...f, locating: true }))
      try {
        const r = await h.call(() => c.call('pdn.fullwave.locate', path === undefined ? {} : { path, remember: true }))
        if (my === h.epoch()) patch(f => ({ ...f, openems: r, locating: false, locateError: undefined }))
        h.log('info', r.found ? `openEMS found at ${r.path} (${r.version ?? 'unknown version'})` : path === undefined ? 'openEMS not found' : `openEMS not found at ${path}`)
      } catch (e) {
        if (my === h.epoch()) patch(f => ({ ...f, locating: false, locateError: msg(e) }))
        h.log('error', `locate openEMS failed: ${msg(e)}`)
      }
    },

    async locateOpenEmsDialog() {
      const path = await h.askOpenEms()
      if (path) await actions.locateOpenEms(path)
    },

    setFullwaveMode(mode) {
      if (h.get().fullwave.mode === mode) return
      // the other mode is another check with its own estimate: it preselects its own default (or nothing), never the
      // preset picked for this one
      patch(f => ({ ...f, mode, pick: undefined }))
      reestimate()
    },

    setFullwaveTimeLimit(seconds) {
      if (!Number.isFinite(seconds) || seconds <= 0 || h.get().fullwave.timeLimitS === seconds) return
      patch(f => ({ ...f, timeLimitS: seconds }))
      reestimate()
    },

    pickFullwavePreset(preset) {
      patch(f => ({ ...f, pick: preset }))
    },

    async estimateFullwave() {
      const job = pdnJob(), c = h.client(), my = h.epoch(), seq = ++estSeq
      if (!job) { patch(f => ({ ...f, estimating: false, estimateError: needPdn })); return }
      const { mode } = h.get().fullwave, limit = h.get().fullwave.timeLimitS
      patch(f => ({ ...f, estimating: true, estimateError: undefined }))
      const mine = () => seq === estSeq && my === h.epoch() && h.get().pdn.jobId === job
      try {
        const r = await h.call(() => c.call('pdn.fullwave.estimate', { job_id: job, mode, ...(limit !== undefined ? { time_limit_s: limit } : {}) }))
        if (mine()) patch(f => ({ ...f, estimate: r, estimating: false, estimateError: undefined }))
      } catch (e) {
        if (mine()) patch(f => ({ ...f, estimate: undefined, estimating: false, estimateError: msg(e), ...(notFound(e) ? { openems: NOT_FOUND } : {}) }))
        h.log('error', `full-wave estimate failed: ${msg(e)}`)
      }
    },

    async runFullwave() {
      if (h.get().fullwave.running || h.get().fullwave.starting) return
      // the engine allows one full-wave run at a time: wait until it has processed the cancel of any dropped run
      if (orphans.size) await Promise.all([...orphans].map(r => r.settled))
      const job = pdnJob(), c = h.client(), my = h.epoch()
      const fwState = h.get().fullwave
      if (fwState.running || fwState.starting) return
      if (!job) { patch(f => ({ ...f, error: needPdn })); return }
      const preset = selectedPreset(fwState), mode = fwState.mode, limit = timeLimitOf(fwState)
      if (!preset) { patch(f => ({ ...f, error: `pick a mesh preset first: ${fwState.estimate?.why ?? 'estimate the check to see them'}` })); return }
      let id: string | undefined
      let settle!: () => void
      const run: Run = { c, dropped: false, sent: false, settled: new Promise<void>(r => { settle = r }), settle: () => { orphans.delete(run); settle() } }
      current = run
      // the check belongs to the PDN job and rail it started on; a PDN re-run or a rail switch (which drop `running`) orphans it:
      // nothing of it is stored, and the engine run is cancelled (it allows one full-wave job at a time)
      const rail = h.get().activeRail
      const mine = () => !run.dropped && h.get().pdn.jobId === job && h.get().activeRail === rail
      const orphan = () => {
        if (!run.dropped) { run.dropped = true; orphans.add(run); if (current === run) current = undefined }
        sendCancel(run)
      }
      const base = (fwJobId: string): FullwaveRunning => ({
        fwJobId, mode, preset, timeLimitS: limit ?? null, phase: null, run: null, runs: null, excite: null, step: null, steps: null, planSteps: null, etaS: null, cached: false,
      })
      let planSteps: number | null = null // the check's estimate of a run's steps: its `estimate` progress with run 0
      const early: Record<string, FullwaveRunning> = {} // progress that arrives before the run call's answer is read
      const show = (p: FullwaveProgress) => {
        if (id !== undefined && p.fw_job_id !== id) return
        if (p.phase === 'estimate' && p.run === 0 && p.steps !== null) planSteps = p.steps
        const running: FullwaveRunning = {
          ...base(p.fw_job_id), preset: p.preset, phase: p.phase, run: p.run, runs: p.runs, excite: p.excite, step: p.step, steps: p.steps, planSteps, etaS: p.eta_s, cached: p.cached,
        }
        if (id === undefined) early[p.fw_job_id] = running
        else if (p.fw_job_id === id && my === h.epoch()) { if (mine()) patch(f => (f.running ? { ...f, running } : f)); else orphan() }
      }
      const off = c.onNotify('pdn.fullwave.progress', show)
      patch(f => ({ ...f, starting: true, running: undefined, error: undefined, cancelled: undefined, stale: false }))
      h.log('info', `full-wave check (${mode}, ${preset} mesh) started`)
      try {
        id = (await h.call(() => c.call('pdn.fullwave.run', { job_id: job, mode, preset, ...(limit !== undefined ? { time_limit_s: limit } : {}) }))).fw_job_id
        run.id = id
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return } // the store dropped the check with its state (freshFullwave)
        // the check has started: it supersedes the last one (its result and curve go; a cancel leaves none)
        patch(f => ({ ...f, starting: false, running: early[id!] ?? base(id!), result: undefined, forPdnJob: undefined }))
        const result = await h.call(() => c.call('pdn.fullwave.result', { fw_job_id: id! }))
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return }
        patch(f => ({ ...f, running: undefined, result, forPdnJob: job, error: undefined, cancelled: undefined }))
        const v = verdictOf(result)
        h.log('info', `full-wave check done · ${v === 'PASS' ? 'PASS: agrees with the 2D model' : v === 'FLAG' ? 'FLAG: differs from the 2D model' : 'not compared'}`)
      } catch (e) {
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return } // the store dropped the check with its state (freshFullwave)
        if (id !== undefined && cancelled.delete(id)) { patch(f => ({ ...f, starting: false, running: undefined })); h.log('info', 'full-wave check cancelled'); return }
        if (e instanceof EngineError && e.code === FULLWAVE_CANCELLED) {
          patch(f => ({ ...f, starting: false, running: undefined, cancelled: { message: e.message, finished: finishedRuns(f.running), runs: f.running?.runs ?? null } }))
          h.log('info', `full-wave check ${e.message}`)
          return
        }
        const stopped = h.retired(c)
        const error = stopped ? 'stopped by the engine restart' : msg(e)
        patch(f => ({ ...f, starting: false, running: undefined, error, ...(notFound(e) ? { openems: NOT_FOUND } : {}) }))
        h.log(stopped ? 'info' : 'error', stopped ? 'full-wave check stopped by the engine restart' : `full-wave check failed: ${error}`)
        if (e instanceof EngineError && e.code === 1004) patch(f => ({ ...f, error: `${error} (run the PDN analysis again)` }))
      } finally { off(); if (current === run) current = undefined; if (!run.sent) run.settle() }
    },

    async cancelFullwave() {
      const run = h.get().fullwave.running, c = h.client()
      if (!run) return
      cancelled.add(run.fwJobId)
      patch(f => ({ ...f, running: undefined, cancelled: { message: 'cancelled', finished: finishedRuns(run), runs: run.runs } }))
      try {
        const r = await h.call(() => c.call('pdn.fullwave.cancel', { fw_job_id: run.fwJobId }))
        if (!r.cancelled) cancelled.delete(run.fwJobId) // already finished: its result is taken as it arrives
      } catch (e) {
        cancelled.delete(run.fwJobId)
        h.log('error', `cancel failed: ${msg(e)}`)
      }
    },
  }
  /** A mode or limit change: an estimate on screen (or on its way) for the current PDN job is made again. */
  function reestimate() {
    const f = h.get().fullwave
    if ((f.estimate || f.estimating) && pdnJob()) void actions.estimateFullwave()
  }
  return actions
}
