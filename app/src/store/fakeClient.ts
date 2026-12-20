import { EngineError, sceneParams, type EngineClient, type NotifyMethod, type Notifications, type SceneRequest } from '../engine/rpc'
import { decodeGndCombined, decodeScene } from '../engine/decode'
import { FAKE_ANSWERS, fakeGndCombined } from '../engine/fakeTransport'
import type { DcProgress } from '../engine/types'

type NotifyCb = (p: any) => void

/** A fake's thrown `{code, message}` (as the FakeTransport fixtures throw) as the EngineError the real client rejects with. */
const engineError = (e: unknown) => {
  const x = e as { code?: unknown; message?: unknown } | null
  return !(e instanceof Error) && typeof x?.code === 'number' ? new EngineError(x.code, String(x.message)) : e
}

type Handler = (params: any, n: number) => unknown

/** Scripted EngineClient stand-in for store tests. The 3D-view calls answer from the fake transport's fixtures until scripted. */
export class FakeClient {
  calls: { method: string; params: any }[] = []
  state: 'ready' | 'stopped' = 'ready'
  /** the rail net of each `dc.run` job id answered so far, in start order: the default `dc.gnd_combined` combines them */
  jobRails: Record<string, string> = {}
  private handlers = new Map<string, Handler>([
    ...Object.entries(FAKE_ANSWERS),
    ['dc.gnd_combined', (p: any) => fakeGndCombined(p, this.jobRails)],
  ])
  private progressCbs = new Map<NotifyMethod, Set<NotifyCb>>()
  private closeCbs = new Set<(r: string) => void>()
  private counts = new Map<string, number>()
  private pending = new Set<(e: unknown) => void>()

  on(method: string, h: unknown | Handler) { this.handlers.set(method, typeof h === 'function' ? h as Handler : () => h) }
  /**
   * Scripts a PDN run as the app makes it (`pdn.start`, then `pdn.result` of the job): `h` (or the value) answers with the
   * `pdn.run` result and gets the run's `{board_id, rail}`. Jobs are `p1`, `p2`, ...; `pdn.run` (compare) is scripted apart.
   */
  onPdn(h: unknown | Handler) {
    const rails = new Map<string, any>()
    this.on('pdn.start', (p: any, n: number) => { const job_id = `p${n}`; rails.set(job_id, p); return { job_id } })
    this.on('pdn.result', (p: any, n: number) => (typeof h === 'function' ? (h as Handler)(rails.get(p.job_id), n) : h))
  }
  /**
   * `pdn.result` with `fw_job_id` answered as the engine does: the scripted result of the job (`onPdn`) with the fake's
   * check applied (`FakeFullwave.pdnResult`); call it after `onPdn`.
   */
  withFullwave(fw: { pdnResult(answer: (p: any, ...rest: any[]) => unknown): (p: any, ...rest: any[]) => unknown }) {
    const h = this.handlers.get('pdn.result')
    if (!h) throw new Error('FakeClient.withFullwave: script pdn.result first (onPdn)')
    this.handlers.set('pdn.result', fw.pdnResult(h) as Handler)
  }
  /** A PDN run that fails on its `pdn.start` call, as a rail that does not match the board does (1001). */
  failPdn(code: number, message: string) { this.fail('pdn.start', code, message) }
  fail(method: string, code: number, message: string) {
    this.handlers.set(method, () => { throw new EngineError(code, message) })
  }
  last(method: string) { return [...this.calls].reverse().find(c => c.method === method)! }
  count(method: string) { return this.calls.filter(c => c.method === method).length }
  emitProgress(p: DcProgress) { this.emitNotify('dc.progress', p) }
  /** Delivers a notification (`pdn.progress`, `pdn.fullwave.progress`, ...) to the subscribers of `m`. */
  emitNotify<M extends NotifyMethod>(m: M, p: Notifications[M]) { for (const cb of [...(this.progressCbs.get(m) ?? [])]) cb(p) }
  /** As the real client: pending calls reject with code -1, then the close listeners fire. */
  close(reason = 'exit 1') {
    this.state = 'stopped'
    const pending = [...this.pending]
    this.pending.clear()
    for (const reject of pending) reject(new EngineError(-1, `engine stopped: ${reason}`))
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  async call(method: string, params: any) {
    if (this.state === 'stopped') throw new EngineError(-1, 'engine stopped')
    this.calls.push({ method, params })
    const n = (this.counts.get(method) ?? 0) + 1
    this.counts.set(method, n)
    const h = this.handlers.get(method)
    if (!h) throw new Error(`FakeClient: no script for ${method}`)
    let r: unknown
    try { r = h(params, n) } catch (e) { throw engineError(e) }
    if (method === 'dc.run' && !params.transient && typeof (r as any)?.job_id === 'string') this.jobRails[(r as any).job_id] = params.rail.net
    if (!(r instanceof Promise)) return r
    return new Promise((resolve, reject) => {
      this.pending.add(reject)
      r.then(v => { this.pending.delete(reject); resolve(v) }, e => { this.pending.delete(reject); reject(engineError(e)) })
    })
  }
  async view3dScene(p: SceneRequest) { return decodeScene(await this.call('view3d.scene', sceneParams(p)) as any) }
  async gndCombined(board_id: string, job_ids: string[]) { return decodeGndCombined(await this.call('dc.gnd_combined', { board_id, job_ids }) as any) }
  onNotify<M extends NotifyMethod>(m: M, cb: (p: Notifications[M]) => void) {
    const set = this.progressCbs.get(m) ?? new Set<NotifyCb>()
    this.progressCbs.set(m, set); set.add(cb)
    return () => { set.delete(cb) }
  }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  asClient() { return this as unknown as EngineClient }
}
