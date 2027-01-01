import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { DecapGroup, Rail, RailLoadOption, RailSuggestion } from '../engine/types'
import { eng } from '../format'
import { OVERRIDE_KEY, confirmEntry, isField, withDecapOverride, type ModelField } from '../nets/decap'
import { Assumed } from '../panels/Assumed'
import { Hint } from '../panels/Hint'
import type { HintKey } from '../panels/hints'
import { DEFAULT, SPEC, finite, positive, str, total } from '../panels/railFields'
import { parseCurrent } from '../panels/railSetup'
import { useApp, useAppStore } from '../store/context'
import { stepIsDefault } from '../store/store'

const input = { minWidth: 0, height: 24, padding: '0 7px', font: '12px var(--font-mono)' } as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const unitStyle = { flex: '0 0 auto', color: 'var(--muted)' } as const
const label = (o: { ref: string; value: string }) => (o.value && o.value !== o.ref ? `${o.ref} · ${o.value}` : o.ref)
const byRef = new Intl.Collator('en', { numeric: true }).compare

/** Every value the check of the active rail uses. What differs from board to board is in view; the rest is folded away. */
export function KicadSetup({ busy, onBlocked }: { busy: boolean; onBlocked: (why: string | null) => void }) {
  const store = useAppStore()
  const { rail, active, boardId, overrides, decaps } = useApp(useShallow((s) => ({
    rail: s.project?.rails[s.activeRail], active: s.activeRail, boardId: s.project?.board.board_id, overrides: s.project?.overrides,
    decaps: s.pdn.forGeometry === s.geometry && s.pdn.forRail?.net === s.project?.rails[s.activeRail]?.net ? s.pdn.result?.decaps : undefined,
  })))
  const [found, setFound] = useState<RailSuggestion[]>([])
  useEffect(() => {
    if (busy || !boardId) return
    let gone = false
    // without them the parts are typed in place of picked
    store.getState().suggestRails().then((r) => { if (!gone) setFound(r.rails) }, () => {})
    return () => { gone = true }
  }, [store, boardId, overrides, busy])

  // ---- what keeps Run from starting: a field with no usable value ----
  const [bad, setBad] = useState<Record<string, string>>({})
  const mark = (id: string, why: string | null) => setBad((b) => {
    if ((b[id] ?? null) === why) return b
    const { [id]: _, ...rest } = b
    return why === null ? rest : { ...rest, [id]: why }
  })
  const blocked = Object.values(bad)[0] ?? null
  const report = useRef(onBlocked)
  report.current = onBlocked
  useEffect(() => { report.current(blocked) }, [blocked])
  useEffect(() => () => report.current(null), [])

  if (!rail) return null
  const s = found.find((x) => x.net === rail.net)
  const set = (patch: Partial<Rail>) => store.getState().updateRail(active, patch)
  const field = (k: 'voltage' | 'budget' | 'ripple' | 'load' | 'fmax' | 'temp', text: string, more?: ReactNode, reset?: Partial<Rail>) => (
    <Row label={text} hint={k}>
      <Value id={k} aria={text} value={SPEC[k].read(rail)} check={SPEC[k].check} disabled={busy} mark={mark}
        onReset={reset && (() => set(reset))} onCommit={(t) => set(SPEC[k].write(t))} />
      <span style={unitStyle}>{SPEC[k].unit}</span>{more}
    </Row>
  )
  const part = (k: 'source' | 'port', text: string, options: { ref: string; value: string }[] | undefined) => (
    <Row label={text} hint={k}>
      {options?.length
        ? <Pick aria={text} value={SPEC[k].read(rail)} options={options} disabled={busy} onPick={(t) => set(SPEC[k].write(t))} />
        : <Value id={k} aria={text} value={SPEC[k].read(rail)} check={SPEC[k].check} disabled={busy} mark={mark} wide onCommit={(t) => set(SPEC[k].write(t))} />}
    </Row>
  )
  const sinks = new Set(rail.sinks.map((k) => k.ref))
  const source = s?.sources.find((o) => o.ref === rail.source.ref)
  const ret = rail.return_source?.ref ?? ''
  const setReturn = (ref: string) => set(SPEC.returnSource.write(ref))
  const valueOf = (ref: string) => s?.loads.find((l) => l.ref === ref)?.value ?? ''
  const budget = rail.voltage * (rail.budget_pct ?? DEFAULT.budget_pct) / 100
  const step = rail.load_step_a ?? 0.5 * total(rail)
  const target = rail.voltage * (rail.ripple_pct ?? DEFAULT.ripple_pct) / 100 / step
  const changed = [
    !stepIsDefault(rail), (rail.fmax_hz ?? DEFAULT.fmax_hz) !== DEFAULT.fmax_hz, !!rail.port && rail.port.ref !== rail.sinks[0]?.ref,
    (rail.ref_net ?? 'GND') !== (s?.ref_net ?? 'GND'), !!rail.vrm, !rail.gnd_in_budget, !rail.computed_mount_l,
  ].filter(Boolean).length
  const open = (decaps ?? []).filter((g) => pendingOf(g, rail).length || mountPending(g, rail)).length

  return (
    <>
      <Group title="Supply">
        {field('voltage', 'Voltage')}
        {part('source', 'Source', s?.sources.filter((o) => !sinks.has(o.ref)))}
        {/* only where it matters: a source with a ground pad takes its own return current back */}
        {(ret || (source && !source.on_ref_net)) && (
          <Row label="Return source" hint="returnSource">
            {s?.returns.length
              ? <Pick aria="Return source" value={ret} options={s.returns.filter((o) => !sinks.has(o.ref))} none={source?.on_ref_net ? `${source.ref} (the source)` : undefined} disabled={busy} onPick={setReturn} />
              : <Value id="returnSource" aria="Return source" value={ret} check={SPEC.returnSource.check} disabled={busy} mark={mark} wide onCommit={setReturn} />}
            {!ret && source && (source.return_ref && !sinks.has(source.return_ref)
              ? <button type="button" className="btn" disabled={busy} title={`${source.return_ref}: ${source.return_reason}`} style={{ height: 22 }} onClick={() => setReturn(source.return_ref!)}>{`Use ${source.return_ref}`}</button> : null)}
            {!ret && <div style={{ ...help, flex: '1 0 100%', color: 'var(--warn)' }}>{`${rail.source.ref} has no ground pad. ${source?.return_ref ? `Suggested: ${source.return_ref}, ${source.return_reason}.` : 'Choose the regulator that makes this supply.'}`}</div>}
          </Row>
        )}
      </Group>
      <Loads rail={rail} options={s?.loads.filter((l) => l.ref !== rail.source.ref)} valueOf={valueOf} busy={busy} mark={mark} set={set} />
      <Group title="Limits">
        {field('budget', 'Voltage drop', <Derived>{`= ${eng(budget, 'V')}`}</Derived>)}
        {field('ripple', 'Ripple', Number.isFinite(target) && <Derived title="Z_target = voltage × ripple ÷ load step">{`Z target ${eng(target, 'Ω')}`}</Derived>)}
        {field('temp', 'Copper temperature')}
      </Group>
      <Fold title="Advanced" note={changed ? `${changed} changed` : 'defaults'}>
        {field('load', 'Load step', <Derived>{stepIsDefault(rail) ? 'half of the loads' : ''}</Derived>, { load_step_a: undefined })}
        {field('fmax', 'f_max', undefined, { fmax_hz: undefined })}
        {part('port', 'Impedance port', rail.sinks.map((k) => ({ ref: k.ref, value: valueOf(k.ref) })))}
        <Row label="Return net" hint="refNet">
          <Value id="refNet" aria="Return net" value={rail.ref_net ?? 'GND'} check={SPEC.refNet.check} disabled={busy} mark={mark} wide onCommit={(t) => set(SPEC.refNet.write(t))} />
        </Row>
        <Regulator rail={rail} busy={busy} mark={mark} set={set} />
        <Switch text="Count the ground return in the voltage drop" on={!!rail.gnd_in_budget} busy={busy} onChange={(gnd_in_budget) => set({ gnd_in_budget })} />
        <Switch text="Compute capacitor mounting inductance from the layout" on={!!rail.computed_mount_l} busy={busy} onChange={(computed_mount_l) => set({ computed_mount_l })} />
      </Fold>
      <Fold title="Capacitors" hint="caps" note={!decaps ? 'after the first run' : !decaps.length ? 'none found' : open ? `${open} of ${decaps.length} to confirm` : 'all confirmed'} warn={open > 0}>
        <div style={{ gridColumn: '1 / -1', display: 'flex', flexDirection: 'column', gap: 12 }}>
          {!decaps ? <div style={help}>Run once: CopperEM then lists the capacitors it found between this supply and ground, with the values it assumed.</div>
            : !decaps.length ? <div style={help}>No capacitor was found between this supply and its return net.</div>
              : decaps.map((g) => <Capacitor key={g.name} g={g} rail={rail} busy={busy} mark={mark} set={set} />)}
        </div>
      </Fold>
    </>
  )
}

