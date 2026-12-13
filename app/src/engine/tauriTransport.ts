// The engine sidecar as a Transport (Task 17). The Rust side (src-tauri/src/engine.rs) owns the process. Every spawn has a
// generation number and every event carries it: `engine://line {gen, line}` (stdout), `engine://log {gen, line}` (stderr),
// `engine://exit {gen, code, reason?}`. A transport belongs to ONE generation: it listens first, asks Rust to start the engine
// (`engine_start` / `engine_restart` answer with the generation), binds to it, and ignores every other generation.
import { invoke } from '@tauri-apps/api/core'
import { listen, type UnlistenFn } from '@tauri-apps/api/event'
import type { LogLine } from './types'
import type { Transport } from './transport'

type Kind = 'line' | 'log' | 'exit'
interface Ev { kind: Kind; gen: number; line?: string; code?: number | null; reason?: string }
/** Events seen before the generation is known are held (bounded) and replayed for the right generation at the bind. */
const EARLY_MAX = 2000

const errText = (e: unknown) => (typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))

export class TauriTransport implements Transport {
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private logCbs = new Set<(l: string) => void>()
  private unlisten: UnlistenFn[] = []
  private early: Ev[] = []
  private gen: number | null = null
  private closed = false
  private closeReason = ''

  private constructor() {}

  /**
   * Starts (`engine_start`) or replaces (`engine_restart`) the engine and returns the transport bound to its generation.
   * The listeners are attached before the command, so no output is missed; `onLog` receives its stderr from the first line.
   * A spawn failure rejects with Rust's message (`Engine could not start: …`).
   */
  static async start(cmd: 'engine_start' | 'engine_restart', o: { onLog?: (line: string) => void } = {}): Promise<TauriTransport> {
    const t = new TauriTransport()
    if (o.onLog) t.logCbs.add(o.onLog)
    try {
      const sub = (kind: Kind) => async (e: { payload: { gen: number; line?: string; code?: number | null; reason?: string } }) => { t.handle({ kind, ...e.payload }) }
      t.unlisten.push(
        await listen('engine://line', sub('line')),
        await listen('engine://log', sub('log')),
        await listen('engine://exit', sub('exit')),
      )
      t.bind(await invoke<number>(cmd))
    } catch (e) {
      t.dropListeners()
      throw new Error(errText(e))
    }
    return t
  }

  private bind(gen: number) {
    this.gen = gen
    const early = this.early.splice(0)
    for (const ev of early) if (ev.gen === gen) this.dispatch(ev)
  }

  private handle(ev: Ev) {
    if (this.closed) return
    if (this.gen === null) { if (this.early.length < EARLY_MAX) this.early.push(ev); return }
    if (ev.gen !== this.gen) return
    this.dispatch(ev)
  }

  private dispatch(ev: Ev) {
    if (ev.kind === 'line') for (const cb of [...this.lineCbs]) cb(ev.line ?? '')
    else if (ev.kind === 'log') for (const cb of [...this.logCbs]) cb(ev.line ?? '')
    else this.fireClose(ev.code === null || ev.code === undefined ? ev.reason ?? 'engine exited' : `engine exited (code ${ev.code})`)
  }

  private dropListeners() {
    for (const u of this.unlisten.splice(0)) u()
  }

  private fireClose(reason: string) {
    if (this.closed) return
    this.closed = true
    this.closeReason = reason
    this.dropListeners()
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  send(line: string) {
    if (this.closed || this.gen === null) return
    invoke('engine_send', { gen: this.gen, line }).catch((e: unknown) => this.fireClose(errText(e)))
  }
  onLine(cb: (line: string) => void) { this.lineCbs.add(cb); return () => { this.lineCbs.delete(cb) } }
  /** stderr lines of this generation. */
  onLog(cb: (line: string) => void) { this.logCbs.add(cb); return () => { this.logCbs.delete(cb) } }
  /** A transport that is already closed (the engine died during start-up) reports it to a late subscriber too. */
  onClose(cb: (reason: string) => void) {
    if (this.closed) { queueMicrotask(() => cb(this.closeReason)); return () => {} }
    this.closeCbs.add(cb)
    return () => { this.closeCbs.delete(cb) }
  }
  /** Detaches from the engine events and reports the close. It does not kill the process: `engine_restart` does that. */
  close() { this.fireClose('closed by client') }
}

/** stderr lines that start with `Traceback` or `ERROR` are errors in the solver log; everything else is information. */
export function engineLogLevel(line: string): LogLine['level'] {
  return /^(Traceback|ERROR)/.test(line) ? 'error' : 'info'
}

/**
 * Carries engine stderr to the solver log across the gap before the store exists (the first engine starts before the
 * store is created): lines are held until `attach` gives the log, then forwarded as they come.
 */
export function createLogRelay() {
  let sink: ((level: LogLine['level'], text: string) => void) | null = null
  const held: string[] = []
  const heldLogs: LogLine[] = []
  return {
    push(line: string) {
      if (sink) sink(engineLogLevel(line), line)
      else if (held.length < EARLY_MAX) held.push(line)
    },
    /** The sink for an `EngineClient`'s own log lines (non-JSON line, unknown id, "engine stopped"): same destination. */
    pushLog: (l: LogLine) => {
      if (sink) sink(l.level, l.text)
      else if (heldLogs.length < EARLY_MAX) heldLogs.push(l)
    },
    attach(logLine: (level: LogLine['level'], text: string) => void) {
      sink = logLine
      for (const l of held.splice(0)) logLine(engineLogLevel(l), l)
      for (const l of heldLogs.splice(0)) logLine(l.level, l.text)
    },
  }
}
