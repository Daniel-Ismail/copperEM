import type { ClassifiedNet, PdnResult, Rail } from '../engine/types'
import type { DcResult, DcState, PdnState } from '../store/store'

export type Status = 'Fail' | 'Not signed off' | 'Review class' | 'Not run' | 'Confirm IBIS' | 'Planned' | 'Pass'
/** Worst first (bus rows show their worst member). */
export const STATUS_ORDER: Status[] = ['Fail', 'Not signed off', 'Review class', 'Not run', 'Confirm IBIS', 'Planned', 'Pass']

export function worstStatus(list: readonly Status[]): Status {
  let worst = STATUS_ORDER.length - 1
  for (const s of list) worst = Math.min(worst, STATUS_ORDER.indexOf(s))
  return STATUS_ORDER[worst]
}

/** True when the |Z| rests on an unconfirmed model: a pending name (decap group, `VRM model`) or an unconfirmed decap group. */
export function pdnUnconfirmed(p: Pick<PdnResult, 'unconfirmed' | 'decaps'>): boolean {
  return p.unconfirmed.length > 0 || p.decaps.some((g) => !g.confirmed)
}

const unvalidated = (w: readonly { severity: string }[] | undefined) => (w ?? []).some((x) => x.severity === 'unvalidated')

/**
 * `STALE` when the result is stale (an edit, the board file, or a live board that no longer matches KiCad's), else `LIVE`
 * for a result solved on a live board. STALE replaces LIVE; neither hides the engine's own UNVALIDATED / NOT CONVERGED.
 */
export function liveTag(x: { stale: boolean; live?: { stale: boolean } }): string | false {
  return isStale(x) ? 'STALE' : isLive(x) && 'LIVE'
}

/** The one stale rule every surface uses: stale by an edit or the board file (`stale`), or a live board that no longer matches KiCad's (`live.stale`). */
export function isStale(x: { stale: boolean; live?: { stale: boolean } }): boolean {
  return x.stale || !!x.live?.stale
}

/** The one live rule every surface uses: the result was solved on a live board. */
export function isLive(x: { live?: unknown }): boolean {
  return !!x.live
}

/** What a LIVE result is never signed off for (Global Constraint). */
export const LIVE_REASON = 'solved live from KiCad (board not saved)'

/** The provenance tags of the DC result, in display order: the one rule every view uses (spec §4). */
export function dcTags(dc: { stale: boolean; live?: { stale: boolean }; result?: Pick<DcResult, 'converged' | 'warnings'> }): string[] {
  const r = dc.result
  if (!r) return []
  return [liveTag(dc), !r.converged && 'NOT CONVERGED', unvalidated(r.warnings) && 'UNVALIDATED'].filter(Boolean) as string[]
}

/** The provenance tags of the PDN result, in display order. */
export function pdnTags(pdn: Pick<PdnState, 'stale' | 'result'> & { live?: { stale: boolean } }): string[] {
  const r = pdn.result
  if (!r) return []
  return [liveTag(pdn), unvalidated(r.warnings) && 'UNVALIDATED'].filter(Boolean) as string[]
}

/** The one compact pill for several tags: `STALE +2` (the first tag and how many more). A single tag is shown as it is. */
export function compactTags(tags: readonly string[]): string {
  return tags.length > 1 ? `${tags[0]} +${tags.length - 1}` : (tags[0] ?? '')
}

/**
 * `label` is set where the status reads more than its word: a Pass with warn findings reads `Pass · N warnings`, as the
 * report's verdict does (R65).
 */
export interface StatusResult { status: Status; reason?: string; label?: string }

/** `Pass · 2 warnings` / `Pass · 1 warning`: the words the report uses for a PASS with warn findings (R65). */
export function passLabel(warnFindings: number): string | undefined {
  return warnFindings > 0 ? `Pass · ${warnFindings} warning${warnFindings === 1 ? '' : 's'}` : undefined
}

/**
 * The loads a GND-RISE names: those whose engine total (`load_total_v`) is over the budget while their rail drop alone is
 * not (the finding's own rule); without the totals, how many findings there are.
 */
function gndRiseLoads(d: DcResult, n: number): string {
  const t = d.load_total_v, b = d.budget_v
  const refs = t ? Object.keys(t).filter((r) => t[r] > b && (d.load_drops?.[r] ?? 0) <= b).sort() : []
  return refs.length ? refs.join(', ') : `${n} load${n === 1 ? '' : 's'}`
}

