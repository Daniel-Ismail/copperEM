import type { DcProgress, LogLine, Methods, Rail } from './types'
import type { Box } from '../board/camera'
import { decodeGndCombined, decodeScene, type GndCombined, type Scene3D } from './decode'
import { ClosedTransport, type Transport } from './transport'

export class EngineError extends Error {
  code: number
  constructor(code: number, message: string) {
    super(message)
    this.name = 'EngineError'
    this.code = code
  }
}

/** What the app asks `view3d.scene` for: the region as a board-mm box (sent as `[x0, y0, x1, y1]`). */
export interface SceneRequest { board_id: string; rail: Rail; region_mm?: Box; dc_job_id?: string }

/** The wire params of `view3d.scene`: absent keys stay absent (the engine reads absent as whole rail / no job). */
export function sceneParams(p: SceneRequest): Methods['view3d.scene']['params'] {
  const r = p.region_mm
  return {
    board_id: p.board_id, rail: p.rail,
    ...(r ? { region_mm: [r.x0, r.y0, r.x1, r.y1] as [number, number, number, number] } : {}),
    ...(p.dc_job_id !== undefined ? { dc_job_id: p.dc_job_id } : {}),
  }
}

interface Pending {
  resolve: (v: unknown) => void
  reject: (e: unknown) => void
  timer?: ReturnType<typeof setTimeout>
}

export class EngineClient {
  private nextId = 1
  private pending = new Map<number, Pending>()
  private progressCbs = new Set<(p: DcProgress) => void>()
  private closeCbs = new Set<(reason: string) => void>()
  private _state: 'ready' | 'stopped' = 'ready'
  private stopReason = ''
  private deliberate = false // close() was called: the owner ended this client (restart, quit), not the engine

  constructor(private t: Transport, private log: (l: LogLine) => void = () => {}) {
    t.onLine(line => this.handleLine(line))
    t.onClose(reason => this.handleClose(reason))
  }

  /** A client for an engine that could not be started: already stopped, every call rejects with `reason`. */
  static stopped(reason: string): EngineClient {
    const c = new EngineClient(new ClosedTransport(reason))
    c.close()
    return c
  }

  get state() { return this._state }

  call<M extends keyof Methods>(
    m: M, p: Methods[M]['params'], o?: { timeoutMs?: number },
  ): Promise<Methods[M]['result']> {
    if (this._state === 'stopped') return Promise.reject(new EngineError(-1, this.stopReason ? `engine stopped: ${this.stopReason}` : 'engine stopped'))
    const id = this.nextId++
    return new Promise((resolve, reject) => {
      const entry: Pending = { resolve: resolve as (v: unknown) => void, reject }
      if (o?.timeoutMs !== undefined) {
        entry.timer = setTimeout(() => {
          this.pending.delete(id)
          reject(new EngineError(-2, `${m} timed out after ${o.timeoutMs} ms`))
        }, o.timeoutMs)
      }
      this.pending.set(id, entry)
      this.t.send(JSON.stringify({ jsonrpc: '2.0', id, method: m, params: p }))
    })
  }

  /** The focused 3D scene of one rail, its J maps decoded. Rejects with the engine's code (1004 evicted job, 1006 over 25 MB). */
  async view3dScene(p: SceneRequest): Promise<Scene3D> {
    return decodeScene(await this.call('view3d.scene', sceneParams(p)))
  }

  /** The GND returns of `job_ids` added together (information only), maps decoded. */
  async gndCombined(board_id: string, job_ids: string[]): Promise<GndCombined> {
    return decodeGndCombined(await this.call('dc.gnd_combined', { board_id, job_ids }))
  }

  onNotify(m: 'dc.progress', cb: (p: DcProgress) => void): () => void {
    void m
    this.progressCbs.add(cb)
    return () => { this.progressCbs.delete(cb) }
  }

  /** Fires once when the transport closes. Returns an unsubscribe function. */
  onClose(cb: (reason: string) => void): () => void {
    this.closeCbs.add(cb)
    return () => { this.closeCbs.delete(cb) }
  }

  /** Closes the transport (the engine process is the owner's to end). Pending calls reject and `onClose` listeners fire. */
  close() { this.deliberate = true; this.t.close() }

  private warn(text: string) { this.log({ t: Date.now(), level: 'warn', text }) }

  private handleLine(line: string) {
    if (line.trim() === '') return // blank lines carry nothing (a line ending of a previous message, a stray CR)
    let msg: any
    try { msg = JSON.parse(line) } catch { this.warn(`engine sent a non-JSON line: ${line.slice(0, 200)}`); return }
    if (msg === null || typeof msg !== 'object') { this.warn(`engine sent a non-object line: ${line.slice(0, 200)}`); return }
    if (typeof msg.method === 'string' && msg.id === undefined) {
      if (msg.method === 'dc.progress') for (const cb of [...this.progressCbs]) cb(msg.params)
      return
    }
    const entry = this.pending.get(msg.id)
    if (!entry) { this.warn(`response to unknown id ${String(msg.id)}`); return }
    this.pending.delete(msg.id)
    if (entry.timer) clearTimeout(entry.timer)
    if (msg.error) entry.reject(new EngineError(msg.error.code, msg.error.message))
    else entry.resolve(msg.result)
  }

  private handleClose(reason: string) {
    if (this._state === 'stopped') return // a transport reports its close once; a second report adds nothing
    this._state = 'stopped'
    this.stopReason = reason
    // The client owns the one "engine stopped" line, for a stop nobody asked for (the reason carries the exit code).
    if (!this.deliberate) this.log({ t: Date.now(), level: 'error', text: `engine stopped: ${reason}` })
    const all = [...this.pending.values()]
    this.pending.clear()
    for (const e of all) {
      if (e.timer) clearTimeout(e.timer)
      e.reject(new EngineError(-1, `engine stopped: ${reason}`))
    }
    const cbs = [...this.closeCbs]
    this.closeCbs.clear()
    for (const cb of cbs) cb(reason)
  }
}