type Mark = (id: string, why: string | null) => void
type Set_ = (patch: Partial<Rail>) => void

const grid = { display: 'grid', gridTemplateColumns: '124px minmax(0, 1fr)', gap: '7px 10px', padding: '10px 14px 12px' } as const

function Group({ title, children }: { title: string; children: ReactNode }) {
  return <section aria-label={title} style={{ borderBottom: '1px solid var(--line)' }}><div className="ph" style={{ padding: '0 14px' }}>{title}</div><div style={grid}>{children}</div></section>
}

function Fold({ title, note, warn, hint, children }: { title: string; note: string; warn?: boolean; hint?: HintKey; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <section aria-label={title} style={{ borderBottom: '1px solid var(--line)' }}>
      <div style={{ display: 'flex', alignItems: 'center', height: 32, padding: '0 14px', background: 'var(--panel-head)' }}>
        <button type="button" aria-expanded={open} aria-label={title} onClick={() => setOpen(!open)} style={{ display: 'flex', alignItems: 'center', height: '100%', padding: 0, border: 0, background: 'transparent', color: 'var(--text)', cursor: 'pointer', fontWeight: 600 }}>
          <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true" style={{ marginRight: 8, transform: open ? 'rotate(90deg)' : undefined }}><path d="M2 0l4 4-4 4z" fill="#9AA2AD" /></svg>{title}
        </button>
        {hint && <Hint k={hint} />}
        <span style={{ marginLeft: 'auto', fontSize: 11, color: warn ? 'var(--warn)' : 'var(--muted)' }}>{note}</span>
      </div>
      {/* kept mounted: a value typed wrongly stays, and keeps blocking Run, while folded */}
      <div hidden={!open} style={open ? grid : undefined}>{children}</div>
    </section>
  )
}

