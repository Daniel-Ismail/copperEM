import type { Rail, RailLoadOption, RailSuggestion, RailSuggestions } from '../engine/types'
import type { RailSetup } from '../store/store'

/** What the user has entered for one suggested rail, as text. A current left empty uses the suggestion (`currentOf`). */
export interface RailDraft {
  voltage: string
  source: string
  /** the return source the user picked; null: the one suggested for the source */
  ret: string | null
  /** by ref: drawn from this rail or left out */
  on: Record<string, boolean>
  /** by ref, as typed: `0.5`, `500m`, `500 mA` */
  current: Record<string, string>
  /** by ref: where the current of a project's rail came from, while it is not confirmed */
  assumed: Record<string, string>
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
  const on: Record<string, boolean> = {}, current: Record<string, string> = {}, assumed: Record<string, string> = {}
  for (const l of s.loads) on[l.ref] = l.likely
  const sinks = known?.sinks.filter((k) => k.ref !== known.source.ref) ?? [] // a part set as both is a mistake to start over from
  if (sinks.length) {
    for (const l of s.loads) on[l.ref] = false
    for (const k of sinks) { on[k.ref] = true; current[k.ref] = String(k.current_a); if (k.assumed) assumed[k.ref] = k.assumed }
  }
  return {
    voltage: known && known.voltage > 0 ? String(known.voltage) : s.voltage === null ? '' : String(s.voltage),
    source: known?.source.ref ?? s.source ?? '', ret: known?.return_source?.ref ?? null, on, current, assumed, port: known?.port?.ref ?? '', touched: false,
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

/** The efficiency a switching converter is taken to have until the user gives its input current. */
const EFFICIENCY = 0.8

/** A load's current as it will be used. `amps` null: still to be entered, `why` says what is needed. */
export interface Current { amps: number | null; /** the user's own, or made only of such */ sure: boolean; tag: 'yours' | 'datasheet' | 'assumed' | 'from its loads'; why: string }
export type Drafts = Record<string, RailDraft>

/**
 * The current of load `l` on rail `s`: what was typed, else the sum of the loads on the nets behind it (a jumper, a 0R link, a
 * converter), else the engine's starting value. Only what the user typed or confirmed is `sure`.
 */
export function currentOf(found: RailSuggestions, drafts: Drafts, s: RailSuggestion, l: RailLoadOption, seen: readonly string[] = []): Current {
  const d = drafts[s.net], text = d.current[l.ref] ?? ''
  if (text.trim()) return { amps: parseCurrent(text), sure: !d.assumed[l.ref], tag: d.assumed[l.ref] ? 'assumed' : 'yours', why: d.assumed[l.ref] ?? '' }
  const behind = (l.feeds ?? []).map((net) => found.rails.find((r) => r.net === net))
  const none = (why: string): Current => ({ amps: null, sure: false, tag: 'assumed', why })
  if (behind.length && behind.every((r) => r)) {
    const names = behind.map((r) => shortNet(r!.net)).join(' and ')
    if (behind.some((r) => r!.net === s.net || seen.includes(r!.net))) return none(`${names} leads back to this rail: enter it`)
    let amps = 0, sure = true, guess = false
    for (const r of behind as RailSuggestion[]) {
      const list = activeLoads(r, drafts[r.net]).map((x) => currentOf(found, drafts, r, x, [...seen, s.net]))
      if (!list.length || list.some((x) => x.amps === null)) return none(`enter the loads of ${shortNet(r.net)} first, or this current`)
      const out = list.reduce((t, x) => t + x.amps!, 0)
      sure &&= list.every((x) => x.sure)
      if (l.kind === 'regulator' || l.switching) {
        const vin = parseVoltage(d.voltage), vout = parseVoltage(drafts[r.net].voltage)
        if (vin === null || vout === null) return none(`enter the voltage of ${shortNet(vin === null ? s.net : r.net)} first, or this current`)
        // a linear regulator passes its output current through; taking a converter without a visible inductor for one is high
        if (l.switching || vout > vin) { amps += out * vout / (vin * EFFICIENCY); guess = true } else amps += out
      } else amps += out
    }
    return {
      amps: round3(amps), sure: sure && !guess, tag: 'from its loads',
      why: `the loads of ${names} together${guess ? `, converted at an assumed efficiency of ${EFFICIENCY * 100} %` : ''}`,
    }
  }
  if (l.kind === 'regulator') return none('enter its input current: what it makes is not in this list')
  return l.current ? { amps: l.current.amps, sure: false, tag: l.current.basis, why: l.current.why } : none('take the maximum from its datasheet')
}

/** Rounded up to three digits: never less than what was added. */
function round3(a: number): number {
  const k = 10 ** (2 - Math.floor(Math.log10(a)))
  return Math.ceil(a * k * (1 - 1e-12)) / k
}
export const shortNet = (net: string) => net.split('/').pop() || net
/** How a current is written into its field: enough digits to be read back as the same value. */
export const currentText = (a: number) => String(Number(a.toPrecision(6)))

export const currentsOf = (found: RailSuggestions, drafts: Drafts, s: RailSuggestion): { l: RailLoadOption; c: Current }[] =>
  activeLoads(s, drafts[s.net]).map((l) => ({ l, c: currentOf(found, drafts, s, l) }))
/** How many currents of the rail are suggestions nobody has confirmed. */
export const openCurrents = (found: RailSuggestions, drafts: Drafts, s: RailSuggestion) => currentsOf(found, drafts, s).filter(({ c }) => c.amps !== null && !c.sure).length

/** The drafts after the jumpers changed: what the user entered stays, the rest follows the new suggestion. */
export function redraft(before: RailSuggestions, drafts: Drafts, now: RailSuggestions, jumper: string, rails: Rail[]): Drafts {
  return Object.fromEntries(now.rails.map((s) => {
    const was = before.rails.find((r) => r.net === s.net), d = drafts[s.net], rail = rails.find((r) => r.net === s.net && r.source.ref)
    if (!was || !d || (!d.touched && !rail)) return [s.net, draftOf(s, rail)]
    const likely = (x: RailSuggestion, ref: string) => x.loads.some((l) => l.ref === ref && l.likely)
    const on = { ...d.on }
    for (const l of s.loads) if (!(l.ref in on) || likely(was, l.ref) !== l.likely) on[l.ref] = l.likely
    const kept = s.sources.some((x) => x.ref === d.source) && d.source !== (was.source ?? '')
    return [s.net, { ...d, on, source: kept ? d.source : s.source ?? '', touched: d.touched || !!s.jumpers?.some((j) => j.ref === jumper) }]
  }))
}

/** What is still to be entered, in the order of the window; empty: ready. */
export function missing(found: RailSuggestions, drafts: Drafts, s: RailSuggestion): string[] {
  const d = drafts[s.net]
  const out: string[] = []
  if (s.ref_net === null) out.push('a ground net')
  if (parseVoltage(d.voltage) === null) out.push('voltage')
  if (!s.sources.some((x) => x.ref === d.source)) out.push('source')
  const on = currentsOf(found, drafts, s)
  const open = on.filter(({ c }) => c.amps === null).length
  if (!on.length) out.push('a load')
  else if (open) out.push(`${open} current${open === 1 ? '' : 's'}`)
  return out
}

export function setupOf(found: RailSuggestions, drafts: Drafts, s: RailSuggestion): RailSetup {
  const d = drafts[s.net], ret = returnOf(s, d)
  return {
    net: s.net, ref_net: s.ref_net!, voltage: parseVoltage(d.voltage)!, source: { ref: d.source },
    return_source: ret ? { ref: ret } : undefined,
    sinks: currentsOf(found, drafts, s).map(({ l, c }) => ({ ref: l.ref, current_a: c.amps!, ...(c.sure ? {} : { assumed: c.why }) })), port: { ref: portOf(s, d) },
  }
}
