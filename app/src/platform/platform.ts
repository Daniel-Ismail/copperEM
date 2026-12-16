import { invoke } from '@tauri-apps/api/core'
import { open, save } from '@tauri-apps/plugin-dialog'
import { listen } from '@tauri-apps/api/event'
import { askPath } from './pathPrompt'

export { askPath }

export interface Platform {
  openFileDialog(kind: 'project' | 'board'): Promise<string | null>
  saveFileDialog(kind: 'project' | 'report-html'): Promise<string | null>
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

/**
 * Browser/dev platform: paths are typed into the in-app path dialog (<PathDialog>, mounted by the app); opening a
 * project is prefilled with `?project=`.
 */
export const browserPlatform: Platform = {
  openFileDialog(kind) {
    return kind === 'project'
      ? askPath('Open project (absolute path of the .project.toml)', queryProject())
      : askPath('Open board (absolute path of the .kicad_pcb)')
  },
  async saveFileDialog(kind) {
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

export const tauriPlatform: Platform = {
  async openFileDialog(kind) {
    const r = await open({ multiple: false, directory: false, filters: FILTERS[kind] })
    return typeof r === 'string' ? r : null
  },
  async saveFileDialog(kind) {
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