function Row({ label: text, hint, children }: { label: string; hint?: HintKey; children: ReactNode }) {
  return (
    <>
      <span style={{ display: 'flex', alignItems: 'center', height: 24, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{text}{hint && <Hint k={hint} />}</span>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '2px 7px', minWidth: 0 }}>{children}</div>
    </>
  )
}

const Derived = ({ children, title }: { children: ReactNode; title?: string }) => (children ? <span className="mono" title={title} style={{ marginLeft: 'auto', color: 'var(--muted)', fontSize: 11, whiteSpace: 'nowrap' }}>{children}</span> : null)

/**
 * A value typed as text: checked while it is typed, taken on Enter or on leaving the field. One that cannot be used stays,
 * marked, and blocks Run, so that a run never starts with another value than the one on screen. `onReset`: empty means the default.
 */
function Value({ id, aria, value, check, onCommit, onReset, disabled, mark, wide, placeholder, style }: {
  id: string; aria: string; value: string; check: (t: string) => string | null; onCommit: (t: string) => void; onReset?: () => void
  disabled: boolean; mark: Mark; wide?: boolean; placeholder?: string; style?: CSSProperties
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const text = draft ?? value
  const reset = onReset !== undefined && draft !== null && draft.trim() === ''
  const why = reset ? null : check(text)
  const report = useRef(mark)
  report.current = mark
  useEffect(() => { report.current(id, why && `${aria}: ${why}`) }, [id, aria, why])
  useEffect(() => () => report.current(id, null), [id])
  const commit = () => {
    if (draft === null || why !== null) return
    if (reset) onReset!()
    else if (draft.trim() !== value) onCommit(draft)
    setDraft(null)
  }
  const shown = why !== null && draft !== null
  return (
    <>
      <input aria-label={aria} aria-invalid={shown || undefined} title={shown ? why : undefined} value={text} disabled={disabled} spellCheck={false} placeholder={placeholder}
        style={{ ...input, ...(wide ? { flex: '1 1 0' } : { width: 76, flex: '0 0 76px', textAlign: 'right' }), ...style, ...(shown ? { borderColor: 'var(--fail)' } : {}) }}
        onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setDraft(null) }} />
    </>
  )
}

