import { invoke } from '@tauri-apps/api/core'
import { open, save } from '@tauri-apps/plugin-dialog'
import { listen } from '@tauri-apps/api/event'
import { appCacheDir, dirname, join } from '@tauri-apps/api/path'
import { askPath } from './pathPrompt'
import { TauriTransport } from '../engine/tauriTransport'
import { WebSocketTransport, type Transport } from '../engine/transport'

export { askPath }

export interface Platform {
  /** `openems`: the openEMS executable (the full-wave check's Locate…). */
  openFileDialog(kind: 'project' | 'board' | 'openems'): Promise<string | null>
  /**
   * Asks where to save. `touchstone`: the PDN port matrix of `ports` ports, written by the engine, which sets the
   * `.s<ports>p` extension itself (so the path comes back as typed).
   */
  saveFileDialog(kind: 'project' | 'report-html' | 'touchstone', ports?: number): Promise<string | null>
  watchFile(path: string, cb: () => void): Promise<() => void>
  printReport(htmlPath: string): Promise<void>
  /**
   * Saves a PNG image (the 3D view's Save PNG): asks where (or downloads it, in a browser) and writes it. Resolves to the
   * path or file name written, `null` when cancelled.
   */
  savePng?(png: Blob, name: string): Promise<string | null>
  /** The THIRD_PARTY_NOTICES text that ships with the app (a bundled resource); absent where there is none. */
  thirdPartyNotices?(): Promise<string>
  /**
   * Guards the window close while there are unsaved changes (I7). `dirty` says whether to ask, `subscribe` fires when it
   * may have changed, `confirm` runs Save / Discard / Cancel and resolves true to close. Returns the release function.
   */
  guardClose?(g: CloseGuard): () => void
  /** Sizes the window: `panel` small and above the other windows (beside KiCad's layout), `setup` room for the rail setup, `tree` for the power tree, `full` the workbench. */
  windowMode?(mode: WindowMode): Promise<void>
  /** The KiCad link: the link process, the hand-off from KiCad's button and the add-on install. Absent where there is none. */
  kicad?: KicadPlatform
}

export type WindowMode = 'panel' | 'setup' | 'tree' | 'full'

export interface KicadPlatform {
  /** False where the add-on install is not available (the browser): the install items are disabled from the start. */
  desktop?: boolean
  /** Starts the link process for KiCad's API `socket` and returns its transport. The webview never passes or sees a token. */
  startLink(socket: string, onLog?: (line: string) => void): Promise<Transport>
  /** Ends the link process started by `startLink` (the transport only detaches from it). */
  stopLink?(): Promise<void>
  /** Calls `cb` with the socket of each hand-off from KiCad's button (at start-up: the listener first, then one take). */
  onHandoff(cb: (socket: string) => void): () => void
  pluginStatus(): Promise<{ installed: string[]; targets: string[] }>
  installPlugin(): Promise<{ installed: string[] }>
  removePlugin(): Promise<{ removed: string[] }>
  /** Where live-board snapshots go: `<project dir>/.copperem/snapshots` with a project, else `<app cache dir>/snapshots`. */
  snapshotDir(projectPath: string | null): Promise<string>
}

export interface CloseGuard {
  dirty: () => boolean
  subscribe: (cb: () => void) => () => void
  confirm: () => Promise<boolean>
}

const EXT = { project: '.toml', 'report-html': '.html', png: '.png' } as const
/** A save path with its kind's extension: GTK's save dialog does not add it (I18); a typed path may lack it too. */
export function withExtension(path: string | null, kind: 'project' | 'report-html' | 'png'): string | null {
  if (!path) return null
  return path.toLowerCase().endsWith(EXT[kind]) ? path : path + EXT[kind]
}

/** `?project=` of the page, if any (the browser/dev entry also opens it on start). */
function queryProject(): string {
  return typeof location === 'undefined' ? '' : new URLSearchParams(location.search).get('project') ?? ''
}

