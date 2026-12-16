import { EngineError, sceneParams, type EngineClient, type SceneRequest } from '../engine/rpc'
import { decodeGndCombined, decodeScene } from '../engine/decode'
import { FAKE_ANSWERS, fakeGndCombined } from '../engine/fakeTransport'
import type { DcProgress } from '../engine/types'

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
  private progressCbs = new Set<(p: DcProgress) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private counts = new Map<string, number>()
  private pending = new Set<(e: unknown) => void>()

  on(method: string, h: unknown | Handler) { this.handlers.set(method, typeof h === 'function' ? h as Handler : () => h) }
  fail(method: string, code: number, message: string) {
    this.handlers.set(method, () => { throw new EngineError(code, message) })
  }
  last(method: string) { return [...this.calls].reverse().find(c => c.method === method)! }
  count(method: string) { return this.calls.filter(c => c.method === method).length }
  emitProgress(p: DcProgress) { for (const cb of [...this.progressCbs]) cb(p) }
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
    const r = h(params, n)
    if (method === 'dc.run' && !params.transient && typeof (r as any)?.job_id === 'string') this.jobRails[(r as any).job_id] = params.rail.net
    if (!(r instanceof Promise)) return r
    return new Promise((resolve, reject) => {
      this.pending.add(reject)
      r.then(v => { this.pending.delete(reject); resolve(v) }, e => { this.pending.delete(reject); reject(e) })
    })
  }
  async view3dScene(p: SceneRequest) { return decodeScene(await this.call('view3d.scene', sceneParams(p)) as any) }
  async gndCombined(board_id: string, job_ids: string[]) { return decodeGndCombined(await this.call('dc.gnd_combined', { board_id, job_ids }) as any) }
  onNotify(_m: 'dc.progress', cb: (p: DcProgress) => void) { this.progressCbs.add(cb); return () => { this.progressCbs.delete(cb) } }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  asClient() { return this as unknown as EngineClient }
}
