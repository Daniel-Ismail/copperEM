// The Save / Discard / Cancel question before unsaved changes would be lost (I7): opening another project or board, or
// closing the window. Framework-free like pathPrompt; <UnsavedDialog> (mounted once by the app) shows it.

export type UnsavedAnswer = 'save' | 'discard' | 'cancel'
export interface UnsavedRequest { id: number; what: string }

let current: (UnsavedRequest & { resolve: (a: UnsavedAnswer) => void }) | null = null
let nextId = 1
const subs = new Set<() => void>()
const notify = () => { for (const cb of [...subs]) cb() }

/** Ask about the unsaved changes of `what` (the project or board file name). A new question cancels an open one. */
export function askUnsaved(what: string): Promise<UnsavedAnswer> {
  return new Promise((resolve) => {
    current?.resolve('cancel')
    current = { id: nextId++, what, resolve }
    notify()
  })
}

/** Answer request `id`. An answer to a request that was replaced is ignored. */
export function answerUnsaved(id: number, a: UnsavedAnswer): void {
  if (!current || current.id !== id) return
  const { resolve } = current
  current = null
  notify()
  resolve(a)
}

export function currentUnsavedRequest(): UnsavedRequest | null { return current }

export function subscribeUnsavedRequests(cb: () => void): () => void {
  subs.add(cb)
  return () => { subs.delete(cb) }
}
