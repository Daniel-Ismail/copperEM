import type { Transport } from './transport'

/** In-memory transport for tests. */
export class FakeTransport implements Transport {
  sent: any[] = []
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  send(line: string) { this.sent.push(JSON.parse(line)) }
  onLine(cb: (l: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  onClose(cb: (r: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  close(reason = 'closed') { for (const cb of [...this.closeCbs]) cb(reason) }
  emitRaw(line: string) { for (const cb of [...this.lineCbs]) cb(line) }
  emit(obj: unknown) { this.emitRaw(JSON.stringify(obj)) }
  reply(obj: unknown) { this.emit({ jsonrpc: '2.0', ...(obj as object) }) }
}
