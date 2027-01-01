// The full-wave check's slice of the store (`pdn.fullwave.*`, docs/rpc.md "Full-wave check"). Self-contained: the store
// touches it in a few places only (state `fullwave`, `allStale` / `show` / `resetForOpen` via `staleFullwave` /
// `freshFullwave`, `dropFullwaveRun` where a run is dropped, the actions spread from `createFullwaveActions`, and
// `signoffPdn` / `appliedCheck` where the PDN result signs off: findings, markers, verdict, report).
import { EngineError, type EngineClient } from '../engine/rpc'
import { isRefused } from '../engine/types'
import type {
  FullwaveEstimate, FullwaveEstimateRow, FullwaveLocate, FullwaveMode, FullwavePhase, FullwavePreset, FullwaveProgress, FullwaveResultWire, LogLine, Methods, PdnResult,
} from '../engine/types'
import { isStale } from '../nets/status'
import type { AppState, PdnState } from './store'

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
  /** Cancel was asked: the engine answered at once but holds its one-check slot until the check has ended (its result,
   * 1008): until then no other check runs */
  cancelling?: boolean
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
  /** `error` is the failure of a check that ran (its result: 1007, or the engine gone), not a run refused */
  failed?: boolean
  /** the board or rail changed since the result was solved (like `pdn.stale`); a stale result never affects the verdict */
  stale: boolean
  /** `pdn.result` of `forPdnJob` with the check applied (its `fw_job_id`), as the engine signs off: while the check is
   * current, the findings, markers, verdict and report are this result's (`signoffPdn`) */
  applied?: PdnResult
  /** the applied result is being fetched */
  applying?: boolean
  /** why the finished check is not applied (the engine judged it stale for the PDN job, or could not apply it) */
  notApplied?: string
  /** checks the store dropped (a PDN re-run, rail switch or open) that the engine has not ended yet: it keeps its
   * one-check slot until then, so no check runs before */
  ending?: boolean
}

export const FULLWAVE_INITIAL: FullwaveState = { mode: 'quick', stale: false }

/** A board or rail change: the result is stale, as the PDN result is. */
export const staleFullwave = (f: FullwaveState): FullwaveState => (f.stale ? f : { ...f, stale: true })
/** Another project, rail or PDN job: nothing of the old check, but what is known about openEMS and the person's settings. */
export const freshFullwave = (f: FullwaveState): FullwaveState => ({
  stale: false, mode: f.mode,
  ...(f.openems ? { openems: f.openems } : {}),
  ...(f.locateError !== undefined ? { locateError: f.locateError } : {}),
  ...(f.timeLimitS !== undefined ? { timeLimitS: f.timeLimitS } : {}),
  ...(f.ending ? { ending: true } : {}), // the engine's slot, not the old check's state
})

/**
 * The check applied to the sign-off (spec §7.3, docs/rpc.md `pdn.result` with `fw_job_id`), or `undefined`: only a
 * finished check of the PDN job shown whose result is current (neither it nor the PDN result stale, and the engine did not
 * judge it stale). A failed or cancelled check has no result, so it is never applied.
 */
export function appliedCheck(s: Pick<AppState, 'pdn' | 'fullwave'>): PdnResult | undefined {
  const f = s.fullwave, a = f.applied
  if (!a || !f.result || f.stale || !s.pdn.result || isStale(s.pdn) || f.forPdnJob !== s.pdn.jobId) return undefined
  return a.fullwave && !a.fullwave.stale && a.fullwave.fw_job_id === f.result.fw_job_id ? a : undefined
}

const signoffs = new WeakMap<PdnState, { a: PdnResult; out: PdnState }>()
/**
 * The PDN state that signs off: `pdn` with its result replaced by the check applied to it (`appliedCheck`), else `pdn`
 * itself. Findings, markers, the rail verdict and every view of them read this; the 2D result stays in `pdn`. The same
 * object for the same state (a selector).
 */
export function signoffPdn(s: Pick<AppState, 'pdn' | 'fullwave'>): PdnState {
  const a = appliedCheck(s)
  if (!a) return s.pdn
  const hit = signoffs.get(s.pdn)
  if (hit && hit.a === a) return hit.out
  const out = { ...s.pdn, result: a }
  signoffs.set(s.pdn, { a, out })
  return out
}

