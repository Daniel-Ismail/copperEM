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
