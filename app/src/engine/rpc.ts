import type { DcProgress, LogLine, Methods } from './types'
import { ClosedTransport, type Transport } from './transport'
import { RpcCore } from './jsonrpc'

export class EngineError extends Error {
  code: number
  constructor(code: number, message: string) {
    super(message)
    this.name = 'EngineError'
    this.code = code
  }
}

export class EngineClient {
  private core: RpcCore
  private progressCbs = new Set<(p: DcProgress) => void>()

  constructor(t: Transport, log: (l: LogLine) => void = () => {}) {
    this.core = new RpcCore(t, {
      label: 'engine', log,
      makeError: (code, message) => new EngineError(code, message),
      onNotification: (m, params) => { if (m === 'dc.progress') for (const cb of [...this.progressCbs]) cb(params) },
    })
  }

  /** A client for an engine that could not be started: already stopped, every call rejects with `reason`. */
  static stopped(reason: string): EngineClient {
    const c = new EngineClient(new ClosedTransport(reason))
    c.close()
    return c
  }

  get state() { return this.core.state }

  call<M extends keyof Methods>(
    m: M, p: Methods[M]['params'], o?: { timeoutMs?: number },
  ): Promise<Methods[M]['result']> {
    return this.core.call(m, p, o)
  }

  onNotify(m: 'dc.progress', cb: (p: DcProgress) => void): () => void {
    void m
    this.progressCbs.add(cb)
    return () => { this.progressCbs.delete(cb) }
  }

  /** Fires once when the transport closes. Returns an unsubscribe function. */
  onClose(cb: (reason: string) => void): () => void { return this.core.onClose(cb) }

  /** Closes the transport (the engine process is the owner's to end). Pending calls reject and `onClose` listeners fire. */
  close() { this.core.close() }
}
