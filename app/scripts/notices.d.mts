export const ALLOWED: string[]
export function spdxAllowed(expr: string, allowed?: string[]): boolean
export function violations(pkgs: { name: string; version: string; license: string }[], allowed?: string[]): string[]
export function renderNotices(entries: { eco: string; name: string; version: string; license: string; texts: { file: string; text: string }[]; note?: string; url?: string; in_package?: string; replaceable?: string }[], engineHash?: string): string
export const ENGINE_LINE: string
export function missingTexts(entries: { name: string; version: string; texts: unknown[]; in_package?: string }[]): string[]
export function parseCrate(line: string, own: string): { name: string; version: string; license: string } | null
