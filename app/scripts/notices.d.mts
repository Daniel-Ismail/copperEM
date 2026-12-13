export const ALLOWED: string[]
export function spdxAllowed(expr: string, allowed?: string[]): boolean
export function violations(pkgs: { name: string; version: string; license: string }[], allowed?: string[]): string[]
export function renderNotices(entries: { eco: string; name: string; version: string; license: string; texts: { file: string; text: string }[]; note?: string }[]): string
