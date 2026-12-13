export interface Platform {
  openFileDialog(kind: 'project' | 'board'): Promise<string | null>
  saveFileDialog(kind: 'project' | 'report-html'): Promise<string | null>
  watchFile(path: string, cb: () => void): Promise<() => void>
  printReport(htmlPath: string): Promise<void>
}

/**
 * The browser's path prompt. A stub on window.prompt: Task 16 replaces this single
 * function with an in-app prompt that resolves when the user answers.
 */
export function askPath(message: string, initial = ''): Promise<string | null> {
  const v = typeof window !== 'undefined' && typeof window.prompt === 'function' ? window.prompt(message, initial) : null
  return Promise.resolve(v && v.trim() ? v.trim() : null)
}

/** Browser/dev platform: `?project=<abs path>` supplies the first project, otherwise ask for a path. */
export const browserPlatform: Platform = {
  async openFileDialog(kind) {
    if (typeof location !== 'undefined') {
      const q = new URLSearchParams(location.search).get('project')
      if (q && kind === 'project') return q
    }
    return askPath(`Path of the ${kind} file`)
  },
  saveFileDialog(kind) {
    return askPath(kind === 'project' ? 'Save project as (absolute path)' : 'Save report as (absolute path, .html)')
  },
  async watchFile() { return () => {} },
  async printReport() {
    if (typeof window !== 'undefined') window.print()
  },
}
