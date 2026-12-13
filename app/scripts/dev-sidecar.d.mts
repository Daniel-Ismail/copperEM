export const MARKER: string
export function targetTriple(env?: Record<string, string | undefined>, host?: () => string): string
export function sidecarPath(dir: string, triple: string): string
export function releaseCheck(dir: string, triple: string): string | null