function Pick({ aria, value, options, none, disabled, onPick }: { aria: string; none?: string; value: string; options: { ref: string; value: string }[]; disabled: boolean; onPick: (ref: string) => void }) {
  const all = options.some((o) => o.ref === value) || !value ? options : [{ ref: value, value: '' }, ...options]
  return (
    <select className="sel" aria-label={aria} value={value} disabled={disabled} style={{ flex: '1 1 0', minWidth: 0, height: 24 }} onChange={(e) => onPick(e.target.value)}>
      {none ? <option value="">{none}</option> : !value && <option value="" disabled>Choose a part</option>}
      {all.map((o) => <option key={o.ref} value={o.ref}>{label(o)}</option>)}
    </select>
  )
}

/** The parts that draw current. A part added here has no current until the user enters one: it is never guessed. */
function Loads({ rail, options, valueOf, busy, mark, set }: { rail: Rail; options: RailLoadOption[] | undefined; valueOf: (ref: string) => string; busy: boolean; mark: Mark; set: Set_ }) {
  const [added, setAdded] = useState<string[]>([])
  const [typed, setTyped] = useState('')
  const used = new Set([...rail.sinks.map((k) => k.ref), ...added])
  const free = options?.filter((l) => !used.has(l.ref)).sort((a, b) => Number(b.likely) - Number(a.likely) || byRef(a.ref, b.ref))
  const check = (t: string) => (t.trim() === '' ? 'enter its current' : parseCurrent(t) === null ? 'must be a positive current, such as 0.5 or 500m' : null)
  const add = (ref: string) => { if (ref && !used.has(ref) && ref !== rail.source.ref) setAdded([...added, ref]) }
  const current = (ref: string, a: number) => {
    if (added.includes(ref)) { setAdded(added.filter((x) => x !== ref)); set({ sinks: [...rail.sinks, { ref, current_a: a }] }) }
    else set({ sinks: rail.sinks.map((k) => (k.ref === ref ? { ref, current_a: a } : k)) })
  }
  const remove = (ref: string) => {
    if (added.includes(ref)) { setAdded(added.filter((x) => x !== ref)); return }
    const sinks = rail.sinks.filter((k) => k.ref !== ref)
    set({ sinks, ...(rail.port?.ref === ref ? { port: undefined } : {}) }) // the port was this part: back to the first load
  }
  const rows = [...rail.sinks.map((k) => ({ ref: k.ref, value: str(k.current_a), assumed: k.assumed })), ...added.map((ref) => ({ ref, value: '', assumed: undefined }))]
  const confirm = (ref: string) => set({ sinks: rail.sinks.map(({ assumed, ...k }) => (k.ref !== ref && assumed ? { ...k, assumed } : k)) })
  return (
    <section aria-label="Loads" style={{ borderBottom: '1px solid var(--line)' }}>
      <div className="ph" style={{ padding: '0 14px' }}>Loads<Hint k="sinks" />
        <span className="mono" style={{ marginLeft: 'auto', textTransform: 'none', letterSpacing: 0, fontWeight: 500, color: 'var(--muted)', fontSize: 11 }}>{`${eng(total(rail), 'A')} in total`}</span>
      </div>
      <div style={{ padding: '6px 14px 12px' }}>
        {rows.map((r) => (
          <div key={r.ref} style={{ display: 'flex', alignItems: 'center', gap: 7, height: 31, borderBottom: '1px solid var(--line-soft)' }}>
            <span className="mono" title={r.ref} style={{ flex: '0 0 48px', overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.ref}</span>
            <span title={valueOf(r.ref)} style={{ flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--muted)' }}>{valueOf(r.ref)}</span>
            {r.assumed && <Assumed part={r.ref} why={r.assumed} disabled={busy} onConfirm={() => confirm(r.ref)} />}
            <Value id={`load.${r.ref}`} aria={`${r.ref} current`} value={r.value} placeholder="enter" check={check} disabled={busy} mark={mark} onCommit={(t) => current(r.ref, parseCurrent(t)!)} />
            <span style={unitStyle}>A</span>
            <button type="button" className="ib" aria-label={`Remove ${r.ref}`} title={rows.length === 1 ? 'A rail needs at least one load' : `Leave ${r.ref} out`} disabled={busy || (rail.sinks.length === 1 && !added.includes(r.ref))}
              style={{ width: 20, height: 20, flex: '0 0 20px', fontSize: 14 }} onClick={() => remove(r.ref)}>×</button>
          </div>
        ))}
        {free ? free.length > 0 && (
          <select className="sel" aria-label="Add a load" value="" disabled={busy} style={{ width: '100%', height: 24, marginTop: 8 }} onChange={(e) => add(e.target.value)}>
            <option value="" disabled>Add a load…</option>
            {free.map((l) => <option key={l.ref} value={l.ref}>{label(l)}</option>)}
          </select>
        ) : (
          <input aria-label="Add a load" value={typed} disabled={busy} spellCheck={false} placeholder="Add a load: its reference, then Enter" style={{ ...input, width: '100%', marginTop: 8 }}
            onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { add(typed.trim()); setTyped('') } }} />
        )}
      </div>
    </section>
  )
}

