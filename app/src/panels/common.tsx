import type { ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useApp } from '../store/context'
import { Tag } from '../board/overlays/Tag'
import type { Rail } from '../engine/types'
import { dcTags, isLive, isStale } from '../nets/status'
import type { DcResult } from '../store/store'

/** One right-column section: a sticky header over its body. The column scrolls, the headers stay visible. */
export function Section({ title, right, first, children }: { title: string; right?: ReactNode; first?: boolean; children: ReactNode }) {
  return (
    <section aria-label={title} style={{ flex: '0 0 auto' }}>
      <div className="ph" style={{
        position: 'sticky', top: 0, zIndex: 2, borderTop: first ? undefined : '1px solid var(--line)',
      }}>
        {title}
        {right ? <span style={{ marginLeft: 'auto', textTransform: 'none', letterSpacing: 0, fontWeight: 500, color: 'var(--muted)' }}>{right}</span> : null}
      </div>
      {children}
    </section>
  )
}

/** Label / value row of the dense key-value grid (mockup `.kv`). */
export function KV({ label, children, solved }: { label: string; children: ReactNode; solved?: boolean }) {
  return (
    <div data-solved={solved ? '' : undefined} style={{ display: 'flex', alignItems: 'baseline', gap: 8, minHeight: 18, whiteSpace: 'nowrap', minWidth: 0 }}>
      <span style={{ color: 'var(--muted)', flex: '0 0 auto', width: 76 }}>{label}</span>
      <span className="mono" style={{ color: '#D4D8DE', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{children}</span>
    </div>
  )
}

/** The provenance tags of what `useDcView` returns (its `stale` already folds in a stale live board). */
export function dcViewTags(v: { result: DcResult | undefined; stale: boolean; live: boolean }): string[] {
  return dcTags({ stale: v.stale, live: v.live ? { stale: v.stale } : undefined, result: v.result })
}

/** The current DC result for the loaded geometry: a result solved on other geometry is never shown as current (T11 rule). */
export function useDcView(): { result: DcResult | undefined; stale: boolean; live: boolean; other: boolean; unvalidated: boolean } {
  return useApp(useShallow((s) => {
    const r = s.dc.result
    const current = r !== undefined && s.dc.forGeometry === s.geometry
    return { result: current ? r : undefined, stale: isStale(s.dc), live: current && isLive(s.dc), other: r !== undefined && !current, unvalidated: current && dcTags({ stale: s.dc.stale, live: s.dc.live, result: r }).includes('UNVALIDATED') }
  }))
}

export function useRail(): Rail | undefined {
  return useApp((s) => s.project?.rails[s.activeRail])
}

export function Converged({ converged }: { converged: boolean }) {
  return (
    <span style={{ font: '500 11px var(--font-ui)', whiteSpace: 'nowrap', color: converged ? 'var(--ok)' : 'var(--fail-text)' }}>
      {converged ? '✓ converged' : '✗ not converged'}
    </span>
  )
}

/** Convergence state, plus the STALE and UNVALIDATED pills when they apply: sits next to a solved number. */
export function Provenance({ converged, stale, unvalidated, live }: { converged: boolean; stale: boolean; unvalidated: boolean; live?: boolean }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', whiteSpace: 'nowrap', marginLeft: 8 }}>
      <Converged converged={converged} />
      {stale ? <Tag text="STALE" /> : live && <Tag text="LIVE" />}
      {unvalidated && <Tag text="UNVALIDATED" />}
    </span>
  )
}

/** The provenance of a number from the GND return solve: the return's own convergence and unvalidated warnings (with
 * the switch off they are not in the rail's top-level warnings), never the rail's. */
export function ReturnProvenance({ ret, stale }: { ret: Pick<DcResult, 'converged' | 'warnings'>; stale: boolean }) {
  return <Provenance converged={ret.converged} stale={stale} unvalidated={dcTags({ stale: false, result: ret }).includes('UNVALIDATED')} />
}

export const muted = { color: 'var(--muted)' } as const