/** The preset a run uses: the person's pick unless the estimate refused it, else the estimate's default; `null`: none. */
export function selectedPreset(f: FullwaveState): FullwavePreset | null {
  const rows = f.estimate?.presets
  if (f.pick && (!rows || rows.some((r) => r.preset === f.pick && !isRefused(r)))) return f.pick
  return f.estimate?.default ?? null
}
/** Whether the limit stops this check with nothing to compare: the engine refuses to run it. */
export const isPointless = (r: FullwaveEstimateRow, e: FullwaveEstimate): boolean => !r.fits && (r.f_lo_hz === null || r.f_lo_hz >= e.f_top_hz)
/** The estimate's row of the selected preset, when it can run. */
export function selectedRow(f: FullwaveState): FullwaveEstimateRow | undefined {
  const p = selectedPreset(f)
  return f.estimate?.presets.find((r): r is FullwaveEstimateRow => r.preset === p && !isRefused(r))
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
  /** Asks the engine for the openEMS executable (`path` to try one, remembered by the engine when found; a path that is
   * not openEMS keeps the one found before, as the engine does). */
  locateOpenEms(path?: string): Promise<void>
  /** Back to the openEMS installed with CopperEM: the engine forgets the one picked. */
  useBuiltinOpenEms(): Promise<void>
  /** The platform's file dialog for the executable, then `locateOpenEms(path)`. */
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
  /** Runs the check (mode, selected preset, time limit) on the current, not stale PDN job, waits for its result and
   * applies it to the sign-off (`pdn.result` with its `fw_job_id`). */
  runFullwave(): Promise<void>
  /** Asks the engine to stop the running check; it stays `cancelling` until the engine has ended it. Its finished runs
   * stay cached in the engine. */
  cancelFullwave(): Promise<void>
  /** Drops the check applied to the sign-off (a report export found the engine no longer keeps it). */
  dropAppliedFullwave(why: string): void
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

/**
 * A check this store started. The engine holds its one-check slot from `pdn.fullwave.run` until the check's thread ends,
 * which its `pdn.fullwave.result` answering (a result, 1007 or 1008) says: `ended` resolves then (or when the run call
 * failed: no check started).
 */
interface Run { c: EngineClient; id?: string; dropped: boolean; cancelSent: boolean; ended: Promise<void>; end(): void }

export function createFullwaveActions(h: FullwaveHost): FullwaveActions & FullwaveDrop {
  const patch = (f: (x: FullwaveState) => FullwaveState) => h.set(s => ({ fullwave: f(s.fullwave) }))
  /** the PDN job the check can run on: the current, not stale PDN result's */
  const pdnJob = (): string | undefined => {
    const { pdn } = h.get()
    return pdn.result && pdn.jobId && !pdn.stale ? pdn.jobId : undefined
  }
  let current: Run | undefined // the run in flight that is not yet dropped
  const orphans = new Set<Run>() // dropped runs the engine has not yet ended
  const sendCancel = (r: Run) => {
    if (r.id === undefined || r.cancelSent) return
    r.cancelSent = true
    h.log('info', 'full-wave check dropped: the PDN job or rail changed while it ran')
    const fw = r.id
    void h.call(() => r.c.call('pdn.fullwave.cancel', { fw_job_id: fw })).catch(() => undefined)
  }
  /** `r` dropped: its state is gone (the store cleared it), the engine is asked to cancel it, and runs wait until it ends. */
  const orphan = (r: Run) => {
    if (!r.dropped) {
      r.dropped = true; orphans.add(r)
      if (current === r) current = undefined
      patch(f => (f.ending ? f : { ...f, ending: true }))
    }
    sendCancel(r)
  }
  const needPdn = 'run the PDN analysis first: the full-wave check runs on a current PDN result'
  let estSeq = 0 // only the latest estimate request is shown
  let locateSeq = 0 // only the latest locate answer is shown
  async function locate(params: Methods['pdn.fullwave.locate']['params']) {
    const { path } = params
    const c = h.client(), seq = ++locateSeq
    patch(f => ({ ...f, locating: true }))
    const mine = () => seq === locateSeq
    try {
      const r = await h.call(() => c.call('pdn.fullwave.locate', params))
      if (path !== undefined && !r.found) {
        // the engine keeps the executable it found before (docs/rpc.md): so does the panel, saying why this one was not taken
        const why = `${path} is not an openEMS executable`
        if (mine()) patch(f => ({ ...f, openems: f.openems ?? r, locating: false, locateError: why }))
        h.log('warn', `openEMS not found at ${path}: ${why}`)
        return
      }
      if (mine()) patch(f => ({ ...f, openems: r, locating: false, locateError: undefined }))
      h.log('info', r.found ? `openEMS found at ${r.path} (${r.version ?? 'unknown version'})` : 'openEMS not found')
    } catch (e) {
      if (mine()) patch(f => ({ ...f, locating: false, locateError: msg(e) }))
      h.log('error', `locate openEMS failed: ${msg(e)}`)
    }
  }

  const actions: FullwaveActions & FullwaveDrop = {
    /** Called by the store where it drops `fullwave.running`: the engine run is cancelled at once, its later events are
     * ignored, and the next run waits until the engine has ended it. */
    dropFullwaveRun() {
      const r = current
      if (!r) return
      orphan(r)
      patch(f => ({ ...f, running: undefined, starting: undefined }))
    },

    locateOpenEms: (path) => locate(path === undefined ? {} : { path, remember: true }),
    useBuiltinOpenEms: () => locate({ reset: true }),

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
      const seq = ++estSeq
      if (orphans.size) {
        // the engine estimates only while no check runs: wait until the dropped ones have ended
        patch(f => ({ ...f, estimating: true, estimateError: undefined }))
        while (orphans.size) await Promise.all([...orphans].map(r => r.ended))
        if (seq !== estSeq) return
      }
      const job = pdnJob(), c = h.client(), my = h.epoch()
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
      const busy = (f: FullwaveState) => !!(f.running || f.starting)
      if (busy(h.get().fullwave)) return
      // the engine allows one full-wave check at a time and holds it until the check has ended: wait for dropped ones
      while (orphans.size) await Promise.all([...orphans].map(r => r.ended))
      const job = pdnJob(), c = h.client(), my = h.epoch()
      const fwState = h.get().fullwave
      if (busy(fwState)) return
      if (!job) { patch(f => ({ ...f, error: needPdn })); return }
      const preset = selectedPreset(fwState), mode = fwState.mode, limit = timeLimitOf(fwState)
      if (!preset) { patch(f => ({ ...f, error: `pick a mesh preset first: ${fwState.estimate?.why ?? 'estimate the check to see them'}` })); return }
      let id: string | undefined
      let resolve!: () => void
      const run: Run = {
        c, dropped: false, cancelSent: false, ended: new Promise<void>(r => { resolve = r }),
        end: () => {
          resolve()
          if (orphans.delete(run) && !orphans.size) patch(f => (f.ending ? { ...f, ending: false } : f))
        },
      }
      current = run
      // the check belongs to the PDN job and rail it started on, in this open board; a PDN re-run, a rail switch or an
      // open (which drop `running`) orphans it: nothing of it is stored, and the engine run is cancelled
      const rail = h.get().activeRail
      const mine = () => !run.dropped && my === h.epoch() && h.get().pdn.jobId === job && h.get().activeRail === rail
      /** every update touches this check's own state only: a later check's is never changed by this one's late events */
      const ours = (f: FullwaveState) => id !== undefined && f.running?.fwJobId === id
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
        else if (!mine()) orphan(run)
        else patch(f => (ours(f) ? { ...f, running: { ...running, cancelling: f.running!.cancelling } } : f))
      }
      const off = c.onNotify('pdn.fullwave.progress', show)
      patch(f => ({ ...f, starting: true, running: undefined, error: undefined, failed: undefined, cancelled: undefined, stale: false }))
      h.log('info', `full-wave check (${mode}, ${preset} mesh) started`)
      try {
        id = (await h.call(() => c.call('pdn.fullwave.run', { job_id: job, mode, preset, ...(limit !== undefined ? { time_limit_s: limit } : {}) }))).fw_job_id
      } catch (e) {
        // no check started (the engine refused it, or the engine is gone): nothing holds the engine's slot for it
        off(); if (current === run) current = undefined; run.end()
        if (!mine()) return
        const stopped = h.retired(c)
        const error = stopped ? 'stopped by the engine restart' : msg(e) + (e instanceof EngineError && e.code === 1004 ? ' (run the PDN analysis again)' : '')
        patch(f => ({ ...f, starting: false, error, ...(notFound(e) ? { openems: NOT_FOUND } : {}) }))
        h.log(stopped ? 'info' : 'error', stopped ? 'full-wave check stopped by the engine restart' : `full-wave check failed: ${error}`)
        return
      }
      run.id = id
      if (mine()) {
        // the check has started: it supersedes the last one (its result, curve and sign-off go; a cancel leaves none)
        patch(f => ({
          ...f, starting: false, running: early[id!] ?? base(id!), result: undefined, forPdnJob: undefined, applied: undefined, applying: undefined, notApplied: undefined,
        }))
      } else orphan(run) // the store dropped the check with its state (freshFullwave)
      // the result call answers when the check has ended, the dropped one's too (its 1008): the engine's slot is free then
      let result: FullwaveResultWire | undefined, failure: unknown
      try { result = await h.call(() => c.call('pdn.fullwave.result', { fw_job_id: id! })) } catch (e) { failure = e } finally {
        off(); if (current === run) current = undefined; run.end()
      }
      if (!mine()) return
      if (result) {
        patch(f => (ours(f) ? { ...f, running: undefined, result, forPdnJob: job, error: undefined, cancelled: undefined, applying: true } : f))
        const v = verdictOf(result)
        h.log('info', `full-wave check done · ${v === 'PASS' ? 'PASS: agrees with the 2D model' : v === 'FLAG' ? 'FLAG: differs from the 2D model' : 'not compared'}`)
        await apply(c, job, result, mine)
        return
      }
      const e = failure
      if (e instanceof EngineError && e.code === FULLWAVE_CANCELLED) {
        patch(f => (ours(f) ? { ...f, running: undefined, cancelled: { message: e.message, finished: finishedRuns(f.running), runs: f.running?.runs ?? null } } : f))
        h.log('info', `full-wave check ${e.message}`)
        return
      }
      const stopped = h.retired(c)
      const error = stopped ? 'stopped by the engine restart' : msg(e) + (e instanceof EngineError && e.code === 1004 ? ' (run the PDN analysis again)' : '')
      patch(f => (ours(f) ? { ...f, running: undefined, error, failed: true, ...(notFound(e) ? { openems: NOT_FOUND } : {}) } : f))
      h.log(stopped ? 'info' : 'error', stopped ? 'full-wave check stopped by the engine restart' : `full-wave check failed: ${error}`)
    },

    async cancelFullwave() {
      const run = h.get().fullwave.running, c = h.client()
      if (!run || run.cancelling) return
      const id = run.fwJobId
      const set = (cancelling: boolean) => patch(f => (f.running?.fwJobId === id ? { ...f, running: { ...f.running, cancelling } } : f))
      set(true) // until the engine has ended the check (its result: 1008, or the result it had finished with)
      try {
        await h.call(() => c.call('pdn.fullwave.cancel', { fw_job_id: id }))
      } catch (e) {
        set(false)
        h.log('error', `cancel failed: ${msg(e)}`)
      }
    },

    dropAppliedFullwave(why) {
      patch(f => (f.applied ? { ...f, applied: undefined, notApplied: why } : f))
    },
  }

  /**
   * The finished check applied to its PDN job as the engine signs off (`pdn.result` with its `fw_job_id`): kept while it
   * is the check shown; a check the engine judges stale there, or cannot apply, is not applied and the panel says why.
   */
  async function apply(c: EngineClient, job: string, result: FullwaveResultWire, mine: () => boolean) {
    const shown = () => mine() && h.get().fullwave.result === result
    try {
      const applied = await h.call(() => c.call('pdn.result', { job_id: job, fw_job_id: result.fw_job_id }))
      if (!shown()) return
      if (!applied.fullwave || applied.fullwave.stale) {
        patch(f => ({ ...f, applying: false, notApplied: 'the engine judged the check stale for this PDN job' }))
        h.log('warn', 'full-wave check not applied: the engine judged it stale for this PDN job')
        return
      }
      patch(f => ({ ...f, applying: false, applied, notApplied: undefined }))
    } catch (e) {
      if (!shown()) return
      patch(f => ({ ...f, applying: false, notApplied: `the engine could not apply it: ${msg(e)}` }))
      h.log('error', `full-wave check not applied: ${msg(e)}`)
    }
  }
  /** A mode or limit change: an estimate on screen (or on its way) for the current PDN job is made again. */
  function reestimate() {
    const f = h.get().fullwave
    if ((f.estimate || f.estimating) && pdnJob()) void actions.estimateFullwave()
  }
  return actions
}
