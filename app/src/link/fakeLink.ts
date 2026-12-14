import type { Transport } from '../engine/transport'

type Handler = (params: any) => unknown
const HANG = Symbol('hang')

/** An in-memory link process: speaks the link protocol (docs/rpc.md "Link process") as a Transport, for tests. */
export class FakeLink implements Transport {
  sent: { id?: number; method: string; params: any }[] = []
  private handlers = new Map<string, Handler>()
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private closed = false

  constructor() {
    this.on('link.connect', () => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb', project_dir: '/p' } }))
    this.on('link.status', () => ({ state: 'linked', unsupported: [] }))
    this.on('link.disconnect', () => ({}))
  }

  /** Scripts a method: a function of the params (it may return a promise), or a value. A thrown `{code, message}` becomes the error response. */
  on(method: string, h: unknown | Handler) { this.handlers.set(method, typeof h === 'function' ? h as Handler : () => h) }
  /** The method never answers (a frozen link). */
  hang(method: string) { this.on(method, () => HANG) }
  fail(method: string, code: number, message: string) { this.on(method, () => { throw { code, message } }) }
  /** A new link process with the same scripts (a restarted link). */
  fork() { const l = new FakeLink(); l.handlers = new Map(this.handlers); return l }
  count(method: string) { return this.sent.filter(m => m.method === method).length }

  send(line: string) {
    const req = JSON.parse(line)
    this.sent.push({ id: req.id, method: req.method, params: req.params })
    queueMicrotask(async () => {
      if (this.closed) return
      const h = this.handlers.get(req.method)
      try {
        if (!h) throw { code: -32601, message: `unknown method ${req.method}` }
        let r = h(req.params)
        if (r instanceof Promise) r = await r // a handler may answer later (a slow KiCad call)
        if (this.closed) return
        if (r === HANG) return
        this.emit({ jsonrpc: '2.0', id: req.id, result: r })
      } catch (e: any) {
        this.emit({ jsonrpc: '2.0', id: req.id, error: { code: e.code ?? -32603, message: e.message ?? String(e) } })
      }
    })
  }
  onLine(cb: (l: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  close() { this.exit('closed by client') }

  private emit(obj: unknown) { for (const cb of [...this.lineCbs]) cb(JSON.stringify(obj)) }
  notify(method: string, params: unknown) { this.emit({ jsonrpc: '2.0', method, params }) }
  /** The link process ends (crash or exit). */
  exit(reason = 'link exited (code 1)') {
    if (this.closed) return
    this.closed = true
    for (const cb of [...this.closeCbs]) cb(reason)
  }
}
