import { useShallow } from 'zustand/react/shallow'
import { useApp, useAppStore } from '../store/context'
import { Tag } from '../board/overlays/Tag'
import { eng } from '../format'
import { isLive, isStale } from '../nets/status'
import type { DecapGroup, Warning } from '../engine/types'
import { Converged, KV, Section, muted, useDcView, useRail } from './common'

// engine/src/emsolver/dc/run.py CONVERGENCE_TOL: refinement stops when the max drop moves by less than this.
const TOLERANCE = 'Δ < 2 %'
// Decap model field (as in DecapGroup.unconfirmed_fields) -> key of the project file's [[rail.decap]] entry (pipeline._DECAP_FIELDS).
const OVERRIDE_KEY = { c: 'c_f', esr: 'esr_ohm', esl: 'esl_h', derate: 'derate' } as const
type ModelField = keyof typeof OVERRIDE_KEY
const FIELD_TEXT: Record<ModelField, (g: DecapGroup) => string> = {
  c: (g) => `C ${eng(g.c, 'F')}`, esr: (g) => `esr ${eng(g.esr, 'Ω')}`, esl: (g) => `esl ${eng(g.esl, 'H')}`, derate: (g) => `derate ${g.derate.toFixed(2)}`,
}
const isField = (f: string): f is ModelField => f in OVERRIDE_KEY

function WarningList({ items, colour }: { items: { from: string; w: Warning }[]; colour: string }) {
  return (
    <>
      {items.map(({ from, w }, i) => (
        <div key={i} style={{ display: 'flex', gap: 6, padding: '1px 12px', lineHeight: '15px', alignItems: 'baseline' }}>
          <span className="mono" style={{ color: 'var(--muted)', fontSize: 10, flex: '0 0 auto' }}>{from}</span>
          <span style={{ color: colour, whiteSpace: 'normal', minWidth: 0 }}>{w.text}</span>
        </div>
      ))}
    </>
  )
}

/** RUN QUALITY: mesh, convergence, solver, tolerance band, validation with its warnings, and the decap models awaiting confirmation. */
export function RunQuality() {
  const store = useAppStore()
  const rail = useRail()
  const activeRail = useApp((s) => s.activeRail)
  const { result, stale: dcStale, live: dcLive } = useDcView()
  const pdn = useApp(useShallow((s) => ({ result: s.pdn.result, stale: isStale(s.pdn), live: isLive(s.pdn) })))
  const stale = (!!result && dcStale) || (!!pdn.result && pdn.stale)
  const live = (!!result && dcLive) || (!!pdn.result && pdn.live)

  const warnings = [
    ...(result?.warnings ?? []).map((w) => ({ from: 'DC', w })),
    ...(pdn.result?.warnings ?? []).map((w) => ({ from: 'PDN', w })),
  ]
  const unvalidated = warnings.filter((x) => x.w.severity === 'unvalidated')
  const cautions = warnings.filter((x) => x.w.severity === 'caution')
  const pending = (pdn.result?.decaps ?? []).filter((d) => !d.confirmed)
  const band = result && Array.isArray(result.band_v) ? result.band_v : null

  const confirm = (g: DecapGroup) => {
    if (!rail) return
    // The engine confirms a model field only when the override names it, so write every unconfirmed field with the value shown.
    const entry: Record<string, unknown> = { name: g.name, source: 'user', confirmed: true }
    for (const f of g.unconfirmed_fields) if (isField(f)) entry[OVERRIDE_KEY[f]] = g[f]
    const decap = [...(rail.decap ?? [])]
    const i = decap.findIndex((o) => o.name === g.name)
    if (i >= 0) decap[i] = { ...decap[i], ...entry }
    else decap.push(entry)
    store.getState().updateRail(activeRail, { decap }) // R16: this marks results stale; the user re-runs
  }

  return (
    <Section title="Run quality">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 3, padding: '8px 12px' }}>
        <KV label="Mesh">
          {result
            ? <>{`${Number(result.h_mm.toPrecision(3))} mm · Δ ${result.delta === null ? '—' : (result.delta * 100).toFixed(2)} %`}</>
            : <span style={muted}>no DC result</span>}
          {stale ? <Tag text="STALE" /> : live && <Tag text="LIVE" />}
        </KV>
        {result && <KV label="Convergence"><Converged converged={result.converged} /></KV>}
        <KV label="Solver">FD sheet · direct / AMG-CG</KV>
        <KV label="Tolerance">{TOLERANCE}</KV>
        <KV label="Cu ±10 %">{band ? `${(band[0] * 1000).toFixed(1)}–${(band[1] * 1000).toFixed(1)} mV` : <span style={muted}>—</span>}</KV>
        <KV label="Validation">
          {!result && !pdn.result ? <span style={muted}>—</span>
            : unvalidated.length > 0 ? <Tag text="UNVALIDATED" /> : <span style={{ color: 'var(--ok)' }}>Validated</span>}
        </KV>
        {pdn.result && (
          <KV label="Models">
            {pending.length > 0
              ? <span style={{ color: 'var(--warn)' }}>{`${pending.length} pending confirmation`}</span>
              : <span style={{ color: 'var(--ok)' }}>all confirmed</span>}
          </KV>
        )}
      </div>
      {unvalidated.length > 0 && <WarningList items={unvalidated} colour="var(--warn)" />}
      {cautions.length > 0 && <WarningList items={cautions} colour="var(--text-2)" />}
      {pending.length > 0 && (
        <div role="group" aria-label="Pending confirmation" style={{ margin: '6px 0 0', borderTop: '1px solid var(--line-soft)', padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ color: 'var(--warn)', fontWeight: 600, fontSize: 11 }}>Pending confirmation</div>
          {pending.map((g) => (
            <div key={g.name} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              <span className="mono" style={{ color: 'var(--text)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{g.name}</span>
              <span className="mono" style={{ color: 'var(--text-2)', fontSize: 11, whiteSpace: 'nowrap' }}>
                {g.unconfirmed_fields.filter(isField).map((f) => FIELD_TEXT[f](g)).join(' · ')}
              </span>
              <span style={{ color: 'var(--muted)', fontSize: 10.5, whiteSpace: 'nowrap' }}>{`${g.n} × · model source ${g.source}`}</span>
              <button type="button" className="btn" style={{ alignSelf: 'flex-start', height: 22 }} onClick={() => confirm(g)}>Confirm</button>
            </div>
          ))}
        </div>
      )}
    </Section>
  )
}