/** Ruling R27 for the active rail's net; any of the engine's PDN hold reasons (`PdnResult.hold`) holds it too. */
export function railStatus(cls: ClassifiedNet | undefined, dc: DcState, pdn: PdnState): StatusResult {
  const d = dc.result, p = pdn.result
  const fails: string[] = []
  if (d?.tree) {
    const hit = (rule: string) => d.findings.some((f) => f.rule === rule && f.severity === 'fail')
    if (hit('TREE-HEADROOM')) fails.push('a converter cannot hold its output')
    if (hit('TREE-RISE')) fails.push('a load can sit too far above its nominal voltage')
    if (hit('DC-DROP') || (d.passed === false && !fails.length)) fails.push('total DC drop is over budget at the worst load combination')
  } else if (d) {
    // GND-RISE (budget "rail+return"): a load that passes on its rail drop alone fails with its own GND rise
    const gndRise = d.findings.filter((f) => f.rule === 'GND-RISE' && f.severity === 'fail')
    if ((d.passed === false && !gndRise.length) || d.findings.some((f) => f.rule === 'DC-DROP' && f.severity === 'fail')) fails.push('DC IR drop is over budget')
    if (gndRise.length) fails.push(`DC IR drop + GND rise is over budget at ${gndRiseLoads(d, gndRise.length)} (GND-RISE)`)
  }
  if (p && (p.findings.some((f) => f.severity === 'fail') || p.markers.M1 !== null)) fails.push('PDN impedance exceeds its target')
  // a FAIL whose GND return was not solved names that too, as the engine's verdict does (docs/rpc.md)
  if (fails.length && d && d.passed === null && d.return_error) fails.push(`GND return not solved: ${d.return_error}`)
  if (fails.length) return { status: 'Fail', reason: fails.join('; ') }
  if (!d && !p) return { status: 'Not run', reason: 'no DC or PDN result yet' }

  const why: string[] = []
  if (!d) why.push('DC not run')
  else {
    // the budget includes the GND return but it was not solved: `passed` is null (not evaluated), never the rail drop alone
    if (d.passed === null) why.push(d.return_error ? `GND return not solved: ${d.return_error}` : 'DC budget not evaluated')
    if (!d.converged) why.push('DC did not converge')
    if (d.warnings.some((w) => w.severity === 'unvalidated')) why.push('DC result has unvalidated warnings')
  }
  if (!p) why.push('PDN not run')
  else {
    if (p.warnings.some((w) => w.severity === 'unvalidated')) why.push('PDN result has unvalidated warnings')
    if (pdnUnconfirmed(p)) why.push('model values pending confirmation')
    // the engine's own hold reasons, in the report's words (docs/rpc.md `hold`: a port in the relief form among them),
    // so the app never reads Pass where the report reads NOT SIGNED OFF
    why.push(...(p.hold ?? []))
  }
  if (isStale(dc) || isStale(pdn)) why.push('results are stale')
  if ((d && isLive(dc)) || (p && isLive(pdn))) why.push(LIVE_REASON)
  if (!cls?.confirmed) why.push('net class not confirmed')
  if (why.length) return { status: 'Not signed off', reason: [...new Set(why)].join('; ') }
  const warns = [...d!.findings, ...p!.findings].filter((f) => f.severity === 'warn').length
  const label = passLabel(warns)
  return label ? { status: 'Pass', label, reason: `${warns} warn finding${warns === 1 ? '' : 's'}: see Findings` } : { status: 'Pass' }
}

/** Status of one net (R27): the active rail's net by its results, every other net by its class. */
export function netStatus(net: string, cls: ClassifiedNet | undefined, rail: Rail | undefined, dc: DcState, pdn: PdnState): StatusResult {
  if (rail?.net === net) return railStatus(cls, dc, pdn)
  if (!cls?.confirmed) return { status: 'Review class', reason: 'classified automatically; confirm or override' }
  if (cls.cls === 'power') return { status: 'Not run', reason: 'not the active rail' }
  if (cls.cls === 'high_speed') return { status: 'Confirm IBIS', reason: 'IBIS models arrive in M2' }
  return { status: 'Planned', reason: 'no M1 analysis for this class' }
}
