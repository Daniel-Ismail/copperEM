import { useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useApp, useAppStore } from '../store/context'
import { eng } from '../format'
import type { Rail } from '../engine/types'
import { Section, useRail } from './common'
import { setupErrorField, type FieldKey } from './setupErrors'

const POSITIVE = 'must be a positive number'
// Engine defaults for a rail that does not give them (engine/src/emsolver/project.py rail_spec_from_dict).
const DEFAULT = { ripple_pct: 3, budget_pct: 3, fmax_hz: 100e6, temp_c: 20 }

const num = (t: string): number | null => (t.trim() === '' ? null : Number(t.trim()))
const positive = (t: string): number | null => { const v = num(t); return v !== null && Number.isFinite(v) && v > 0 ? v : null }
const finite = (t: string): number | null => { const v = num(t); return v !== null && Number.isFinite(v) ? v : null }
const str = (v: number) => String(Number(v.toPrecision(6)))

const inputStyle = {
  width: '100%', minWidth: 0, boxSizing: 'border-box', height: 20, padding: '0 6px', borderWidth: 1, borderStyle: 'solid', borderColor: '#343941', borderRadius: 3,
  background: '#141619', color: 'var(--text)', font: '11.5px var(--font-mono)',
} as const

type Drafts = Record<string, string>

interface Spec {
  key: FieldKey
  label: string
  aria: string
  unit?: string
  read: (r: Rail) => string
  check: (t: string) => string | null
  write: (t: string) => Partial<Rail>
}
const total = (r: Rail) => r.sinks.reduce((s, k) => s + (Number.isFinite(k.current_a) ? k.current_a : 0), 0)
const numField = (key: FieldKey, label: string, aria: string, unit: string, read: (r: Rail) => number, patch: (v: number) => Partial<Rail>, ok = positive): Spec => ({
  key, label, aria, unit, read: (r) => str(read(r)), check: (t) => (ok(t) === null ? (ok === finite ? 'must be a number' : POSITIVE) : null), write: (t) => patch(ok(t)!),
})
const refField = (key: FieldKey, label: string, aria: string, read: (r: Rail) => string, patch: (t: string) => Partial<Rail>): Spec => ({
  key, label, aria, read, check: (t) => (t.trim() === '' ? 'required' : null), write: (t) => patch(t.trim()),
})

const SPECS: Spec[] = [
  numField('voltage', 'Voltage', 'Voltage', 'V', (r) => r.voltage, (voltage) => ({ voltage })),
  refField('source', 'Source', 'Source ref', (r) => r.source.ref, (ref) => ({ source: { ref } })),
  numField('budget', 'Budget', 'Budget %', '%', (r) => r.budget_pct ?? DEFAULT.budget_pct, (budget_pct) => ({ budget_pct })),
  numField('ripple', 'Ripple', 'Ripple %', '%', (r) => r.ripple_pct ?? DEFAULT.ripple_pct, (ripple_pct) => ({ ripple_pct })),
  numField('load', 'Load step', 'Load step A', 'A', (r) => r.load_step_a ?? 0.5 * total(r), (load_step_a) => ({ load_step_a })),
  { ...numField('fmax', 'f_max', 'f_max MHz', 'MHz', (r) => (r.fmax_hz ?? DEFAULT.fmax_hz) / 1e6, (mhz) => ({ fmax_hz: mhz * 1e6 })),
    write: (t) => ({ fmax_hz: positive(t)! * 1e6 }) },
  numField('temp', 'Temp', 'Temperature °C', '°C', (r) => r.temp_c ?? DEFAULT.temp_c, (temp_c) => ({ temp_c }), finite),
  refField('port', 'Port', 'Port ref', (r) => r.port?.ref ?? r.sinks[0]?.ref ?? '', (ref) => ({ port: { ref } })),
  refField('refNet', 'Return net', 'Return net', (r) => r.ref_net ?? 'GND', (ref_net) => ({ ref_net })),
]
const SPEC = Object.fromEntries(SPECS.map((s) => [s.key, s])) as Record<string, Spec>

