// The JSON-RPC 2.0 line protocol shared by the engine client and the link client: request ids, pending calls, call
// timeouts, notifications, one close. The two clients differ only in what they call the peer, the error class they
// reject with and the notifications they route.
import type { LogLine } from './types'
import type { Transport } from './transport'

interface Pending {
  method: string
  resolve: (v: unknown) => void
  reject: (e: unknown) => void
  timer?: ReturnType<typeof setTimeout>
}

export interface RpcOptions {
  /** What the peer is called in log lines and stop messages: `engine`, `link`. */
  label: string
  /** Builds the error a call rejects with (a response error, a stop -1, a timeout -2). */
  makeError: (code: number, message: string) => Error
  onNotification: (method: string, params: any) => void
  log?: (l: LogLine) => void
  /** The level of the "<label> stopped" line for a stop nobody asked for (default `error`: the engine). */
  stopLevel?: LogLine['level']
}

export class RpcCore {
  private nextId = 1
  private pending = new Map<number, Pending>()
  private closeCbs = new Set<(reason: string) => void>()
  private _state: 'ready' | 'stopped' = 'ready'
  private stopReason = ''
  private deliberate = false // close() was called: the owner ended this client, not the peer

  constructor(private t: Transport, private o: RpcOptions) {
    t.onLine(line => this.handleLine(line))
    t.onClose(reason => this.handleClose(reason))
  }

  get state() { return this._state }

  call(method: string, params: unknown, o?: { timeoutMs?: number }): Promise<any> {
    if (this._state === 'stopped') return Promise.reject(this.o.makeError(-1, this.stopReason ? `${this.o.label} stopped: ${this.stopReason}` : `${this.o.label} stopped`))
    const id = this.nextId++
    return new Promise((resolve, reject) => {
      const entry: Pending = { method, resolve: resolve as (v: unknown) => void, reject }
      if (o?.timeoutMs !== undefined) {
        entry.timer = setTimeout(() => {
          this.pending.delete(id)
          reject(this.o.makeError(-2, `${method} timed out after ${o.timeoutMs} ms`))
        }, o.timeoutMs)
      }
      this.pending.set(id, entry)
      this.t.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }))
    })
  }

  /** Fires once when the transport closes. Returns an unsubscribe function. */
  onClose(cb: (reason: string) => void): () => void {
    this.closeCbs.add(cb)
    return () => { this.closeCbs.delete(cb) }
  }

  /** Closes the transport (the process is the owner's to end). Pending calls reject and `onClose` listeners fire. */
  close() { this.deliberate = true; this.t.close() }

  private warn(text: string) { this.o.log?.({ t: Date.now(), level: 'warn', text }) }

  private handleLine(line: string) {
    if (line.trim() === '') return // blank lines carry nothing (a line ending of a previous message, a stray CR)
    const label = this.o.label
    let msg: any
    try { msg = JSON.parse(line) } catch { this.warn(`${label} sent a non-JSON line: ${line.slice(0, 200)}`); return }
    if (msg === null || typeof msg !== 'object') { this.warn(`${label} sent a non-object line: ${line.slice(0, 200)}`); return }
    if (typeof msg.method === 'string' && msg.id === undefined) { this.o.onNotification(msg.method, msg.params); return }
    const entry = this.pending.get(msg.id)
    if (!entry) { this.warn(`response to unknown id ${String(msg.id)}`); return }
    this.pending.delete(msg.id)
    if (entry.timer) clearTimeout(entry.timer)
    if (msg.error) entry.reject(this.o.makeError(msg.error.code, msg.error.message))
    else entry.resolve(msg.result)
  }

  private handleClose(reason: string) {
    if (this._state === 'stopped') return // a transport reports its close once; a second report adds nothing
    this._state = 'stopped'
    this.stopReason = reason
    const label = this.o.label
    // The client owns the one "<label> stopped" line, for a stop nobody asked for (the reason carries the exit code).
    if (!this.deliberate) this.o.log?.({ t: Date.now(), level: this.o.stopLevel ?? 'error', text: `${label} stopped: ${reason}` })
    const all = [...this.pending.values()]
    this.pending.clear()
    for (const e of all) {
      if (e.timer) clearTimeout(e.timer)
      e.reject(this.o.makeError(-1, `${label} stopped: ${reason}`))
    }
    const cbs = [...this.closeCbs]
    this.closeCbs.clear()
    for (const cb of cbs) cb(reason)
  }
}
