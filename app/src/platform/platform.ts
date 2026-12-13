import { invoke } from '@tauri-apps/api/core'
import { open, save } from '@tauri-apps/plugin-dialog'
import { watchImmediate } from '@tauri-apps/plugin-fs'
import { askPath } from './pathPrompt'

export { askPath }

export interface Platform {
  openFileDialog(kind: 'project' | 'board'): Promise<string | null>
  saveFileDialog(kind: 'project' | 'report-html'): Promise<string | null>
  watchFile(path: string, cb: () => void): Promise<() => void>
  printReport(htmlPath: string): Promise<void>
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

const WATCH_DEBOUNCE_MS = 500
const sepIndex = (p: string) => Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'))

/**
 * Desktop platform (Tauri): native dialogs, a file watch and the report print window.
 * The watch is on the file's parent folder, not the file: KiCad and most editors save by writing a temporary file and
 * renaming it over the original, which ends an inotify watch on the old inode. Events are filtered to the file itself.
 */
export const tauriPlatform: Platform = {
  async openFileDialog(kind) {
    const r = await open({ multiple: false, directory: false, filters: FILTERS[kind] })
    return typeof r === 'string' ? r : null
  },
  async saveFileDialog(kind) {
    return (await save({ filters: FILTERS[kind] })) ?? null
  },
  async watchFile(path, cb) {
    // Dialog-picked paths are already in the fs scope; a board referenced from a project file is not, so the shell grants
    // read-only watch access to that one folder (see allow_watch in src-tauri/src/lib.rs).
    await invoke('allow_watch', { path })
    const i = sepIndex(path)
    const dir = path.slice(0, i <= 0 ? i + 1 : i)
    let timer: ReturnType<typeof setTimeout> | undefined
    const stop = await watchImmediate(dir, (e) => {
      if (!e.paths.includes(path)) return
      clearTimeout(timer)
      timer = setTimeout(cb, WATCH_DEBOUNCE_MS)
    }, { recursive: false })
    return () => { clearTimeout(timer); stop() }
  },
  async printReport(htmlPath) {
    await invoke('print_report', { path: htmlPath })
  },
}
