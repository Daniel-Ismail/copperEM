import type { ClassifiedNet, NetClass } from '../engine/types'

export type RuleSource = 'KiCad pins' | 'Net names' | 'User' | 'Default'
export interface RuleRow { rule: number; cls: NetClass; description: string; matches: number; source: RuleSource }

const RF_BY_FOOTPRINT = /^connects to RF footprint/

/** Where a classification came from (engine/src/emsolver/classify.py): pins and footprints are KiCad data, the rest names. */
export function ruleSource(c: Pick<ClassifiedNet, 'rule' | 'reason'>): RuleSource {
  if (c.rule === 0) return 'User'
  if (c.rule === 6) return 'Default'
  if (c.rule === 1 || (c.rule === 3 && RF_BY_FOOTPRINT.test(c.reason))) return 'KiCad pins'
  return 'Net names'
}

function describe(rule: number, source: RuleSource): string {
  switch (rule) {
    case 0: return 'set by user'
    case 1: return 'connects to a regulator switch pin'
    case 2: return 'name looks like a supply rail or owns plane fill'
    case 3: return source === 'KiCad pins' ? 'connects to an RF footprint' : 'name starts with RF_'
    case 4: return 'name matches a high-speed pattern'
    case 5: return 'name matches an analog pattern'
    case 6: return 'no rule matched'
    default: return `rule ${rule}`
  }
}

/** One row per distinct rule, class and source (RF by footprint and RF by name are separate rows), in rule order. */
export function buildRules(classes: readonly ClassifiedNet[]): RuleRow[] {
  const rows = new Map<string, RuleRow>()
  for (const c of classes) {
    const source = ruleSource(c)
    const key = `${c.rule}|${c.cls}|${source}`
    const r = rows.get(key)
    if (r) r.matches++
    else rows.set(key, { rule: c.rule, cls: c.cls, description: describe(c.rule, source), matches: 1, source })
  }
  return [...rows.values()].sort((a, b) => a.rule - b.rule || a.source.localeCompare(b.source) || b.matches - a.matches)
}

/** Nets classified by name rules and by KiCad pin or footprint data (the rest are user or default). */
export function sourceCounts(classes: readonly ClassifiedNet[]): { names: number; pins: number } {
  let names = 0, pins = 0
  for (const c of classes) {
    const s = ruleSource(c)
    if (s === 'Net names') names++
    else if (s === 'KiCad pins') pins++
  }
  return { names, pins }
}
