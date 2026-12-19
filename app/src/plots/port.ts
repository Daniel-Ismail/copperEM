import { useShallow } from 'zustand/react/shallow'
import type { PdnResult, Rail } from '../engine/types'
import { useApp } from '../store/context'

/** The rail's sign-off port: its `port`, else its first sink (as the engine reads the rail). */
export const signoffRef = (rail: Rail | undefined): string | undefined => rail?.port?.ref || rail?.sinks[0]?.ref

/** The other load ports of a result whose |Z| it carries on its own `f` (`other_loads`), in ref order. */
export const otherLoads = (r: PdnResult): string[] =>
  Object.keys(r.other_loads ?? {}).filter((k) => r.other_loads![k].length === r.f.length).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }))

export interface ShownPort {
  /** the port whose |Z| is shown */
  ref: string
  /** it is the sign-off port: `z` is the result's own, with its band, markers and A/B curves */
  signoff: boolean
  /** |Z| on the result's `f` */
  z: number[]
  signoffRef: string
  others: string[]
}

/**
 * The port the PDN tab shows: the selected load port (`pdnPort`) when the result has its curve, else the sign-off port
 * of the rail as solved.
 */
export function useShownPort(r: PdnResult): ShownPort {
  const { selected, rail } = useApp(useShallow((s) => ({ selected: s.pdnPort, rail: s.pdn.forRail ?? s.project?.rails[s.activeRail] })))
  const sign = signoffRef(rail) ?? '—'
  const others = otherLoads(r).filter((o) => o !== sign)
  return selected && others.includes(selected)
    ? { ref: selected, signoff: false, z: r.other_loads![selected], signoffRef: sign, others }
    : { ref: sign, signoff: true, z: r.z, signoffRef: sign, others }
}
