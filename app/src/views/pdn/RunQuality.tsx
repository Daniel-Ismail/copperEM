import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../../board/overlays/Tag'
import { pdnModel, type PdnResult } from '../../engine/types'
import { eng } from '../../format'
import { Converged, KV, Section, muted } from '../../panels/common'
import { LEGACY } from '../../plots/curves'
import { useApp } from '../../store/context'

// engine/src/emsolver/pdn/plane/run.py (spec §5.6): converged when max Δ|Z| ≤ 3 % up to f_max and peaks move ≤ 1 %.
const TOLERANCE = 'Δ ≤ 3 % · peak ≤ 1 %'

const mm = (v: number) => `${Number(v.toPrecision(3))} mm`
const pct = (v: number | null) => (v === null || !Number.isFinite(v) ? '—' : `${(v * 100).toPrecision(v * 100 >= 1 ? 3 : 2)} %`)

/**
 * RUN QUALITY of the PDN result: the plane model's mesh pair (h and h/2), the change between them, convergence, the modal
 * sweep's guard error, unknowns and solve time; the full-wave check's mesh and f_lo once there are any. A legacy-model
 * result (no `model`) has no plane mesh: only its model is named.
 */
export function RunQuality({ r }: { r: PdnResult }) {
  const fw = useApp(useShallow((s) => ({
    cells: s.fullwave.estimate?.cells,
    fLo: s.fullwave.result && s.fullwave.forPdnJob === s.pdn.jobId ? s.fullwave.result.f_lo_hz : s.fullwave.estimate?.f_lo_hz,
    stale: s.fullwave.stale && !!s.fullwave.result,
  })))
  const q = r.quality
  const plane = pdnModel(r) === '2d'
  const valid = r.plane_validated
  return (
    <Section title="Run quality">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 3, padding: '8px 12px' }}>
        <KV label="Model">
          {plane ? '2D plane model' : LEGACY.label}
          {plane && valid && !valid[0] && <Tag text="UNVALIDATED" title={valid[1]} />}
        </KV>
        {plane && q && (
          <>
            <KV label="h">{mm(q.h_mm)}</KV>
            <KV label="h/2">{q.h2_mm === null ? <span style={muted}>— (one mesh)</span> : mm(q.h2_mm)}</KV>
            <KV label="Δ |Z|">{`${pct(q.delta)} · peak ${pct(q.peak_shift)}`}</KV>
            <KV label="Tolerance">{TOLERANCE}</KV>
            <KV label="Convergence"><Converged converged={q.converged} /></KV>
            <KV label="Guard error">{q.modes > 0 ? `${pct(q.guard_err)} · ${q.modes} modes` : 'direct solves'}</KV>
            <KV label="Unknowns">{String(q.unknowns)}</KV>
            <KV label="Solve time">{eng(q.solve_s, 's')}</KV>
          </>
        )}
        {plane && valid && (
          <KV label="Validation">
            <span title={valid[1]} style={{ color: valid[0] ? 'var(--ok)' : 'var(--warn)' }}>{valid[0] ? 'cases within tolerance' : 'cases fail'}</span>
          </KV>
        )}
        {(fw.cells !== undefined || fw.fLo !== undefined) && (
          <KV label="Full-wave">
            {[fw.cells !== undefined ? `${eng(fw.cells, '')} cells` : null, fw.fLo !== undefined ? `f_lo ${eng(fw.fLo, 'Hz')}` : null].filter(Boolean).join(' · ')}
            {fw.stale && <Tag text="STALE" />}
          </KV>
        )}
      </div>
    </Section>
  )
}
