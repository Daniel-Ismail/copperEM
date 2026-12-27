import type { Rail, RailLoadOption, RailSuggestion } from '../engine/types'
import type { RailSetup } from '../store/store'

/** What the user has entered for one suggested rail, as text. A current starts empty: the board file does not hold it. */
export interface RailDraft {
  voltage: string
  source: string
  /** the return source the user picked; null: the one suggested for the source */
  ret: string | null
  /** by ref: drawn from this rail or left out */
  on: Record<string, boolean>
  /** by ref, as typed: `0.5`, `500m`, `500 mA` */
  current: Record<string, string>
  /** '' = the first load that is on */
  port: string
  /** a rail that is already in the project goes in again only after an edit here */
  touched: boolean
}

/** Amps from `0.5`, `0.5 A`, `500m` or `500 mA`; null for anything else, and for zero and below. */
export function parseCurrent(text: string): number | null {
  const m = text.trim().match(/^(\d+\.?\d*|\.\d+)\s*(m?)A?$/i)
  if (!m || m[2] === 'M') return null // M is mega
  const v = Number(m[1]) / (m[2] ? 1000 : 1)
  return v > 0 ? v : null
}

export function parseVoltage(text: string): number | null {
  const m = text.trim().match(/^(\d+\.?\d*|\.\d+)\s*V?$/i)
  const v = m ? Number(m[1]) : 0
  return v > 0 ? v : null
}

/** The suggestion as a draft; a rail of the project that has a source starts from what the user gave it. */
export function draftOf(s: RailSuggestion, rail?: Rail): RailDraft {
  const known = rail?.source.ref ? rail : undefined
  const on: Record<string, boolean> = {}, current: Record<string, string> = {}
  for (const l of s.loads) on[l.ref] = l.likely
  const sinks = known?.sinks.filter((k) => k.ref !== known.source.ref) ?? [] // a part set as both is a mistake to start over from
  if (sinks.length) {
    for (const l of s.loads) on[l.ref] = false
    for (const k of sinks) { on[k.ref] = true; current[k.ref] = String(k.current_a) }
  }
  return {
    voltage: known && known.voltage > 0 ? String(known.voltage) : s.voltage === null ? '' : String(s.voltage),
    source: known?.source.ref ?? s.source ?? '', ret: known?.return_source?.ref ?? null, on, current, port: known?.port?.ref ?? '', touched: false,
  }
}

/** The loads that can be chosen: every part offered but the source, which cannot also be a load. */
export const loadsOf = (s: RailSuggestion, d: RailDraft): RailLoadOption[] => s.loads.filter((l) => l.ref !== d.source)
export const activeLoads = (s: RailSuggestion, d: RailDraft) => loadsOf(s, d).filter((l) => d.on[l.ref])

/** The parts offered as return source: not one that is a load, whose own ground rise would then read zero. */
export const returnsOf = (s: RailSuggestion, d: RailDraft) => s.returns.filter((r) => !activeLoads(s, d).some((l) => l.ref === r.ref))

/** The return source: the user's pick, else the suggested one; '' when the source has a ground pad or nothing is known. */
export function returnOf(s: RailSuggestion, d: RailDraft): string {
  const ref = d.ret ?? s.sources.find((x) => x.ref === d.source)?.return_ref ?? ''
  return activeLoads(s, d).some((l) => l.ref === ref) ? '' : ref
}

/** Where Z is computed: the user's pick while it is a load, else the first load (the engine lists the best port first). */
export function portOf(s: RailSuggestion, d: RailDraft): string {
  const on = activeLoads(s, d)
  return on.some((l) => l.ref === d.port) ? d.port : on[0]?.ref ?? ''
}

/** What is still to be entered, in the order of the window; empty: ready. */
export function missing(s: RailSuggestion, d: RailDraft): string[] {
  const out: string[] = []
  if (s.ref_net === null) out.push('a ground net')
  if (parseVoltage(d.voltage) === null) out.push('voltage')
  if (!s.sources.some((x) => x.ref === d.source)) out.push('source')
  const on = activeLoads(s, d)
  const open = on.filter((l) => parseCurrent(d.current[l.ref] ?? '') === null).length
  if (!on.length) out.push('a load')
  else if (open) out.push(`${open} current${open === 1 ? '' : 's'}`)
  return out
}

export function setupOf(s: RailSuggestion, d: RailDraft): RailSetup {
  const ret = returnOf(s, d)
  return {
    net: s.net, ref_net: s.ref_net!, voltage: parseVoltage(d.voltage)!, source: { ref: d.source },
    return_source: ret ? { ref: ret } : undefined,
    sinks: activeLoads(s, d).map((l) => ({ ref: l.ref, current_a: parseCurrent(d.current[l.ref])! })), port: { ref: portOf(s, d) },
  }
}
