import type { ClassifiedNet, PdnResult, Rail } from '../engine/types'
import type { DcState, PdnState } from '../store/store'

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

export interface StatusResult { status: Status; reason?: string }

/** Ruling R27 for the active rail's net. */
export function railStatus(cls: ClassifiedNet | undefined, dc: DcState, pdn: PdnState): StatusResult {
  const d = dc.result, p = pdn.result
  const fails: string[] = []
  if (d && d.passed === false) fails.push('DC IR drop is over budget')
  if (p && (p.findings.some((f) => f.severity === 'fail') || p.markers.M1 !== null)) fails.push('PDN impedance exceeds its target')
  if (fails.length) return { status: 'Fail', reason: fails.join('; ') }
  if (!d && !p) return { status: 'Not run', reason: 'no DC or PDN result yet' }

  const why: string[] = []
  if (!d) why.push('DC not run')
  else {
    if (!d.converged) why.push('DC did not converge')
    if (d.warnings.some((w) => w.severity === 'unvalidated')) why.push('DC result has unvalidated warnings')
  }
  if (!p) why.push('PDN not run')
  else {
    if (p.warnings.some((w) => w.severity === 'unvalidated')) why.push('PDN result has unvalidated warnings')
    if (pdnUnconfirmed(p)) why.push('model values pending confirmation')
  }
  if (dc.stale || pdn.stale) why.push('results are stale')
  if (!cls?.confirmed) why.push('net class not confirmed')
  return why.length ? { status: 'Not signed off', reason: why.join('; ') } : { status: 'Pass' }
}

/** Status of one net (R27): the active rail's net by its results, every other net by its class. */
export function netStatus(net: string, cls: ClassifiedNet | undefined, rail: Rail | undefined, dc: DcState, pdn: PdnState): StatusResult {
  if (rail?.net === net) return railStatus(cls, dc, pdn)
  if (!cls?.confirmed) return { status: 'Review class', reason: 'classified automatically; confirm or override' }
  if (cls.cls === 'power') return { status: 'Not run', reason: 'not the active rail' }
  if (cls.cls === 'high_speed') return { status: 'Confirm IBIS', reason: 'IBIS models arrive in M2' }
  return { status: 'Planned', reason: 'no M1 analysis for this class' }
}
