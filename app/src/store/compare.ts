import type { PowerTree, Rail } from '../engine/types'
import { loadedRails, touchesDc } from './tree'

/** What the small window remembers of one run, to show what a change of the layout did. */
export interface RunRecord {
  /** `ALL` for the power tree, else the rail's net. */
  of: string
  at: string
  sha256: string
  /** The settings the result depends on, as text: a change of them is not a change of the layout. */
  settings: string
  loads: { net: string; ref: string; total_v: number; budget_v: number | null }[]
  /** Places over a current limit. */
  over: number
  /** Highest impedance up to f_max, ohm. */
  peak_ohm?: number
}
/** Per `of`: the latest run, the one before it, and the one the user keeps to compare with. */
export type RunHistory = Record<string, { last: RunRecord; previous?: RunRecord; kept?: RunRecord }>
export const ALL = '*'

const dcOnly = (r: Rail) => Object.fromEntries(Object.entries(r).filter(([k]) => touchesDc({ [k]: 1 } as Partial<Rail>)).sort(([a], [b]) => a.localeCompare(b)))
/** One rail with its impedance settings, or the tree with every loaded rail as the DC solve reads them. A confirmation changes no number. */
export function settingsOf(tree: PowerTree | undefined, rails: Rail[], of: string): string {
  const t = tree && { ...tree, converters: tree.converters.map(({ confirmed: _c, ...x }) => x), links: tree.links.map(({ confirmed: _c, ...x }) => x) }
  return of === ALL ? JSON.stringify([t, loadedRails(rails).map(dcOnly)]) : JSON.stringify(rails.find((r) => r.net === of))
}

export function record(h: RunHistory, r: RunRecord): RunHistory {
  const was = h[r.of]
  return { ...h, [r.of]: { ...was, last: r, previous: was?.last } }
}
export function keep(h: RunHistory, of: string, on: boolean): RunHistory {
  const was = h[of]
  return was ? { ...h, [of]: { ...was, kept: on ? was.last : undefined } } : h
}

export interface Change { net: string; ref: string; before?: number; after?: number; budget: number | null }
/** Every load of either run, the largest change first. A load in only one of them has no change to show. */
export function changes(a: RunRecord, b: RunRecord): Change[] {
  const key = (l: { net: string; ref: string }) => `${l.net}|${l.ref}`
  const was = new Map(a.loads.map((l) => [key(l), l])), now = new Map(b.loads.map((l) => [key(l), l]))
  const size = (c: Change) => (c.before === undefined || c.after === undefined ? Infinity : Math.abs(c.after - c.before))
  return [...new Set([...now.keys(), ...was.keys()])].map((k) => {
    const x = was.get(k), y = now.get(k), l = (y ?? x)!
    return { net: l.net, ref: l.ref, before: x?.total_v, after: y?.total_v, budget: l.budget_v }
  }).sort((p, q) => size(q) - size(p))
}
/** Smaller than this the two solves are the same: about the change a mesh alone can make. */
export const SAME = 0.005
export const moved = (before: number, after: number): boolean => Math.abs(after - before) > SAME * Math.max(Math.abs(before), Math.abs(after))
