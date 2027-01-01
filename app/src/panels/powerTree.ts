import type { ConverterKind, LinkKind, PowerTree, Rail, TreeConverter, TreeLink } from '../engine/types'
import { treeNets } from '../store/tree'

export type PartType = ConverterKind | LinkKind
export const TYPES: { value: PartType; label: string }[] = [
  { value: 'ldo', label: 'LDO' }, { value: 'buck', label: 'Buck' }, { value: 'boost', label: 'Boost' },
  { value: 'buck-boost', label: 'Buck-boost' }, { value: 'link', label: 'Series part' }, { value: 'diode', label: 'Diode' },
]
export const isLink = (t: PartType): t is LinkKind => t === 'link' || t === 'diode'
/** The parts at whose pads a converter's current enters, leaves and returns; empty: the converter itself. */
export const PLACES = ['in_ref', 'out_ref', 'sense_ref', 'ground_ref', 'reference_ref'] as const
export type Place = (typeof PLACES)[number]

/** One converter or series part as text, in the units of the window: V, %, mA and mΩ. A value not known stays empty. */
export interface PartDraft extends Record<Place, string> {
  id: number; type: PartType; ref: string; from: string; to: string
  voltage: string; effMin: string; effMax: string; iq: string; r: string; vf: string
  confirmed: boolean
  /** of the parts on the board when it was confirmed; '' until it is saved */
  fingerprint: string
}
/** `assumed`: where a suggested highest current comes from, until the user changes or confirms it */
export interface LoadDraft { ref: string; max: string; min: string; assumed?: string }
export interface TreeDraft {
  supply: { ref: string; net: string; voltage: string }
  ground: string
  parts: PartDraft[]
  ignored: string[]
  /** the loads of the project's rails on the tree, by net */
  loads: Record<string, LoadDraft[]>
}
export type ValueKey = 'voltage' | 'effMin' | 'effMax' | 'iq' | 'r' | 'vf'

const text = (v: number | undefined | null, scale = 1) => (v === undefined || v === null ? '' : String(Number((v * scale).toPrecision(10))))
/** A number of zero or more, or null. A comma is not guessed at: `1,2` is an error, not 12. */
export function num(t: string): number | null {
  const s = t.trim()
  return /^(\d+\.?\d*|\.\d+)(e-?\d+)?$/i.test(s) ? Number(s) : null
}

let ids = 0
export const emptyPart = (type: PartType): PartDraft => ({
  id: ++ids, type, ref: '', from: '', to: '', voltage: '', effMin: '', effMax: '', iq: '', r: '', vf: '',
  in_ref: '', out_ref: '', sense_ref: '', ground_ref: '', reference_ref: '', confirmed: false, fingerprint: '',
})

export function draftOf(t: PowerTree, rails: Rail[]): TreeDraft {
  return {
    supply: { ref: t.supply.ref, net: t.supply.net, voltage: text(t.supply.voltage) }, ground: t.ground, ignored: [...t.ignored],
    parts: [
      ...t.converters.map((c): PartDraft => ({
        ...emptyPart(c.kind), ref: c.ref, from: c.in_net, to: c.out_net, voltage: text(c.voltage), effMin: text(c.eff_min, 100), effMax: text(c.eff_max, 100),
        iq: text(c.iq_a, 1000), ...Object.fromEntries(PLACES.map((k) => [k, c[k] ?? ''])), confirmed: !!c.confirmed, fingerprint: c.fingerprint ?? '',
      })),
      ...t.links.map((k): PartDraft => ({
        ...emptyPart(k.kind ?? 'link'), ref: k.ref, from: k.from_net, to: k.to_net, r: text(k.r_ohm, 1000), vf: text(k.vf_v), confirmed: !!k.confirmed, fingerprint: k.fingerprint ?? '',
      })),
    ],
    loads: Object.fromEntries(rails.filter((r) => treeNets(t).includes(r.net)).map((r) => [r.net, r.sinks.map((s) => ({ ref: s.ref, max: text(s.current_a), min: text(s.min_a), ...(s.assumed ? { assumed: s.assumed } : {}) }))])),
  }
}

