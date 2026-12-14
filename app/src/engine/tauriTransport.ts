// The engine sidecar as a Transport (Task 17, R66). The Rust side (src-tauri/src/proc.rs) owns the process. A transport
// belongs to ONE engine generation: it creates a tauri::ipc::Channel, asks Rust to start the engine with it
// (`engine_start` / `engine_restart` answer with the generation) and binds to that generation for `engine_send`. Everything
// the engine says comes through that channel, in order: JSON messages `{kind: 'line' | 'log' | 'exit', gen, ...}` and, for a
// stdout line of 64 KiB or more (a dc.result or board.geometry of a real board: tens of MB), the line's raw UTF-8 bytes as an
// ArrayBuffer, which Tauri fetches over its IPC protocol instead of evaluating it as script.
import { Channel, invoke } from '@tauri-apps/api/core'
import type { LogLine } from './types'
import type { Transport } from './transport'

type Kind = 'line' | 'log' | 'exit'
interface Ev { kind: Kind; gen?: number; line?: string; code?: number | null; reason?: string }
type Msg = ArrayBuffer | Ev

const errText = (e: unknown) => (typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
const utf8 = new TextDecoder('utf-8')
/** stderr lines held by the log relay before the solver log exists. */
const EARLY_MAX = 2000

export class TauriTransport implements Transport {
  private lineCbs = new Set<(l: string) => void>()
  private closeCbs = new Set<(r: string) => void>()
  private logCbs = new Set<(l: string) => void>()
  /** Messages that arrived before the generation was known: dispatched, in order, at the bind. */
  private early: Ev[] = []
  private gen: number | null = null
  private closed = false
  private closeReason = ''
  private sendCmd = 'engine_send'
  private label = 'engine'

  private constructor() {}

  /**
   * Starts (`engine_start`) or replaces (`engine_restart`) the engine and returns the transport bound to its generation.
   * The channel exists before the command, so no output is missed; `onLog` receives its stderr from the first line.
   * A spawn failure rejects with Rust's message (`Engine could not start: …`).
   */
  static async start(cmd: 'engine_start' | 'engine_restart', o: { onLog?: (line: string) => void } = {}): Promise<TauriTransport> {
    return TauriTransport.startProcess(cmd, {}, { ...o, sendCmd: 'engine_send', label: 'engine' })
  }

  /**
   * The link process (`link_start {channel, socket}`, `link_send`): same channel, generation and framing as the engine's.
   * `socket` is KiCad's API socket; Rust decides whether the link gets the token (only for the hand-off socket).
   */
  static startLink(socket: string, o: { onLog?: (line: string) => void } = {}): Promise<TauriTransport> {
    return TauriTransport.startProcess('link_start', { socket }, { ...o, sendCmd: 'link_send', label: 'link' })
  }

  private static async startProcess(
    cmd: string, args: Record<string, unknown>, o: { onLog?: (line: string) => void; sendCmd: string; label: string },
  ): Promise<TauriTransport> {
    const t = new TauriTransport()
    t.sendCmd = o.sendCmd
    t.label = o.label
    if (o.onLog) t.logCbs.add(o.onLog)
    const channel = new Channel<Msg>((m) => t.handle(m))
    try {
      t.bind(await invoke<number>(cmd, { channel, ...args }))
    } catch (e) {
      t.closed = true // nothing of a failed start is delivered
      throw new Error(errText(e))
    }
    return t
  }

  private bind(gen: number) {
    this.gen = gen
    for (const ev of this.early.splice(0)) this.dispatch(ev)
  }

  private handle(m: Msg) {
    if (this.closed) return
    // a JSON message has a kind; anything else is the bytes of a big stdout line (no instanceof: realms differ in tests)
    const ev: Ev = typeof (m as Ev).kind === 'string' ? m as Ev : { kind: 'line', line: utf8.decode(m as ArrayBuffer) }
    if (this.gen === null) { this.early.push(ev); return }
    this.dispatch(ev)
  }

  private dispatch(ev: Ev) {
    if (this.closed) return
    if (ev.kind === 'line') for (const cb of [...this.lineCbs]) cb(ev.line ?? '')
    else if (ev.kind === 'log') for (const cb of [...this.logCbs]) cb(ev.line ?? '')
    else this.fireClose(ev.code === null || ev.code === undefined ? ev.reason ?? `${this.label} exited` : `${this.label} exited (code ${ev.code})`)
  }

  private fireClose(reason: string) {
    if (this.closed) return
    this.closed = true
    this.closeReason = reason
    for (const cb of [...this.closeCbs]) cb(reason)
  }

  send(line: string) {
    if (this.closed || this.gen === null) return
    invoke(this.sendCmd, { gen: this.gen, line }).catch((e: unknown) => this.fireClose(errText(e)))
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
  /** Detaches from the engine's channel and reports the close. It does not kill the process: `engine_restart` does that. */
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
