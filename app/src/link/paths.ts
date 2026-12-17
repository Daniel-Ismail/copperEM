// Board path comparison for the KiCad link. Paths come from KiCad (its OS) and from the app (the user's file dialog).

/** A Windows path by its shape: a drive letter (`C:\x`, `c:/x`) or a UNC prefix (`\\host\share`). */
export function looksWindows(p: string): boolean {
  return /^[A-Za-z]:([\\/]|$)/.test(p) || p.startsWith('\\\\')
}

/** Separators as `/`, trailing separators removed (the root stays). */
export function normalizePath(p: string): string {
  const s = p.replace(/\\/g, '/')
  const t = s.replace(/\/+$/, '')
  return t === '' && s !== '' ? '/' : t
}

/**
 * Two paths name the same file: equal after normalising separators and trailing separators; case-insensitive only when
 * either looks like a Windows path (decided from the path shape, so it behaves the same in the browser and the desktop app).
 */
export function samePath(a: string, b: string): boolean {
  const x = normalizePath(a), y = normalizePath(b)
  return looksWindows(a) || looksWindows(b) ? x.toLowerCase() === y.toLowerCase() : x === y
}