/** Why a value cannot be used; null: fine, or not given yet. */
export function valueError(p: PartDraft, k: ValueKey): string | null {
  const t = p[k]
  if (!t.trim()) return null
  const v = num(t)
  if (v === null) return 'must be a number'
  if (k === 'voltage' && v <= 0) return 'must be above 0'
  if (k === 'effMin' || k === 'effMax') {
    if (v < 1 || v > 100) return 'must be 1 to 100 %'
    const lo = num(p.effMin), hi = num(p.effMax)
    if (lo !== null && hi !== null && lo > hi) return 'the lowest is above the highest'
  }
  return null
}

/** The values the window asks for, for this type of part. */
export const valuesOf = (t: PartType): ValueKey[] => (t === 'link' ? ['r'] : t === 'diode' ? ['r', 'vf'] : t === 'ldo' ? ['voltage'] : ['voltage', 'effMin', 'effMax'])
const NAMES: Record<ValueKey, string> = { voltage: 'output voltage', effMin: 'lowest efficiency', effMax: 'highest efficiency', iq: 'operating current', r: 'resistance', vf: 'forward voltage' }
export const partGaps = (p: PartDraft): string[] => [
  ...(p.ref.trim() ? [] : ['reference']), ...(p.from ? [] : ['input net']), ...(p.to ? [] : ['output net']),
  ...valuesOf(p.type).filter((k) => !p[k].trim()).map((k) => NAMES[k]),
]

export function loadError(l: LoadDraft): string | null {
  const max = num(l.max), min = l.min.trim() ? num(l.min) : 0
  if (!l.ref.trim()) return 'reference missing'
  if (max === null || max <= 0) return 'highest current must be above 0'
  if (min === null) return 'lowest current must be a number'
  return min > max ? 'the lowest current is above the highest' : null
}

/** What was typed that cannot be saved, each with its part. */
export function draftErrors(d: TreeDraft): string[] {
  const out: string[] = []
  const v = num(d.supply.voltage)
  if (d.supply.voltage.trim() && (v === null || v <= 0)) out.push(`${d.supply.ref}: the supply voltage must be a number above 0`)
  for (const p of d.parts) {
    const name = p.ref || 'a new part'
    if (!p.ref.trim() || !p.from || !p.to) out.push(`${name}: reference, input net and output net are needed`)
    for (const k of [...valuesOf(p.type), ...(isLink(p.type) ? [] : ['iq' as const])]) {
      const e = valueError(p, k)
      if (e) { out.push(`${name}: ${NAMES[k]} ${e}`); if (k === 'effMin' && e.startsWith('the')) break }
    }
  }
  for (const [net, list] of Object.entries(d.loads)) {
    for (const l of list) { const e = loadError(l); if (e) out.push(`${l.ref || 'a new load'} on ${short(net)}: ${e}`) }
    const twice = list.find((l, i) => l.ref.trim() && list.findIndex((x) => x.ref.trim() === l.ref.trim()) !== i)
    if (twice) out.push(`${twice.ref} is listed twice on ${short(net)}`)
  }
  return out
}

export const short = (net: string) => net.split('/').pop() || net

/** The draft as the project keeps it. A value that is empty or not a number is left out: the engine then names it as missing. */
export function treeOf(d: TreeDraft): PowerTree {
  const val = (t: string, scale = 1) => { const v = num(t); return v === null ? undefined : Number((v / scale).toPrecision(10)) }
  const some = <T extends object>(o: T): T => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== '')) as T
  const named = d.parts.filter((p) => p.ref.trim() && p.from && p.to)
  return {
    supply: some({ ref: d.supply.ref, net: d.supply.net, voltage: val(d.supply.voltage) || undefined }), ground: d.ground,
    converters: named.filter((p) => !isLink(p.type)).map((p) => some<TreeConverter>({
      ref: p.ref.trim(), kind: p.type as ConverterKind, in_net: p.from, out_net: p.to, voltage: val(p.voltage) || undefined,
      ...(p.type === 'ldo' ? {} : { eff_min: val(p.effMin, 100), eff_max: val(p.effMax, 100) }), iq_a: val(p.iq, 1000) || undefined,
      ...Object.fromEntries(PLACES.map((k) => [k, p[k].trim()])), confirmed: p.confirmed, fingerprint: p.confirmed ? p.fingerprint : '',
    })),
    links: named.filter((p) => isLink(p.type)).map((p) => some<TreeLink>({
      ref: p.ref.trim(), from_net: p.from, to_net: p.to, r_ohm: val(p.r, 1000), kind: p.type as LinkKind,
      ...(p.type === 'diode' ? { vf_v: val(p.vf) } : {}), confirmed: p.confirmed, fingerprint: p.confirmed ? p.fingerprint : '',
    })),
    ignored: d.ignored,
  }
}