const errText = (e: unknown) => (typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
const DESKTOP_ONLY = () => Promise.reject(new Error('desktop app only'))

/** Browser/dev KiCad link: the bridge's `/link` relays to `emsolver link` with the bridge's own KiCad environment. */
const browserKicad: KicadPlatform = {
  desktop: false,
  async startLink() {
    const u = new URL(bridgeBase())
    u.pathname = '/link'
    return new WebSocketTransport(u.toString())
  },
  onHandoff(cb) {
    const socket = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('kicad')
    let live = true
    if (socket) queueMicrotask(() => { if (live) cb(socket) })
    return () => { live = false }
  },
  pluginStatus: DESKTOP_ONLY, installPlugin: DESKTOP_ONLY, removePlugin: DESKTOP_ONLY,
  async snapshotDir(projectPath) {
    return projectPath ? `${projectPath.replace(/[\\/][^\\/]*$/, '')}/.copperem/snapshots` : '/tmp/copperem/snapshots'
  },
}

/**
 * Browser/dev platform: paths are typed into the in-app path dialog (<PathDialog>, mounted by the app); opening a
 * project is prefilled with `?project=`.
 */
export const browserPlatform: Platform = {
  kicad: browserKicad,
  openFileDialog(kind) {
    return kind === 'project' ? askPath('Open project (absolute path of the .project.toml)', queryProject())
      : kind === 'openems' ? askPath('Locate openEMS (absolute path of the openEMS executable)')
        : askPath('Open board (absolute path of the .kicad_pcb)')
  },
  async saveFileDialog(kind, ports) {
    if (kind === 'touchstone') return askPath(`Export Touchstone as (absolute path; the engine adds .s${ports ?? 'N'}p)`)
    return withExtension(await askPath(kind === 'project' ? 'Save project as (absolute path)' : 'Save report as (absolute path, .html)'), kind)
  },
  async watchFile() { return () => {} },
  /** A download: the browser asks where (or saves to its downloads folder). */
  async savePng(png, name) {
    const url = URL.createObjectURL(png)
    try {
      const a = document.createElement('a')
      a.href = url
      a.download = name
      document.body.appendChild(a)
      a.click()
      a.remove()
    } finally {
      setTimeout(() => URL.revokeObjectURL(url), 10_000)
    }
    return name
  },
  async printReport() {
    if (typeof window !== 'undefined') window.print()
  },
  /** The browser's own leave-page question: a page may not show its own dialog in beforeunload. */
  guardClose({ dirty }) {
    const onBeforeUnload = (e: BeforeUnloadEvent) => { if (dirty()) { e.preventDefault(); e.returnValue = '' } }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  },
}


/** The dev bridge's WebSocket base (`?bridge=` URL or port, default ws://127.0.0.1:8765), as the browser entry resolves it. */
function bridgeBase(): string {
  const b = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('bridge')
  return !b ? 'ws://127.0.0.1:8765' : /^\d+$/.test(b) ? `ws://127.0.0.1:${b}` : b
}

const FILTERS = {
  project: [{ name: 'CopperEM project', extensions: ['toml'] }],
  board: [{ name: 'KiCad board', extensions: ['kicad_pcb'] }],
  'report-html': [{ name: 'HTML report', extensions: ['html'] }],
  png: [{ name: 'PNG image', extensions: ['png'] }],
}

/**
 * Desktop platform (Tauri): native dialogs, the board file watch and the report print window.
 * The webview has no file system access. The Rust shell watches the board (`watch_board`: it validates the path, watches
 * the folder so rename-saves work, ignores reads, debounces 500 ms) and emits `board://changed`; this is a thin wrapper.
 */
let watchToken = 0 // the shell keeps one watch: only the newest subscription may stop it; its events carry it as `gen`

const tauriKicad: KicadPlatform = {
  desktop: true,
  async startLink(socket, onLog) { return TauriTransport.startLink(socket, { onLog }) },
  async stopLink() { await invoke('link_stop').catch(() => { /* already gone */ }) },
  onHandoff(cb) {
    // A hand-off can arrive before the webview listens: attach the listener first, then take the one that waited.
    let live = true
    const un = listen<{ socket: string }>('kicad://handoff', (e) => { if (live && typeof e.payload?.socket === 'string') cb(e.payload.socket) })
    void un.then(async () => {
      if (!live) return // unsubscribed (StrictMode's first mount): the take is destructive, leave the hand-off for the next subscriber
      try {
        const h = await invoke<{ socket: string } | null>('kicad_handoff_take')
        if (live && h && typeof h.socket === 'string') cb(h.socket)
      } catch { /* nothing waiting, or the shell is gone */ }
    }, () => { /* no event system: no hand-off */ })
    return () => { live = false; void un.then(f => f(), () => {}) }
  },
  async pluginStatus() { try { return await invoke('kicad_plugin_status') } catch (e) { throw new Error(errText(e)) } },
  async installPlugin() { try { return await invoke('kicad_plugin_install') } catch (e) { throw new Error(errText(e)) } },
  async removePlugin() { try { return await invoke('kicad_plugin_remove') } catch (e) { throw new Error(errText(e)) } },
  async snapshotDir(projectPath) {
    const base = projectPath ? await dirname(projectPath) : await appCacheDir()
    return projectPath ? join(base, '.copperem', 'snapshots') : join(base, 'snapshots')
  },
}

export const tauriPlatform: Platform = {
  kicad: tauriKicad,
  async windowMode(mode) { await invoke('window_mode', { mode }) },
  async openFileDialog(kind) {
    // the openEMS executable has no extension on Linux and macOS: no filter
    const r = await open({ multiple: false, directory: false, ...(kind === 'openems' ? {} : { filters: FILTERS[kind] }) })
    return typeof r === 'string' ? r : null
  },
  async saveFileDialog(kind, ports) {
    if (kind === 'touchstone') {
      const r = await save({ filters: [{ name: 'Touchstone', extensions: [ports ? `s${ports}p` : 'snp'] }] })
      return r || null // the engine sets the .s<ports>p extension
    }
    return withExtension(await save({ filters: FILTERS[kind] }), kind)
  },
  async watchFile(path, cb) {
    const mine = ++watchToken
    // I15: the shell tags each change with the generation of the watch that saw it; a late (debounced) event of an
    // earlier watch must not mark the newly opened board stale.
    const unlisten = await listen<{ gen?: number }>('board://changed', (e) => { if (e.payload?.gen === mine) cb() })
    try {
      await invoke('watch_board', { path, gen: mine }) // after listening: no change is missed
    } catch (e) {
      unlisten()
      throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
    }
    return () => {
      unlisten()
      if (mine === watchToken) void invoke('unwatch_board').catch(() => { /* the shell is gone: nothing left to stop */ })
    }
  },
  async printReport(htmlPath) {
    await invoke('print_report', { path: htmlPath })
  },
  /** The native save dialog, then the shell writes the bytes (`save_png`: the webview has no file system access). */
  async savePng(png, name) {
    const path = withExtension(await save({ defaultPath: name, filters: FILTERS.png }), 'png')
    if (!path) return null
    const bytes = Array.from(new Uint8Array(await png.arrayBuffer()))
    try {
      await invoke('save_png', { path, bytes })
    } catch (e) {
      throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
    }
    return path
  },
  async thirdPartyNotices() {
    try {
      return await invoke<string>('third_party_notices')
    } catch (e) {
      throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
    }
  },
  /**
   * I7: the shell holds the dirty flag; a close request while dirty is held back and sent here as
   * `app://close-requested`, and the window closes (`close_window`) only once the confirm step says so.
   */
  guardClose({ dirty, subscribe, confirm }) {
    let sent: boolean | undefined
    const push = () => {
      const d = dirty()
      if (d === sent) return
      sent = d
      void invoke('set_dirty', { dirty: d }).catch(() => { /* the shell is gone */ })
    }
    push()
    const unsub = subscribe(push)
    let asking = false
    const off = listen('app://close-requested', async () => {
      if (asking) return
      asking = true
      try { if (await confirm()) await invoke('close_window') } catch { /* the window stays open */ } finally { asking = false }
    })
    return () => { unsub(); void off.then(f => f()) }
  },
}
