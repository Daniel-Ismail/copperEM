// The full-wave check's slice of the store (`pdn.fullwave.*`, the Task 20 interface). Self-contained: the store touches it in
// four places only (state `fullwave`, `allStale` / `show` / `resetForOpen` via `staleFullwave` / `freshFullwave`, and the
// four actions spread from `createFullwaveActions`). Remove or change the check by deleting this file and those lines.
import { EngineError, type EngineClient } from '../engine/rpc'
import type { FullwaveEstimate, FullwaveLocate, FullwaveMode, FullwaveResultWire, LogLine } from '../engine/types'
import type { AppState } from './store'

export interface FullwaveRunning { fwJobId: string; run: number; runs: number; step: number; steps: number; etaS: number }
export interface FullwaveState {
  /** the openEMS executable the engine found (or `found: false`); engine-wide, kept across projects */
  openems?: FullwaveLocate
  /** the last estimate and the mode it was for */
  estimate?: FullwaveEstimate & { mode: FullwaveMode }
  running?: FullwaveRunning
  result?: FullwaveResultWire
  /** the PDN job the result is for */
  forPdnJob?: string
  error?: string
  /** the board or rail changed since the result was solved (like `pdn.stale`); a stale result never affects the verdict */
  stale: boolean
}

export const FULLWAVE_INITIAL: FullwaveState = { stale: false }

/** A board or rail change: the result is stale, as the PDN result is. */
export const staleFullwave = (f: FullwaveState): FullwaveState => (f.stale ? f : { ...f, stale: true })
/** Another project, rail or PDN job: nothing of the old result, but what is known about openEMS and the estimate's mode. */
export const freshFullwave = (f: FullwaveState): FullwaveState => ({ stale: false, ...(f.openems ? { openems: f.openems } : {}) })

/** A run the store dropped (`running` cleared by a PDN re-run, rail switch or open) without its own `cancelFullwave`. */
export interface FullwaveDrop { dropFullwaveRun(): void }

export interface FullwaveActions {
  /** Asks the engine for the openEMS executable (`path` to try one, remembered by the engine when found). */
  locateOpenEms(path?: string): Promise<void>
  /** What a `mode` check of the current PDN job would cost (`pdn.fullwave.estimate`). */
  estimateFullwave(mode: FullwaveMode): Promise<void>
  /** Runs the check on the current, not stale PDN job and waits for its result; progress is in `fullwave.running`. */
  runFullwave(mode: FullwaveMode): Promise<void>
  /** Stops the running check; its finished runs stay cached in the engine. */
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
}

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))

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

  return {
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
      try {
        const r = await h.call(() => c.call('pdn.fullwave.locate', path === undefined ? {} : { path, remember: true }))
        if (my === h.epoch()) patch(f => ({ ...f, openems: r }))
        h.log('info', r.found ? `openEMS found at ${r.path} (${r.version ?? 'unknown version'})` : 'openEMS not found')
      } catch (e) {
        if (my === h.epoch()) patch(f => ({ ...f, error: msg(e) }))
        h.log('error', `locate openEMS failed: ${msg(e)}`)
      }
    },

    async estimateFullwave(mode) {
      const job = pdnJob(), c = h.client(), my = h.epoch()
      if (!job) { patch(f => ({ ...f, error: needPdn })); return }
      try {
        const r = await h.call(() => c.call('pdn.fullwave.estimate', { job_id: job, mode }))
        if (my === h.epoch()) patch(f => ({ ...f, estimate: { ...r, mode }, error: undefined }))
      } catch (e) {
        if (my === h.epoch()) patch(f => ({ ...f, estimate: undefined, error: msg(e) }))
        h.log('error', `full-wave estimate failed: ${msg(e)}`)
      }
    },

    async runFullwave(mode) {
      if (h.get().fullwave.running) return
      // the engine allows one full-wave run at a time: wait until it has processed the cancel of any dropped run
      if (orphans.size) await Promise.all([...orphans].map(r => r.settled))
      const job = pdnJob(), c = h.client(), my = h.epoch()
      if (h.get().fullwave.running) return
      if (!job) { patch(f => ({ ...f, error: needPdn })); return }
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
      const early: Record<string, FullwaveRunning> = {} // progress that arrives before the run call's answer is read
      const show = (p: { fw_job_id: string; run: number; runs: number; step: number; steps: number; eta_s: number }) => {
        const running = { fwJobId: p.fw_job_id, run: p.run, runs: p.runs, step: p.step, steps: p.steps, etaS: p.eta_s }
        if (id === undefined) early[p.fw_job_id] = running
        else if (p.fw_job_id === id && my === h.epoch()) { if (mine()) patch(f => (f.running ? { ...f, running } : f)); else orphan() }
      }
      const off = c.onNotify('pdn.fullwave.progress', show)
      patch(f => ({ ...f, running: undefined, error: undefined, stale: false }))
      h.log('info', `full-wave check (${mode}) started`)
      try {
        id = (await h.call(() => c.call('pdn.fullwave.run', { job_id: job, mode }))).fw_job_id
        run.id = id
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return }
        patch(f => ({ ...f, running: early[id!] ?? { fwJobId: id!, run: 0, runs: 0, step: 0, steps: 0, etaS: 0 } }))
        const result = await h.call(() => c.call('pdn.fullwave.result', { fw_job_id: id! }))
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return }
        patch(f => ({ ...f, running: undefined, result, forPdnJob: job, error: undefined }))
        h.log('info', `full-wave check done · ${result.comparison.passed ? 'agrees with the 2D model' : 'differs from the 2D model'}`)
      } catch (e) {
        if (my !== h.epoch()) { if (run.dropped) sendCancel(run); return }
        if (!mine()) { orphan(); return }
        if (id !== undefined && cancelled.delete(id)) { patch(f => ({ ...f, running: undefined })); h.log('info', 'full-wave check cancelled'); return }
        const stopped = h.retired(c)
        const error = stopped ? 'stopped by the engine restart' : msg(e)
        patch(f => ({ ...f, running: undefined, error }))
        h.log(stopped ? 'info' : 'error', stopped ? 'full-wave check stopped by the engine restart' : `full-wave check failed: ${error}`)
        if (e instanceof EngineError && e.code === 1004) patch(f => ({ ...f, error: `${error} (run the PDN analysis again)` }))
      } finally { off(); if (current === run) current = undefined; if (!run.sent) run.settle() }
    },

    async cancelFullwave() {
      const run = h.get().fullwave.running, c = h.client()
      if (!run) return
      cancelled.add(run.fwJobId)
      patch(f => ({ ...f, running: undefined }))
      try {
        const r = await h.call(() => c.call('pdn.fullwave.cancel', { fw_job_id: run.fwJobId }))
        if (!r.cancelled) cancelled.delete(run.fwJobId) // already finished: its result is taken as it arrives
      } catch (e) {
        cancelled.delete(run.fwJobId)
        h.log('error', `cancel failed: ${msg(e)}`)
      }
    },
  }
}
