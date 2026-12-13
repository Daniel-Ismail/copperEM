// The engine sidecar as a Transport (Task 17). The Rust side (src-tauri/src/engine.rs) owns the process: stdout lines
// arrive as `engine://line`, stderr lines as `engine://log`, the exit as `engine://exit {code}`; `engine_send` writes a line
// to its stdin. A transport belongs to ONE engine process: after a restart a new transport is created and the old one closed.
import { invoke } from '@tauri-apps/api/core'
import { listen, type UnlistenFn } from '@tauri-apps/api/event'
import type { LogLine } from './types'
import type { Transport } from './transport'

export class TauriTransport implements Transport {
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private unlisten: UnlistenFn[] = []
  private closed = false

  private constructor() {}

  /** Subscribes to the engine events first (so no line can be missed), then returns the transport. */
  static async create(): Promise<TauriTransport> {
    const t = new TauriTransport()
    try {
      t.unlisten.push(
        await listen<string>('engine://line', e => { for (const cb of [...t.lineCbs]) cb(e.payload) }),
        await listen<{ code: number | null }>('engine://exit', e => {
          const code = e.payload?.code
          t.fireClose(code === null || code === undefined ? 'engine exited' : `engine exited (code ${code})`)
        }),
      )
    } catch (e) { t.dropListeners(); throw e }
    return t
  }

  private dropListeners() {
    for (const u of this.unlisten.splice(0)) u()
  }

  private fireClose(reason: string) {
    if (this.closed) return
    this.closed = true
    this.dropListeners()
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  send(line: string) {
    if (this.closed) return
    invoke('engine_send', { line }).catch((e: unknown) => this.fireClose(typeof e === 'string' ? e : e instanceof Error ? e.message : String(e)))
  }
  onLine(cb: (line: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  onClose(cb: (reason: string) => void) { this.closeCbs.add(cb); return () => { this.closeCbs.delete(cb) } }
  /** Detaches from the engine events and reports the close. It does not kill the process: `engine_restart` does that. */
  close() { this.fireClose('closed by client') }
}

/** stderr lines that start with `Traceback` or `ERROR` are errors in the solver log; everything else is information. */
export function engineLogLevel(line: string): LogLine['level'] {
  return /^(Traceback|ERROR)/.test(line) ? 'error' : 'info'
}

/** Forwards the engine's stderr (`engine://log`) to the solver log. Resolves with the stop function. */
export async function attachEngineLog(logLine: (level: LogLine['level'], text: string) => void): Promise<() => void> {
  return listen<string>('engine://log', e => logLine(engineLogLevel(e.payload), e.payload))
}
