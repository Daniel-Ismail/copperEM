// The link process as a typed JSON-RPC client (docs/rpc.md "Link process"), on the same core as the EngineClient. The
// webview never holds the KiCad token: `connect` takes the socket only.
import { RpcCore } from '../engine/jsonrpc'
import type { Transport } from '../engine/transport'
import type { LogLine } from '../engine/types'
import type {
  KicadMap, LinkConnect, LinkMethods, LinkSelectionNote, LinkSnapshot, LinkStateNote, LinkStatus, Marker, SelectRequest, LinkStackupLayer,
} from './types'

/** An error response of the link: 2001 to 2007 (docs/rpc.md), -32602 for bad parameters; -1 the link process stopped, -2 a timeout. */
export class LinkError extends Error {
  code: number
  constructor(code: number, message: string) {
    super(message)
    this.name = 'LinkError'
    this.code = code
  }
}

const NONE = {} as Record<string, never>
/** Client-side bounds above the link's own (30 s for the board text, 60 s for a refill): a link process that is alive but
 * stuck must not leave Solve live board or Refill busy for good (a link failure never blocks solving). */
export const SNAPSHOT_TIMEOUT_MS = 90_000
export const REFILL_TIMEOUT_MS = 75_000

export class LinkClient {
  private core: RpcCore
  private stateCbs = new Set<(n: LinkStateNote) => void>()
  private selCbs = new Set<(n: LinkSelectionNote) => void>()

  constructor(t: Transport, log: (l: LogLine) => void = () => {}) {
    this.core = new RpcCore(t, {
      label: 'link', log, stopLevel: 'warn', // a link failure never blocks solving: a warning, not an error
      makeError: (code, message) => new LinkError(code, message),
      onNotification: (m, params) => {
        if (m === 'link.state') for (const cb of [...this.stateCbs]) cb(params)
        else if (m === 'link.selection') for (const cb of [...this.selCbs]) cb(params)
      },
    })
  }

  private call<M extends keyof LinkMethods>(m: M, p: LinkMethods[M]['params'], o?: { timeoutMs?: number }): Promise<LinkMethods[M]['result']> {
    return this.core.call(m, p, o)
  }

  get state() { return this.core.state }

  connect(socket: string, o?: { timeoutMs?: number }): Promise<LinkConnect> { return this.call('link.connect', { socket }, o) }
  status(): Promise<LinkStatus> { return this.call('link.status', NONE) }
  select(req: SelectRequest) { return this.call('link.select', req) }
  clearSelection() { return this.call('link.clear_selection', NONE) }
  disconnect() { return this.call('link.disconnect', NONE) }
  snapshot(dir: string): Promise<LinkSnapshot> { return this.call('link.snapshot', { dir }, { timeoutMs: SNAPSHOT_TIMEOUT_MS }) }
  boardHash() { return this.call('link.board_hash', NONE) }
  refill() { return this.call('link.refill', NONE, { timeoutMs: REFILL_TIMEOUT_MS }) }
  netclasses() { return this.call('link.netclasses', NONE) }
  stackup(): Promise<{ layers: LinkStackupLayer[] }> { return this.call('link.stackup', NONE) }
  /** `shown: false`: KiCad's board is no longer the one that was solved, and nothing was drawn. */
  showMap(map: KicadMap) { return this.call('link.map.show', map, { timeoutMs: SNAPSHOT_TIMEOUT_MS }) }
  clearMap() { return this.call('link.map.clear', NONE) }
  placeMarkers(markers: Marker[]) { return this.call('link.markers.place', { markers }) }
  clearMarkers() { return this.call('link.markers.clear', NONE) }

  onState(cb: (n: LinkStateNote) => void): () => void { this.stateCbs.add(cb); return () => { this.stateCbs.delete(cb) } }
  onSelection(cb: (n: LinkSelectionNote) => void): () => void { this.selCbs.add(cb); return () => { this.selCbs.delete(cb) } }
  /** Fires once when the link process ends (or the transport closes). */
  onClose(cb: (reason: string) => void): () => void { return this.core.onClose(cb) }
  /** Detaches from the link process. */
  close() { this.core.close() }
}
