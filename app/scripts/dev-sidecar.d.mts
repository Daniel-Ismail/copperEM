export const MARKER: string
export function targetTriple(env?: Record<string, string | undefined>, host?: () => string): string
export function sidecarPath(dir: string, triple: string): string
export function manifestPath(dir: string): string
export function sourceHash(root?: string): string
export function constraintsHash(root?: string): string
export function releaseCheck(dir: string, triple: string, root?: string): string | null
export function constraintPins(text: string, windows: boolean): Record<string, string>
export function treeHash(folder: string): string
export function openemsBuildId(root?: string): string
export function openemsCheck(dir: string, triple: string, root?: string): string | null
