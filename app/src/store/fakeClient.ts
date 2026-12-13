import { EngineError, type EngineClient } from '../engine/rpc'
import type { DcProgress } from '../engine/types'

type Handler = (params: any, n: number) => unknown

/** Scripted EngineClient stand-in for store tests. */
export class FakeClient {
  calls: { method: string; params: any }[] = []
  state: 'ready' | 'stopped' = 'ready'
  private handlers = new Map<string, Handler>()
  private progressCbs = new Set<(p: DcProgress) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private counts = new Map<string, number>()

  on(method: string, h: unknown | Handler) { this.handlers.set(method, typeof h === 'function' ? h as Handler : () => h) }
  fail(method: string, code: number, message: string) {
    this.handlers.set(method, () => { throw new EngineError(code, message) })
  }
  last(method: string) { return [...this.calls].reverse().find(c => c.method === method)! }
  count(method: string) { return this.calls.filter(c => c.method === method).length }
  emitProgress(p: DcProgress) { for (const cb of [...this.progressCbs]) cb(p) }
  close(reason = 'exit 1') {
    this.state = 'stopped'
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  async call(method: string, params: any) {
    if (this.state === 'stopped') throw new EngineError(-1, 'engine stopped')
    this.calls.push({ method, params })
    const n = (this.counts.get(method) ?? 0) + 1
    this.counts.set(method, n)
    const h = this.handlers.get(method)
    if (!h) throw new Error(`FakeClient: no script for ${method}`)
    return h(params, n)
  }
  onNotify(_m: 'dc.progress', cb: (p: DcProgress) => void) { this.progressCbs.add(cb); return () => { this.progressCbs.delete(cb) } }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  asClient() { return this as unknown as EngineClient }
}
