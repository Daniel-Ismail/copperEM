import type { DcProgress, FullwaveProgress, LogLine, Methods, PdnProgress, Rail, SiProgress, TreeProgress } from './types'
import type { Box } from '../board/camera'
import { decodeGndCombined, decodeScene, type GndCombined, type Scene3D } from './decode'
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

/** The engine's notifications by method (docs/rpc.md). */
export interface Notifications {
  'dc.progress': DcProgress
  'pdn.progress': PdnProgress
  'pdn.fullwave.progress': FullwaveProgress
  'tree.progress': TreeProgress
  'fix.progress': TreeProgress
  'si.progress': SiProgress
}
export type NotifyMethod = keyof Notifications

export class EngineClient {
  private core: RpcCore
  private progressCbs: { [M in NotifyMethod]: Set<(p: Notifications[M]) => void> } = {
    'dc.progress': new Set(), 'pdn.progress': new Set(), 'pdn.fullwave.progress': new Set(), 'tree.progress': new Set(), 'fix.progress': new Set(), 'si.progress': new Set(),
  }

  constructor(t: Transport, log: (l: LogLine) => void = () => {}) {
    this.core = new RpcCore(t, {
      label: 'engine', log,
      makeError: (code, message) => new EngineError(code, message),
      onNotification: (m, params) => {
        const cbs = (this.progressCbs as Record<string, Set<(p: unknown) => void> | undefined>)[m]
        if (cbs) for (const cb of [...cbs]) cb(params)
      },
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

  /** The focused 3D scene of one rail, its J maps decoded. Rejects with the engine's code (1004 evicted job, 1006 over 25 MB). */
  async view3dScene(p: SceneRequest): Promise<Scene3D> {
    return decodeScene(await this.call('view3d.scene', sceneParams(p)))
  }

  /** The GND returns of `job_ids` added together (information only), maps decoded. */
  async gndCombined(board_id: string, job_ids: string[]): Promise<GndCombined> {
    return decodeGndCombined(await this.call('dc.gnd_combined', { board_id, job_ids }))
  }

  onNotify<M extends NotifyMethod>(m: M, cb: (p: Notifications[M]) => void): () => void {
    const set = this.progressCbs[m] as Set<(p: Notifications[M]) => void>
    set.add(cb)
    return () => { set.delete(cb) }
  }

  /** Fires once when the transport closes. Returns an unsubscribe function. */
  onClose(cb: (reason: string) => void): () => void { return this.core.onClose(cb) }

  /** Closes the transport (the engine process is the owner's to end). Pending calls reject and `onClose` listeners fire. */
  close() { this.core.close() }
}
