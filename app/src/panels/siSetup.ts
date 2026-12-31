// The Signal integrity setup window's draft: what is typed, as text, until it is a complete `[si]`.
import type { SiAccepted, SiGroup, SiSpec, SiSuggestion, SiTarget } from '../engine/types'

/** One net, or the two halves of a pair. */
export type Member = [string] | [string, string]
export interface TargetDraft {
  id: number; type: 'target'; label: string; kind: 'single' | 'diff'; ohm: string; tol: string; rise: string; skew: string
  members: Member[]; confirmed: boolean; reason: string
}
export interface GroupDraft {
  id: number; type: 'group'; label: string; limit: string; unit: 'ps' | 'mm'; start: string; end: string; reference: string
  members: Member[]; confirmed: boolean; reason: string
}
export type Entry = TargetDraft | GroupDraft
export interface SeriesDraft { ref: string; on: boolean; why: string }
export interface SiDraft { targets: TargetDraft[]; groups: GroupDraft[]; series: SeriesDraft[]; accepted: SiAccepted[]; etch: string; mask: string }

let ids = 0
const text = (v: number | undefined) => (v === undefined ? '' : String(v))
const membersOf = (x: { nets?: string[]; pairs?: [string, string][] }): Member[] => [...(x.nets ?? []).map((n): Member => [n]), ...(x.pairs ?? [])]
/** The number typed, or null when it is not one above `min`. */
export const numOf = (t: string, min = 0): number | null => {
  const v = Number(t.trim().replace(',', '.'))
  return t.trim() !== '' && Number.isFinite(v) && v > min ? v : null
}

export const emptyTarget = (kind: 'single' | 'diff', label: string): TargetDraft =>
  ({ id: ++ids, type: 'target', label, kind, ohm: '', tol: '', rise: '', skew: '', members: [], confirmed: false, reason: '' })
export const emptyGroup = (label: string): GroupDraft =>
  ({ id: ++ids, type: 'group', label, limit: '', unit: 'ps', start: '', end: '', reference: '', members: [], confirmed: false, reason: '' })

const freeName = (want: string, taken: Set<string>) => {
  let name = want
  for (let i = 2; taken.has(name); i++) name = `${want} ${i}`
  taken.add(name)
  return name
}

/**
 * The project's settings, followed by what the board's names suggest beyond them. A suggestion has no tolerance and no
 * limit, so it stays out of the project until one is entered.
 */
export function draftOf(spec: SiSpec | undefined, found: SiSuggestion | null): SiDraft {
  const targets = (spec?.targets ?? []).map((t): TargetDraft => ({
    id: ++ids, type: 'target', label: t.label, kind: t.kind, ohm: text(t.ohm), tol: text(t.tol_pct), rise: text(t.rise_ps), skew: text(t.skew_ps),
    members: membersOf(t), confirmed: !!t.confirmed, reason: '',
  }))
  const groups = (spec?.groups ?? []).map((g): GroupDraft => ({
    id: ++ids, type: 'group', label: g.name, limit: text(g.limit), unit: g.unit, start: g.start ?? '', end: g.end ?? '', reference: g.reference ?? '',
    members: membersOf(g), confirmed: !!g.confirmed, reason: '',
  }))
  const used = new Set(targets.flatMap((t) => t.members.flat())), labels = new Set(targets.map((t) => t.label))
  for (const t of found?.targets ?? []) {
    const members = membersOf(t).filter((m) => !m.some((n) => used.has(n)))
    if (members.length) targets.push({ ...emptyTarget(t.kind, freeName(t.label, labels)), ohm: t.ohm === null ? '' : String(t.ohm), members, reason: t.reason })
  }
  const grouped = new Set(groups.flatMap((g) => g.members.flat())), names = new Set(groups.map((g) => g.label))
  for (const g of found?.groups ?? []) {
    if (membersOf(g).some((m) => m.some((n) => grouped.has(n)))) continue
    groups.push({ ...emptyGroup(freeName(g.name, names)), start: g.start, end: g.end, members: membersOf(g), reason: g.reason })
  }
  const known = new Map((found?.series ?? []).map((s) => [s.ref, `${s.value}: ${s.reason}`]))
  const chosen = new Set(spec?.series ?? [])
  return {
    targets, groups, accepted: spec?.accepted ?? [], etch: text(spec?.etch_um), mask: text(spec?.mask_eps_r),
    series: [
      ...[...chosen].filter((r) => !known.has(r)).map((ref) => ({ ref, on: true, why: 'entered by you' })),
      ...[...known].map(([ref, why]) => ({ ref, on: spec ? chosen.has(ref) : true, why })),
    ],
  }
}

/** True when an entry has none of the values that decide a verdict: a suggestion not taken up, left out of the project. */
export const unused = (e: Entry): boolean => (e.type === 'target' ? e.tol.trim() === '' : e.limit.trim() === '')

