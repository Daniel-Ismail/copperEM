// The browser platform's path question, answered by the in-app <PathDialog> (no window.prompt). Framework-free so the
// platform layer does not depend on React; PathDialog subscribes to it.

export interface PathRequest { id: number; message: string; initial: string }

let current: (PathRequest & { resolve: (v: string | null) => void }) | null = null
let nextId = 1
const subs = new Set<() => void>()
const notify = () => { for (const cb of [...subs]) cb() }

/** Ask for a path; resolves with the trimmed answer, or null when cancelled. A new question cancels an open one. */
export function askPath(message: string, initial = ''): Promise<string | null> {
  return new Promise((resolve) => {
    current?.resolve(null)
    current = { id: nextId++, message, initial, resolve }
    notify()
  })
}

/** Answer request `id` (null = cancel). An answer to a request that was replaced is ignored. */
export function answerPath(id: number, value: string | null): void {
  if (!current || current.id !== id) return
  const { resolve } = current
  current = null
  notify()
  const v = value?.trim()
  resolve(v ? v : null)
}

export function currentPathRequest(): PathRequest | null { return current }

export function subscribePathRequests(cb: () => void): () => void {
  subs.add(cb)
  return () => { subs.delete(cb) }
}