/** The regulator's output impedance, R + jωL. The two are one model: with only one given, neither is used, and Run says so. */
function Regulator({ rail, busy, mark, set }: { rail: Rail; busy: boolean; mark: Mark; set: Set_ }) {
  const read = () => ({ r: rail.vrm ? str(rail.vrm.r_ohm * 1e3) : '', l: rail.vrm ? str(rail.vrm.l_h * 1e9) : '' })
  const [draft, setDraft] = useState<{ r: string; l: string } | null>(null)
  const v = draft ?? read()
  const empty = v.r.trim() === '' && v.l.trim() === ''
  const r = positive(v.r), l = positive(v.l)
  const why = empty || (r !== null && l !== null) ? null : 'Regulator output: enter both R and L, or leave both empty'
  const report = useRef(mark)
  report.current = mark
  useEffect(() => { report.current('vrm', why) }, [why])
  useEffect(() => () => report.current('vrm', null), [])
  const commit = () => {
    if (!draft || why) return
    const was = read()
    if (empty) { if (rail.vrm) set({ vrm: undefined }) }
    else if (v.r.trim() !== was.r || v.l.trim() !== was.l) set({ vrm: { r_ohm: r! / 1e3, l_h: l! / 1e9, source: 'user' } })
    setDraft(null)
  }
  const box = (k: 'r' | 'l', aria: string, assumed: string, value: number | null) => (
    <input aria-label={aria} aria-invalid={(v[k].trim() !== '' && value === null) || undefined} value={v[k]} disabled={busy} spellCheck={false} placeholder={assumed}
      style={{ ...input, width: 76, flex: '0 0 76px', textAlign: 'right', ...(why && value === null ? { borderColor: 'var(--fail)' } : {}) }}
      onChange={(e) => setDraft({ ...v, [k]: e.target.value })} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit() }} />
  )
  return (
    <>
      <Row label="Regulator R" hint="vrmR">{box('r', 'Regulator output resistance', '1', r)}<span style={unitStyle}>mΩ</span>{!rail.vrm && !draft && <Derived>assumed</Derived>}</Row>
      <Row label="Regulator L" hint="vrmL">{box('l', 'Regulator output inductance', '1', l)}<span style={unitStyle}>nH</span>{!rail.vrm && !draft && <Derived>assumed</Derived>}</Row>
    </>
  )
}