/** What is wrong with an entry that is used, or null. */
export function entryError(e: Entry): string | null {
  if (unused(e)) return e.confirmed ? `${e.label}: enter the ${e.type === 'target' ? 'tolerance' : 'limit'}` : null
  if (!e.label.trim()) return 'an entry has no name'
  if (e.type === 'target') {
    if (numOf(e.ohm) === null) return `${e.label}: enter the impedance`
    const tol = numOf(e.tol)
    if (tol === null || tol >= 100) return `${e.label}: the tolerance is a percentage between 0 and 100`
    if (e.rise.trim() && numOf(e.rise) === null) return `${e.label}: the rise time is a number above 0`
    if (e.skew.trim() && numOf(e.skew) === null) return `${e.label}: the pair skew is a number above 0`
    if (!e.members.length) return `${e.label}: add a ${e.kind === 'diff' ? 'pair' : 'net'}`
  } else {
    if (numOf(e.limit) === null) return `${e.label}: the limit is a number above 0`
    if (e.members.length < 2) return `${e.label}: needs at least two signals to compare`
    if (e.reference && !e.members.flat().includes(e.reference)) return `${e.label}: the reference ${e.reference} is not in the group`
  }
  return null
}

export function draftErrors(d: SiDraft): string[] {
  const out = [...d.targets, ...d.groups].map(entryError).filter((x): x is string => x !== null)
  const seen = new Map<string, string>()
  for (const t of d.targets.filter((x) => !unused(x))) {
    for (const n of t.members.flat()) {
      const other = seen.get(n)
      if (other !== undefined) { out.push(`${n} is in ${other === t.label ? `${other} twice` : `${other} and in ${t.label}`}`); break }
      seen.set(n, t.label)
    }
  }
  for (const list of [d.targets, d.groups]) {
    const names = new Set<string>()
    for (const e of (list as Entry[]).filter((x) => !unused(x))) { if (names.has(e.label)) out.push(`two entries are called ${e.label}`); names.add(e.label) }
  }
  if (d.etch.trim() && d.etch.trim() !== '0' && numOf(d.etch) === null) out.push('the etch difference is 0 or more')
  if (d.mask.trim() && (numOf(d.mask) === null || numOf(d.mask)! < 1)) out.push('the solder mask εr is 1 or more')
  return out
}

const split = (members: Member[]) => ({
  ...(members.some((m) => m.length === 1) ? { nets: members.filter((m) => m.length === 1).map((m) => m[0]) } : {}),
  ...(members.some((m) => m.length === 2) ? { pairs: members.filter((m): m is [string, string] => m.length === 2) } : {}),
})

/** The `[si]` of the entries that are used (call it without `draftErrors`). */
export function specOf(d: SiDraft): SiSpec {
  const opt = (k: string, t: string) => { const v = numOf(t); return v === null ? {} : { [k]: v } }
  const targets = d.targets.filter((t) => !unused(t)).map((t): SiTarget => ({
    label: t.label.trim(), kind: t.kind, ohm: numOf(t.ohm) ?? 0, tol_pct: numOf(t.tol) ?? 0, ...split(t.members), ...opt('rise_ps', t.rise), ...(t.kind === 'diff' ? opt('skew_ps', t.skew) : {}), confirmed: t.confirmed,
  }))
  const groups = d.groups.filter((g) => !unused(g)).map((g): SiGroup => ({
    name: g.label.trim(), limit: numOf(g.limit) ?? 0, unit: g.unit, ...split(g.members), ...(g.start.trim() ? { start: g.start.trim() } : {}), ...(g.end.trim() ? { end: g.end.trim() } : {}),
    ...(g.reference ? { reference: g.reference } : {}), confirmed: g.confirmed,
  }))
  const series = d.series.filter((s) => s.on).map((s) => s.ref)
  return { targets, groups, accepted: d.accepted, ...(series.length ? { series } : {}), ...opt('etch_um', d.etch), ...opt('mask_eps_r', d.mask) }
}

/** `d` with entry `id` changed by `patch`; a change of anything but the confirmation takes the confirmation away. */
export function editEntry(d: SiDraft, id: number, patch: Partial<TargetDraft> | Partial<GroupDraft>): SiDraft {
  const on = <T extends Entry>(e: T): T => (e.id === id ? { ...e, ...patch, confirmed: 'confirmed' in patch ? !!patch.confirmed : false } : e)
  return { ...d, targets: d.targets.map(on), groups: d.groups.map(on) }
}

/** The ticked members of target `id` moved to a new target of the same kind, for signals with another impedance. */
export function moveToNew(d: SiDraft, id: number, ticked: ReadonlySet<string>): { draft: SiDraft; id: number } {
  const from = d.targets.find((t) => t.id === id)!
  const moved = from.members.filter((m) => ticked.has(m[0]))
  const made: TargetDraft = { ...emptyTarget(from.kind, freeName(`${from.label} 2`, new Set(d.targets.map((t) => t.label)))), members: moved }
  const next = editEntry(d, id, { members: from.members.filter((m) => !ticked.has(m[0])) })
  const at = next.targets.findIndex((t) => t.id === id) + 1
  return { draft: { ...next, targets: [...next.targets.slice(0, at), made, ...next.targets.slice(at)] }, id: made.id }
}

/** The other half of `net` by the board's pairs, in the pair's own order. */
export const pairOf = (net: string, pairs: [string, string][]): [string, string] | undefined => pairs.find((p) => p.includes(net))
