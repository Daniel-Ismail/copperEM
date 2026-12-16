import { useShallow } from 'zustand/react/shallow'
import { useApp, useAppStore } from '../store/context'
import { Tag } from '../board/overlays/Tag'
import { eng } from '../format'
import type { DecapGroup, PdnResult, Rail, Warning } from '../engine/types'
import { Converged, KV, Section, muted, useDcView, useRail } from './common'

// engine/src/emsolver/dc/run.py CONVERGENCE_TOL: refinement stops when the max drop moves by less than this.
const TOLERANCE = 'Δ < 2 %'
// Decap model field (as in DecapGroup.unconfirmed_fields) -> key of the project file's [[rail.decap]] entry (pipeline._DECAP_FIELDS).
// `esl_body` (computed mounting L on): the body ESL of one part, confirmed by an `esl_body_h` override. `mount` (the
// computed mounting L) is not a value the user confirms: it counts as confirmed only while its validation passes and no
// part fell back to the flat default, so it has no key here.
export const OVERRIDE_KEY = { c: 'c_f', esr: 'esr_ohm', esl: 'esl_h', esl_body: 'esl_body_h', derate: 'derate' } as const
type ModelField = keyof typeof OVERRIDE_KEY
const FIELD_TEXT: Record<ModelField, (g: DecapGroup) => string> = {
  c: (g) => `C ${eng(g.c, 'F')}`, esr: (g) => `esr ${eng(g.esr, 'Ω')}`, esl: (g) => `esl ${eng(g.esl, 'H')}`,
  esl_body: (g) => `body esl ${g.esl_body === null ? '—' : eng(g.esl_body, 'H')}`, derate: (g) => `derate ${g.derate.toFixed(2)}`,
}
const isField = (f: string): f is ModelField => f in OVERRIDE_KEY
/** The value an unconfirmed field is confirmed with: the one the result shows (`esl_body` only when it has one). */
const fieldValue = (g: DecapGroup, f: ModelField): number | null => (f === 'esl_body' ? g.esl_body : g[f])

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
  const { result, stale: dcStale } = useDcView()
  const pdn = useApp(useShallow((s) => ({ result: s.pdn.result, stale: s.pdn.stale })))
  const stale = (!!result && dcStale) || (!!pdn.result && pdn.stale)

  // why the GND return was not solved: with the return in the budget the rail cannot be signed off without it
  const returnError: Warning[] = result?.return_error
    ? [{ text: `GND return not solved: ${result.return_error}`, severity: result.budget_mode === 'rail+return' ? 'unvalidated' : 'caution' }]
    : []
  const warnings = [
    ...(result?.warnings ?? []).map((w) => ({ from: 'DC', w })),
    ...returnError.map((w) => ({ from: 'GND', w })),
    ...(pdn.result?.warnings ?? []).map((w) => ({ from: 'PDN', w })),
  ]
  const unvalidated = warnings.filter((x) => x.w.severity === 'unvalidated')
  const cautions = warnings.filter((x) => x.w.severity === 'caution')
  const pending = (pdn.result?.decaps ?? []).filter((d) => !d.confirmed)
  const band = result && Array.isArray(result.band_v) ? result.band_v : null

  const confirm = (g: DecapGroup) => {
    if (!rail) return
    // The engine confirms a model field only when the override names it, so write every unconfirmed field with the value shown.
    const entry: Record<string, unknown> = {}
    for (const f of g.unconfirmed_fields) {
      if (!isField(f)) continue
      const v = fieldValue(g, f)
      if (v !== null) entry[OVERRIDE_KEY[f]] = v
    }
    // R16: this marks results stale; the user re-runs
    store.getState().updateRail(activeRail, { decap: withDecapOverride(rail.decap, g.name, entry) })
  }

  return (
    <Section title="Run quality">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 3, padding: '8px 12px' }}>
        <KV label="Mesh">
          {result
            ? <>{`${Number(result.h_mm.toPrecision(3))} mm · Δ ${result.delta === null ? '—' : (result.delta * 100).toFixed(2)} %`}</>
            : <span style={muted}>no DC result</span>}
          {stale && <Tag text="STALE" />}
        </KV>
        {result && <KV label="Convergence"><Converged converged={result.converged} /></KV>}
        {result?.return && (
          <KV label="Return (GND)">
            {`${Number(result.return.h_mm.toPrecision(3))} mm · Δ ${result.return.delta === null ? '—' : (result.return.delta * 100).toFixed(2)} % `}
            <Converged converged={result.return.converged} />
            {result.return.warnings.some((w) => w.severity === 'unvalidated') && <Tag text="UNVALIDATED" />}
          </KV>
        )}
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
              {g.unconfirmed_fields.includes('mount') && (
                <span style={{ color: 'var(--muted)', fontSize: 10.5, whiteSpace: 'normal' }}>
                  {`mount L: ${mountPendingWhy(pdn.result!, g)}; not confirmed by hand (a total ESL override replaces it)`}
                </span>
              )}
              <span style={{ color: 'var(--muted)', fontSize: 10.5, whiteSpace: 'nowrap' }}>{`${g.n} × · model source ${g.source}`}</span>
              <button type="button" className="btn" style={{ alignSelf: 'flex-start', height: 22 }} onClick={() => confirm(g)}>Confirm</button>
            </div>
          ))}
        </div>
      )}
    </Section>
  )
}