function Switch({ text, on, busy, onChange }: { text: string; on: boolean; busy: boolean; onChange: (on: boolean) => void }) {
  return (
    <label style={{ gridColumn: '1 / -1', display: 'flex', alignItems: 'center', color: 'var(--text-2)', whiteSpace: 'normal' }}>
      <input type="checkbox" checked={on} disabled={busy} onChange={(e) => onChange(e.target.checked)} />{text}
    </label>
  )
}

const overrideOf = (rail: Rail, name: string) => rail.decap?.find((o) => o.name === name)
/** The group's fields still resting on an estimate: pending in the last result and not given in the rail since. */
const pendingOf = (g: DecapGroup, rail: Rail): ModelField[] => g.unconfirmed_fields.filter(isField).filter((f) => !(overrideOf(rail, g.name)?.confirmed && OVERRIDE_KEY[f] in overrideOf(rail, g.name)!))

/** The mounting inductance computed from the layout is not trusted (its check failed, or a part fell back): not for the user to confirm; a total ESL replaces it. */
const mountPending = (g: DecapGroup, rail: Rail) => g.unconfirmed_fields.includes('mount') && !('esl_h' in (overrideOf(rail, g.name) ?? {}))

/** One group of equal capacitors: the values of one part, those given in the rail or else those of the last result. */
function Capacitor({ g, rail, busy, mark, set }: { g: DecapGroup; rail: Rail; busy: boolean; mark: Mark; set: Set_ }) {
  const pending = pendingOf(g, rail)
  const given = overrideOf(rail, g.name)
  const esl: ModelField = g.esl_body !== null && !(given && 'esl_h' in given) ? 'esl_body' : 'esl' // body ESL: the mounting part comes from the layout
  const write = (entry: Record<string, number>) => set({ decap: withDecapOverride(rail.decap, g.name, entry) })
  const box = (f: ModelField, name: string, unit: string, scale: number, ok: (t: string) => number | null = positive) => {
    const o = given?.[OVERRIDE_KEY[f]], v = typeof o === 'number' ? o : g[f]
    return (
      <label style={{ flex: '1 1 0', minWidth: 0 }}>
        <span style={{ display: 'block', color: pending.includes(f) ? 'var(--warn)' : 'var(--muted)', fontSize: 10.5, marginBottom: 2 }}>{`${name}, ${unit}`}</span>
        <Value id={`cap.${g.name}.${f}`} aria={`${name} of ${g.name}`} value={v === null ? '' : String(Number((v * scale).toPrecision(4)))} check={(t) => (ok(t) === null ? (f === 'derate' ? 'must be above 0 and at most 100' : 'must be a positive number') : null)}
          disabled={busy} mark={mark} style={{ width: '100%' }} onCommit={(t) => write({ [OVERRIDE_KEY[f]]: ok(t)! / scale })} />
      </label>
    )
  }
  const entry = confirmEntry({ ...g, unconfirmed_fields: pending })
  return (
    <div role="group" aria-label={g.name}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, height: 24 }}>
        <span className="mono" title={g.refs.join(', ')} style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{g.name}</span>
        <span title={g.refs.join(', ')} style={{ flex: '0 0 auto', color: 'var(--muted)', fontSize: 11 }}>{`${g.n} ×`}</span>
        {entry ? <button type="button" className="btn" disabled={busy} title="Take the values shown as right for these parts" style={{ height: 22, marginLeft: 'auto' }} onClick={() => write(entry)}>Confirm</button>
          : mountPending(g, rail) ? <span title="The mounting inductance computed from the layout could not be checked for every part" style={{ marginLeft: 'auto', color: 'var(--warn)', fontSize: 11 }}>mounting is an estimate</span>
            : <span style={{ marginLeft: 'auto', color: 'var(--ok)', fontSize: 11 }}>✓ confirmed</span>}
      </div>
      <div style={{ display: 'flex', gap: 8 }}>
        {box('c', 'C', 'µF', 1e6)}{box('esr', 'ESR', 'mΩ', 1e3)}{box(esl, 'ESL', 'pH', 1e12)}
        {box('derate', 'C at bias', '%', 100, (t) => { const v = finite(t); return v !== null && v > 0 && v <= 100 ? v : null })}
      </div>
    </div>
  )
}