export function sinksOf(d: TreeDraft): Record<string, Rail['sinks']> {
  return Object.fromEntries(Object.entries(d.loads).map(([net, list]) => [net, list.filter((l) => !loadError(l)).map((l) => ({
    ref: l.ref.trim(), current_a: num(l.max)!, ...(l.min.trim() ? { min_a: num(l.min)! } : {}), ...(l.assumed ? { assumed: l.assumed } : {}),
  }))]))
}

/** The parts in tree order with their depth; those nothing leads to come last (`loose`). */
export function rowsOf(d: TreeDraft): { part: PartDraft; depth: number; loose: boolean }[] {
  const out: { part: PartDraft; depth: number; loose: boolean }[] = [], done = new Set<number>()
  const walk = (net: string, depth: number) => {
    for (const p of d.parts) {
      if (p.from !== net || done.has(p.id)) continue
      done.add(p.id)
      out.push({ part: p, depth, loose: false })
      if (p.to) walk(p.to, depth + 1)
    }
  }
  walk(d.supply.net, 1)
  for (const p of d.parts) if (!done.has(p.id)) out.push({ part: p, depth: 1, loose: true })
  return out
}

/** An edit of a part: what was confirmed is no longer what is there. */
export const editPart = (d: TreeDraft, id: number, patch: Partial<PartDraft>): TreeDraft =>
  ({ ...d, parts: d.parts.map((p) => (p.id === id ? { ...p, confirmed: false, fingerprint: '', ...patch } : p)) })

/** Copies the values of one part to every part of the same family that has none of them. */
export function copyValues(d: TreeDraft, from: PartDraft): TreeDraft {
  const keys: ValueKey[] = isLink(from.type) ? ['r'] : ['effMin', 'effMax']
  const fits = (p: PartDraft) => p.id !== from.id && (isLink(from.type) ? isLink(p.type) : !isLink(p.type) && p.type !== 'ldo') && keys.every((k) => !p[k].trim())
  return { ...d, parts: d.parts.map((p) => (fits(p) ? { ...p, confirmed: false, fingerprint: '', ...Object.fromEntries(keys.map((k) => [k, from[k]])) } : p)) }
}

/** The parts (by id) no load is entered behind: not solved, so their values do not matter (as the engine's `in_use`). */
export function idleParts(d: TreeDraft): Set<number> {
  const needed = new Set(Object.entries(d.loads).filter(([, l]) => l.some((x) => (num(x.max) ?? 0) > 0)).map(([net]) => net))
  for (const p of d.parts) if (!isLink(p.type) && (num(p.iq) ?? 0) > 0) needed.add(p.from).add(p.to)
  for (const { part } of rowsOf(d).reverse()) if (needed.has(part.to)) needed.add(part.from)
  return new Set(d.parts.filter((p) => !needed.has(p.to)).map((p) => p.id))
}

/** The engine's message with every net by its short name. */
export const shortNets = (text: string) => text.replace(/\((\/[^)]*)\)/g, (_, net: string) => `(${short(net)})`)

/** The draft with what the board says about each newly confirmed part, so that a later change of the part asks again. */
export const stamp = (d: TreeDraft, prints: Record<string, string>): TreeDraft =>
  ({ ...d, parts: d.parts.map((p) => (p.confirmed && !p.fingerprint ? { ...p, fingerprint: prints[`${p.ref.trim()}|${p.to}`] ?? '' } : p)) })

/** The draft with the confirmation of the changed parts taken back. */
export const unconfirm = (d: TreeDraft, changed: { ref: string; net: string }[]): TreeDraft =>
  ({ ...d, parts: d.parts.map((p) => (changed.some((c) => c.ref === p.ref.trim() && c.net === p.to) ? { ...p, confirmed: false, fingerprint: '' } : p)) })
