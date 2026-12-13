export interface Transport {
  send(line: string): void
  onLine(cb: (line: string) => void): () => void
  onClose(cb: (reason: string) => void): () => void
  close(): void
}

/** One JSON object per WebSocket text message (the dev bridge relays lines). */
export class WebSocketTransport implements Transport {
  private ws: WebSocket
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private queue: string[] = []
  private closed = false

  constructor(url: string) {
    this.ws = new WebSocket(url)
    this.ws.onopen = () => {
      for (const l of this.queue) this.ws.send(l)
      this.queue = []
    }
    this.ws.onmessage = (ev: MessageEvent) => {
      const text = typeof ev.data === 'string' ? ev.data : String(ev.data)
      for (const cb of [...this.lineCbs]) cb(text)
    }
    this.ws.onclose = (ev: CloseEvent) => this.fireClose(ev.reason || `closed (${ev.code})`)
    this.ws.onerror = () => { /* onclose follows */ }
  }

  private fireClose(reason: string) {
    if (this.closed) return
    this.closed = true
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  send(line: string) {
    if (this.closed) return
    if (this.ws.readyState === 0) this.queue.push(line)
    else this.ws.send(line)
  }
  onLine(cb: (line: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  onClose(cb: (reason: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  close() {
    this.ws.close()
    this.fireClose('closed by client')
  }
}

/** A transport that never opened: the engine could not be started. It reports `reason` as its close as soon as it is closed. */
export class ClosedTransport implements Transport {
  private closeCbs = new Set<(r: string) => void>()
  constructor(private reason: string) {}
  send() { /* nobody to hear it */ }
  onLine() { return () => {} }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  close() {
    const cbs = [...this.closeCbs]
    this.closeCbs.clear()
    for (const cb of cbs) cb(this.reason)
  }
}
