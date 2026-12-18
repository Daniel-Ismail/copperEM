// User Timing marks of the 3D view: the scene asked for, its payload in, the scene built, its first frame drawn. Plain
// `performance.mark` entries, so every build (the desktop app included, where the DEV-only hooks are absent) exposes
// them; the desktop acceptance run reads them to record the timings of spec §5.2. Each name keeps only its latest mark.

export type Mark3d = 'request' | 'payload' | 'build' | 'first-frame'
const PREFIX = 'view3d:'

export function mark3d(name: Mark3d, detail?: unknown): void {
  if (typeof performance === 'undefined' || typeof performance.mark !== 'function') return
  performance.clearMarks(PREFIX + name)
  performance.mark(PREFIX + name, detail === undefined ? undefined : { detail })
}

/** The latest mark of each name: its time (ms, performance.now() clock) and detail. */
export function marks3d(): Partial<Record<Mark3d, { at: number; detail: unknown }>> {
  const out: Partial<Record<Mark3d, { at: number; detail: unknown }>> = {}
  for (const e of performance.getEntriesByType('mark')) {
    if (e.name.startsWith(PREFIX)) out[e.name.slice(PREFIX.length) as Mark3d] = { at: e.startTime, detail: (e as PerformanceMark).detail }
  }
  return out
}