function Row({ k, label, errors, children, unit }: { k: FieldKey; label: string; errors: string[]; children: ReactNode; unit?: ReactNode }) {
  return (
    <div data-field={k} style={{ display: 'contents' }}>
      <span style={{ color: 'var(--muted)', paddingTop: 3, whiteSpace: 'nowrap' }}>{label}</span>
      <div style={{ minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>{children}{unit}</div>
        {errors.map((e, i) => (
          <div key={i} data-field-error="" role="alert" style={{ color: 'var(--fail-text)', fontSize: 10.5, lineHeight: '14px', whiteSpace: 'normal' }}>{e}</div>
        ))}
      </div>
    </div>
  )
}

/** ANALYSIS SETUP: the active rail's fields, Z_target derived live from them, and the Run buttons. */
function AnalysisSetupBody() {
  const store = useAppStore()
  const rail = useRail()
  const { activeRail, rails, classes, dcError, pdnError, running } = useApp(useShallow((s) => ({
    activeRail: s.activeRail,
    rails: s.project?.rails,
    classes: s.classes,
    dcError: s.dc.error, pdnError: s.pdn.error,
    running: s.running !== null,
  })))
  const powerNets = useMemo(() => classes.filter((c) => c.cls === 'power').map((c) => c.net), [classes])
  const [drafts, setDrafts] = useState<Drafts>({})

  if (!rail) {
    return <Section title="Analysis setup"><div style={{ padding: '8px 12px', color: 'var(--muted)' }}>Open a project to set up a rail.</div></Section>
  }

  // ---- values: the draft being typed, else the committed rail value ----
  const val = (id: string, committed: string) => drafts[id] ?? committed
  const sinkVal = (i: number, f: 'ref' | 'current') => val(`sink.${i}.${f}`, f === 'ref' ? rail.sinks[i].ref : str(rail.sinks[i].current_a))
  const fieldVal = (s: Spec) => val(s.key, s.read(rail))

  // ---- validation ----
  const errors: Record<string, string[]> = {}
  const add = (k: string, m: string) => { (errors[k] ??= []).push(m) }
  for (const s of SPECS) { const e = s.check(fieldVal(s)); if (e) add(s.key, e) }
  rail.sinks.forEach((_, i) => {
    if (sinkVal(i, 'ref').trim() === '') add('sinks', `sink ${i + 1}: required`)
    if (positive(sinkVal(i, 'current')) === null) add('sinks', `sink ${i + 1}: ${POSITIVE}`)
  })
  if (rail.sinks.length === 0) add('sinks', 'at least one sink is required')
  if (rail.net === '') add('net', 'required')
  const invalid = Object.keys(errors).length > 0

  // ---- derived ----
  const v = positive(val('voltage', str(rail.voltage)))
  const ripple = positive(fieldVal(SPEC.ripple)), step = positive(fieldVal(SPEC.load)), budget = positive(fieldVal(SPEC.budget))
  const z = v !== null && ripple !== null && step !== null ? (v * (ripple / 100)) / step : null

  // ---- engine messages: under the field they name, else above the Run buttons ----
  const messages = [...new Set([dcError, pdnError].filter((m): m is string => !!m))]
  const under: Record<string, string[]> = {}
  const loose: string[] = []
  for (const m of messages) {
    const hit = setupErrorField(m, rail)
    if (hit) (under[hit.key] ??= []).push(m)
    else loose.push(m)
  }
  const errs = (k: FieldKey) => [...(errors[k] ?? []), ...(under[k] ?? [])]

  // ---- editing: text is validated on every change; a valid value is committed to the rail on blur (or Enter) ----
  const setDraft = (id: string, t: string) => setDrafts((d) => ({ ...d, [id]: t }))
  const clearDraft = (id: string) => setDrafts((d) => { const { [id]: _, ...rest } = d; return rest })
  const commit = (s: Spec) => {
    const t = drafts[s.key]
    if (t === undefined) return
    if (s.check(t) !== null) return
    const patch = s.write(t)
    if (s.read({ ...rail, ...patch }) !== s.read(rail)) store.getState().updateRail(activeRail, patch) // an unchanged value is not an edit
    clearDraft(s.key)
  }
  const commitSinks = (sinks: Rail['sinks']) => { store.getState().updateRail(activeRail, { sinks }); setDrafts((d) => Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith('sink.')))) }
  const commitSink = (i: number) => {
    const ref = sinkVal(i, 'ref').trim(), cur = positive(sinkVal(i, 'current'))
    if (ref === '' || cur === null) return
    if (ref === rail.sinks[i].ref && cur === rail.sinks[i].current_a) { clearDraft(`sink.${i}.ref`); clearDraft(`sink.${i}.current`); return }
    commitSinks(rail.sinks.map((s, k) => (k === i ? { ref, current_a: cur } : s)))
  }
  const onKey = (blur: () => void) => (e: KeyboardEvent) => { if (e.key === 'Enter') blur() }

  const run = (f: () => Promise<void>) => { void f() }
  const disabled = invalid || running

  const netOptions = powerNets.includes(rail.net) || rail.net === '' ? powerNets : [rail.net, ...powerNets]
  const textField = (s: Spec) => (
    <Row key={s.key} k={s.key} label={s.label} errors={errs(s.key)}
      unit={s.key === 'budget' && v !== null && budget !== null ? <span className="mono" style={{ color: 'var(--muted)', whiteSpace: 'nowrap' }}>{`= ${eng((v * budget) / 100, 'V')}`}</span>
        : s.unit ? <span style={{ color: 'var(--muted)', width: 24 }}>{s.unit}</span> : undefined}>
      <input aria-label={s.aria} aria-invalid={errs(s.key).length > 0 || undefined} value={fieldVal(s)} spellCheck={false}
        style={{ ...inputStyle, ...(s.key === 'budget' ? { width: 56, flex: '0 0 auto' } : {}), ...(errs(s.key).length ? { borderColor: 'var(--fail)' } : {}) }}
        onChange={(e) => setDraft(s.key, e.target.value)} onBlur={() => commit(s)} onKeyDown={onKey(() => commit(s))} />
    </Row>
  )

  return (
    <Section title="Analysis setup">
      <div style={{ display: 'grid', gridTemplateColumns: 'auto minmax(0, 1fr)', gap: '4px 10px', padding: '8px 12px', fontSize: 11.5 }}>
        {/* I8: the project's rails; switching shows that rail's setup and its own results. Fixed while a run is in progress. */}
        <div data-field="rail" style={{ display: 'contents' }}>
          <span style={{ color: 'var(--muted)', paddingTop: 3, whiteSpace: 'nowrap' }}>Rail</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0 }}>
            <select className="sel" aria-label="Rail" value={String(activeRail)} disabled={running} style={{ flex: '1 1 0', minWidth: 0 }}
              onChange={(e) => {
                if (e.target.value === 'add') store.getState().addRail()
                else store.getState().setActiveRail(Number(e.target.value))
              }}>
              {(rails ?? []).map((r, i) => <option key={i} value={String(i)}>{`${i + 1} · ${r.net || 'no net'}`}</option>)}
              <option value="add">Add rail…</option>
            </select>
            <button type="button" className="ib" aria-label="Remove rail" title="Remove this rail and its results"
              disabled={running || (rails?.length ?? 0) <= 1} style={{ width: 18, height: 18, flex: '0 0 18px', fontSize: 14 }}
              onClick={() => store.getState().removeRail(activeRail)}>×</button>
          </div>
        </div>
        <Row k="net" label="Net" errors={errs('net')}>
          <select className="sel" aria-label="Net" value={rail.net} style={{ width: '100%', minWidth: 0 }}
            onChange={(e) => store.getState().updateRail(activeRail, { net: e.target.value })}>
            {rail.net === '' && <option value="" disabled>Choose a power net</option>}
            {netOptions.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </Row>
        {(['voltage', 'source'] as const).map((k) => textField(SPEC[k]))}
        <Row k="sinks" label="Sinks" errors={errs('sinks')}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 3, width: '100%' }}>
            {rail.sinks.map((_, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <input aria-label={`Sink ${i + 1} ref`} value={sinkVal(i, 'ref')} spellCheck={false} style={{ ...inputStyle, flex: '1 1 0' }}
                  onChange={(e) => setDraft(`sink.${i}.ref`, e.target.value)} onBlur={() => commitSink(i)} onKeyDown={onKey(() => commitSink(i))} />
                <input aria-label={`Sink ${i + 1} current A`} value={sinkVal(i, 'current')} spellCheck={false} style={{ ...inputStyle, flex: '1 1 0' }}
                  onChange={(e) => setDraft(`sink.${i}.current`, e.target.value)} onBlur={() => commitSink(i)} onKeyDown={onKey(() => commitSink(i))} />
                <span style={{ color: 'var(--muted)', width: 10 }}>A</span>
                <button type="button" className="ib" aria-label={`Remove sink ${i + 1}`} title="Remove sink"
                  style={{ width: 18, height: 18, flex: '0 0 18px', fontSize: 14 }} onClick={() => commitSinks(rail.sinks.filter((_, k) => k !== i))}>×</button>
              </div>
            ))}
            <button type="button" className="btn" aria-label="Add sink" style={{ height: 20, alignSelf: 'flex-start', padding: '0 8px', fontSize: 11 }}
              onClick={() => commitSinks([...rail.sinks, { ref: '', current_a: 1 }])}>+ Add sink</button>
          </div>
        </Row>
        {(['budget', 'ripple', 'load', 'fmax', 'temp', 'port', 'refNet'] as const).map((k) => textField(SPEC[k]))}
        <span style={{ color: 'var(--muted)' }}>Z_target</span>
        <div title="Z_target = V · ripple / ΔI" style={{ display: 'flex', alignItems: 'baseline', gap: 6, minWidth: 0 }}>
          <span className="mono" style={{ color: 'var(--text)', fontWeight: 500 }}>{z === null ? '—' : eng(z, 'Ω')}</span>
          <span style={{ color: 'var(--muted)', fontSize: 10.5, whiteSpace: 'nowrap' }}>V · ripple / ΔI</span>
        </div>
      </div>
      {loose.length > 0 && (
        <div data-run-error="" role="alert" style={{ padding: '0 12px 6px', color: 'var(--fail-text)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' }}>
          {loose.map((m, i) => <div key={i}>{m}</div>)}
        </div>
      )}
      <div style={{ display: 'flex', gap: 6, padding: '2px 12px 10px' }}>
        <button type="button" className="btn" disabled={disabled} onClick={() => run(store.getState().runDc)}>Run DC</button>
        <button type="button" className="btn" disabled={disabled} onClick={() => run(store.getState().runPdn)}>Run PDN</button>
        <button type="button" className="btn" disabled={disabled}
          style={disabled ? undefined : { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' }}
          onClick={() => run(store.getState().runAll)}>Run all</button>
      </div>
    </Section>
  )
}

/** Field drafts belong to one rail of one project: a different rail or project starts with none. */
export function AnalysisSetup() {
  const { activeRail, path, boardId } = useApp(useShallow((s) => ({ activeRail: s.activeRail, path: s.project?.path, boardId: s.project?.board.board_id })))
  return <AnalysisSetupBody key={`${activeRail}|${path ?? ''}|${boardId ?? ''}`} />
}
