import type { DecapGroup, PdnResult, Rail } from '../engine/types'

// Decap model field (as in DecapGroup.unconfirmed_fields) -> key of the project file's [[rail.decap]] entry (pipeline._DECAP_FIELDS).
// `esl_body` (computed mounting L on): the body ESL of one part, confirmed by an `esl_body_h` override. `mount` (the
// computed mounting L) is not a value the user confirms: it counts as confirmed only while its validation passes and no
// part fell back to the flat default, so it has no key here.
export const OVERRIDE_KEY = { c: 'c_f', esr: 'esr_ohm', esl: 'esl_h', esl_body: 'esl_body_h', derate: 'derate' } as const
export type ModelField = keyof typeof OVERRIDE_KEY
export const isField = (f: string): f is ModelField => f in OVERRIDE_KEY
/** The value an unconfirmed field is confirmed with: the one the result shows (`esl_body` only when it has one). */
const fieldValue = (g: DecapGroup, f: ModelField): number | null => (f === 'esl_body' ? g.esl_body : g[f])

/**
 * The override that confirms group `g`: every pending field the user can confirm, with the value the result shows (the
 * engine confirms a field only when the override names it). Null when there is none (e.g. only the computed mount is
 * pending): an empty entry would relabel the group's model source as `user` without confirming anything.
 */
export function confirmEntry(g: DecapGroup): Record<string, number> | null {
  const entry: Record<string, number> = {}
  for (const f of g.unconfirmed_fields) {
    if (!isField(f)) continue
    const v = fieldValue(g, f)
    if (v !== null) entry[OVERRIDE_KEY[f]] = v
  }
  return Object.keys(entry).length ? entry : null
}

/**
 * Writes `entry` (a confirmed user override of group `name`) into the rail's `[[rail.decap]]` list, merged into an
 * existing entry of that group: the one mechanism the Run quality Confirm and the PDN decap table share.
 */
export function withDecapOverride(decap: Rail['decap'], name: string, entry: Record<string, unknown>): Record<string, unknown>[] {
  const list = [...(decap ?? [])]
  const i = list.findIndex((o) => o.name === name)
  const e = { name, source: 'user', confirmed: true, ...entry }
  if (i >= 0) list[i] = { ...list[i], ...e }
  else list.push(e)
  return list
}

/** Why a group's computed mounting L is pending: the validation failed, or a part fell back to the flat default. */
export function mountPendingWhy(r: Pick<PdnResult, 'mount_validated' | 'mounts'>, g: DecapGroup): string {
  const why: string[] = []
  if (r.mount_validated && !r.mount_validated[0]) why.push(`its validation cases fail (${r.mount_validated[1]})`)
  const fell = (r.mounts ?? []).filter((m) => m.group === g.name && m.error !== null)
  if (fell.length) why.push(`${fell.map((m) => m.ref).join(', ')} on the flat 0.3 nH fallback`)
  return why.join('; ') || 'computed mounting L unconfirmed'
}
