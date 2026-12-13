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
  /** The THIRD_PARTY_NOTICES text that ships with the app (a bundled resource); absent where there is none. */
  thirdPartyNotices?(): Promise<string>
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
  saveFileDialog(kind) {
    return askPath(kind === 'project' ? 'Save project as (absolute path)' : 'Save report as (absolute path, .html)')
  },
  async watchFile() { return () => {} },
  async printReport() {
    if (typeof window !== 'undefined') window.print()
  },
}

const FILTERS = {
  project: [{ name: 'CopperEM project', extensions: ['toml'] }],
  board: [{ name: 'KiCad board', extensions: ['kicad_pcb'] }],
  'report-html': [{ name: 'HTML report', extensions: ['html'] }],
}

/**
 * Desktop platform (Tauri): native dialogs, the board file watch and the report print window.
 * The webview has no file system access. The Rust shell watches the board (`watch_board`: it validates the path, watches
 * the folder so rename-saves work, ignores reads, debounces 500 ms) and emits `board://changed`; this is a thin wrapper.
 */
let watchToken = 0 // the shell keeps one watch: only the newest subscription may stop it

export const tauriPlatform: Platform = {
  async openFileDialog(kind) {
    const r = await open({ multiple: false, directory: false, filters: FILTERS[kind] })
    return typeof r === 'string' ? r : null
  },
  async saveFileDialog(kind) {
    return (await save({ filters: FILTERS[kind] })) ?? null
  },
  async watchFile(path, cb) {
    const unlisten = await listen('board://changed', () => cb()) // before the watch starts: no change is missed
    const mine = ++watchToken
    try {
      await invoke('watch_board', { path })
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
  async thirdPartyNotices() {
    try {
      return await invoke<string>('third_party_notices')
    } catch (e) {
      throw new Error(typeof e === 'string' ? e : e instanceof Error ? e.message : String(e))
    }
  },
}
