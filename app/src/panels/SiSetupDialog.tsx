import { useEffect, useId, useMemo, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { SiSuggestion } from '../engine/types'
import { useApp, useAppStore } from '../store/context'
import { Hint } from './Hint'
import type { HintKey } from './hints'
import {
  draftErrors, draftOf, editEntry, emptyGroup, emptyTarget, moveToNew, numOf, pairOf, specOf, unused, type Entry, type GroupDraft, type Member, type SiDraft, type TargetDraft,
} from './siSetup'

const input = {
  minWidth: 0, boxSizing: 'border-box', height: 22, padding: '0 6px', borderWidth: 1, borderStyle: 'solid', borderColor: '#343941', borderRadius: 3,
  background: '#141619', color: 'var(--text)', font: '11.5px var(--font-mono)', width: '100%',
} as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const primary = { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } as const
const T_COLS = 'minmax(120px, 1fr) 104px 76px 74px 64px 74px 74px 86px'
const G_COLS = 'minmax(120px, 1fr) 76px 74px 58px 84px 84px 150px 86px'
const row = (cols: string) => ({ display: 'grid', gridTemplateColumns: cols, alignItems: 'center', gap: 8, minHeight: 28, padding: '0 10px', borderBottom: '1px solid var(--line-soft)' }) as const
const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`
const name = (m: Member) => m.join(' / ')

/** Host of the Signal integrity setup window: a new window for every board. */
export function SiSetupDialog() {
  const { open, boardId } = useApp(useShallow((s) => ({ open: s.siOpen, boardId: s.project?.board.board_id })))
  return open && boardId ? <Dialog key={boardId} /> : null
}

function Dialog() {
  const store = useAppStore()
  const titleId = useId()
  const { si, nets, refs, running } = useApp(useShallow((s) => ({
    si: s.project!.si, nets: s.project!.board.nets, refs: s.project!.board.footprints, running: s.running !== null,
  })))
  const [found, setFound] = useState<SiSuggestion | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<SiDraft | null>(null)
  const [shown, setShown] = useState<number | null>(null)
  const [touched, setTouched] = useState(false)
  const [asking, setAsking] = useState(false)

  useEffect(() => {
    const board = store.getState().project!.board.board_id
    store.getState().suggestSi().then((f) => {
      if (store.getState().project?.board.board_id !== board) return
      const d = draftOf(store.getState().project!.si, f)
      setFound(f); setDraft(d); setShown(d.targets[0]?.id ?? d.groups[0]?.id ?? null)
    }, (e: unknown) => { setError(msg(e)); setDraft(draftOf(store.getState().project?.si, null)) })
  }, [store])

  const errors = useMemo(() => (draft ? draftErrors(draft) : []), [draft])
  const spec = useMemo(() => (draft && !errors.length ? specOf(draft) : null), [draft, errors])
  const dirty = !!draft && (!spec || JSON.stringify(spec) !== JSON.stringify(si ? specOf(draftOf(si, null)) : null))
  const empty = !!spec && !spec.targets.length && !spec.groups.length
  const close = () => store.getState().setSiOpen(false)
  const leave = () => { if (touched && dirty) setAsking(true); else close() }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); leave() } }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })
  const edit = (f: (d: SiDraft) => SiDraft) => { setTouched(true); setAsking(false); setDraft((d) => d && f(d)) }
  const patch = (id: number, p: Partial<TargetDraft> | Partial<GroupDraft>) => edit((d) => editEntry(d, id, p))
  const add = (e: Entry) => { edit((d) => (e.type === 'target' ? { ...d, targets: [...d.targets, e] } : { ...d, groups: [...d.groups, e] })); setShown(e.id) }
  const save = (run: boolean) => {
    if (!spec || empty) return
    store.getState().setSi(spec)
    close()
    store.getState().setTab('si')
    if (run) void store.getState().runSi()
  }

  const entries: Entry[] = draft ? [...draft.targets, ...draft.groups] : []
  const entry = entries.find((e) => e.id === shown)
  const left = entries.filter(unused), open = entries.filter((e) => !unused(e) && !e.confirmed)
  const status = !draft ? '' : asking ? 'The changes in this window are not saved.'
    : errors.length ? `First correct: ${errors[0]}`
      : empty ? 'Enter a tolerance for a target, or a limit for a group, to use it. The others stay out of the project.'
        : [open.length ? `Can be solved, but not signed off: ${plural(open.length, 'entry').replace('entrys', 'entries')} to confirm.` : 'Complete.',
          left.length ? `${left.length} without a tolerance or limit stay${left.length === 1 ? 's' : ''} out.` : ''].filter(Boolean).join(' ')

  return (
    <div style={{ position: 'fixed', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(0,0,0,.5)', zIndex: 1500 }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} style={{
        width: 'min(1300px, calc(100vw - 40px))', height: 'min(800px, calc(100vh - 40px))', display: 'flex', flexDirection: 'column',
        background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)',
      }}>
        <div id={titleId} className="ph" style={{ height: 30, flex: '0 0 30px' }}>Signal integrity setup</div>
        <div style={{ ...help, padding: '8px 14px', borderBottom: '1px solid var(--line)' }}>
          The impedance your signals need, and which of them must arrive together. The names on the board suggest the signals; the values come from the interface’s standard or the chip’s datasheet and are never filled in for you.
        </div>
        {!draft ? <div role="status" style={{ flex: '1 1 0', padding: 14, color: 'var(--muted)' }}>Reading the board…</div> : (
          <div style={{ flex: '1 1 0', minHeight: 0, display: 'flex' }}>
            <div style={{ flex: '1 1 0', minWidth: 0, overflow: 'auto' }}>
              {error && <div role="alert" style={{ ...help, color: 'var(--fail-text)', padding: '8px 10px' }}>{`The board could not be read for suggestions: ${error}`}</div>}
              <Heading title="Impedance targets">
                <button type="button" className="btn" style={{ height: 22 }} onClick={() => add(emptyTarget('single', `Target ${draft.targets.length + 1}`))}>+ Single traces</button>
                <button type="button" className="btn" style={{ height: 22 }} onClick={() => add(emptyTarget('diff', `Target ${draft.targets.length + 1}`))}>+ Differential pairs</button>
              </Heading>
              <div role="table" aria-label="Impedance targets" style={{ minWidth: 730 }}>
                <Head cols={T_COLS} titles={[['Name'], ['Kind'], ['Signals'], ['Ω', 'siOhm'], ['± %', 'siTol'], ['Rise ps', 'siRise'], ['Skew ps', 'siSkew'], ['Confirmed', 'siConfirm']]} />
                {draft.targets.map((t) => (
                  <Line key={t.id} cols={T_COLS} e={t} selected={t.id === shown} onSelect={() => setShown(t.id)}>
                    <Field label={`Name of ${t.label}`} value={t.label} onChange={(label) => patch(t.id, { label })} />
                    <span role="cell" style={{ color: 'var(--text-2)' }}>{t.kind === 'diff' ? 'Differential' : 'Single'}</span>
                    <span role="cell" className="mono" style={{ color: 'var(--text-2)' }}>{plural(t.members.length, t.kind === 'diff' ? 'pair' : 'net')}</span>
                    <Field label={`${t.label} impedance Ω`} value={t.ohm} number ask={!unused(t)} onChange={(ohm) => patch(t.id, { ohm })} />
                    <Field label={`${t.label} tolerance %`} value={t.tol} number ask onChange={(tol) => patch(t.id, { tol })} />
                    <Field label={`${t.label} rise time ps`} value={t.rise} number onChange={(rise) => patch(t.id, { rise })} />
                    {t.kind === 'diff' ? <Field label={`${t.label} pair skew ps`} value={t.skew} number onChange={(skew) => patch(t.id, { skew })} /> : <span role="cell" />}
                    <Confirm e={t} onChange={(confirmed) => patch(t.id, { confirmed })} />
                  </Line>
                ))}
              </div>
              <Heading title="Matching groups">
                <button type="button" className="btn" style={{ height: 22 }} onClick={() => add(emptyGroup(`Group ${draft.groups.length + 1}`))}>+ Group</button>
              </Heading>
              <div role="table" aria-label="Matching groups" style={{ minWidth: 730 }}>
                <Head cols={G_COLS} titles={[['Name'], ['Signals'], ['Limit', 'siLimit'], ['Unit'], ['From', 'siEnds'], ['To'], ['Compared with', 'siReference'], ['Confirmed', 'siConfirm']]} />
                {draft.groups.map((g) => (
                  <Line key={g.id} cols={G_COLS} e={g} selected={g.id === shown} onSelect={() => setShown(g.id)}>
                    <Field label={`Name of ${g.label}`} value={g.label} onChange={(label) => patch(g.id, { label })} />
                    <span role="cell" className="mono" style={{ color: 'var(--text-2)' }}>{g.members.length}</span>
                    <Field label={`${g.label} limit`} value={g.limit} number ask onChange={(limit) => patch(g.id, { limit })} />
                    <select className="sel" aria-label={`${g.label} unit`} value={g.unit} onChange={(e) => patch(g.id, { unit: e.target.value as 'ps' | 'mm' })}><option>ps</option><option>mm</option></select>
                    <Field label={`${g.label} from`} value={g.start} list="si-refs" onChange={(start) => patch(g.id, { start })} />
                    <Field label={`${g.label} to`} value={g.end} list="si-refs" onChange={(end) => patch(g.id, { end })} />
                    <select className="sel" aria-label={`${g.label} compared with`} value={g.reference} style={{ width: '100%', minWidth: 0 }} onChange={(e) => patch(g.id, { reference: e.target.value })}>
                      <option value="">each other</option>{g.members.map((m) => <option key={m[0]} value={m[0]}>{name(m)}</option>)}
                    </select>
                    <Confirm e={g} onChange={(confirmed) => patch(g.id, { confirmed })} />
                  </Line>
                ))}
              </div>
              <Heading title="Board" />
              <Board draft={draft} edit={edit} />
              <datalist id="si-refs">{refs.map((f) => <option key={f.ref} value={f.ref} />)}</datalist>
              <datalist id="si-nets">{(found?.signals ?? nets).map((n) => <option key={n} value={n} />)}</datalist>
            </div>
            <div style={{ flex: '0 0 320px', borderLeft: '1px solid var(--line)', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
              {entry ? <Members key={entry.id} e={entry} nets={nets} pairs={found?.pairs ?? []} set={(members) => patch(entry.id, { members })}
                remove={() => { edit((d) => ({ ...d, targets: d.targets.filter((t) => t.id !== entry.id), groups: d.groups.filter((g) => g.id !== entry.id) })); setShown(null) }}
                move={entry.type === 'target' ? (ticked) => { const m = moveToNew(draft, entry.id, ticked); edit(() => m.draft); setShown(m.id) } : undefined} />
                : <div style={{ ...help, padding: 14 }}>Select a row to see and change its signals.</div>}
            </div>
          </div>
        )}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', borderTop: '1px solid var(--line)' }}>
          <div role="status" aria-label="Signal integrity setup status" style={{ ...help, ...(errors.length || asking ? { color: 'var(--warn)' } : {}), flex: '1 1 0', minWidth: 0 }}>{status}</div>
          {asking ? (
            <>
              <button type="button" className="btn" onClick={close}>Discard changes</button>
              <button type="button" className="btn" style={primary} onClick={() => setAsking(false)}>Keep editing</button>
            </>
          ) : (
            <>
              {si && <button type="button" className="btn" disabled={running} title="Takes the signal integrity settings out of the project" onClick={() => { store.getState().setSi(null); close() }}>Remove</button>}
              <button type="button" className="btn" onClick={leave}>{touched && dirty ? 'Cancel' : 'Close'}</button>
              <button type="button" className="btn" disabled={!spec || empty || !dirty || running} onClick={() => save(false)}>Save</button>
              <button type="button" className="btn" disabled={!spec || empty || running} style={!spec || empty || running ? undefined : primary} onClick={() => save(true)}>{dirty ? 'Save and run' : 'Run'}</button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function Heading({ title, children }: { title: string; children?: ReactNode }) {
  return <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '10px 10px 6px' }}><span style={{ color: 'var(--text)', fontWeight: 600, marginRight: 'auto' }}>{title}</span>{children}</div>
}

function Head({ cols, titles }: { cols: string; titles: [string, HintKey?][] }) {
  return (
    <div role="row" style={{ ...row(cols), minHeight: 24, position: 'sticky', top: 0, zIndex: 1, background: 'var(--panel)', color: 'var(--muted)', fontSize: 10.5 }}>
      {titles.map(([t, k]) => <span key={t} role="columnheader" style={{ whiteSpace: 'nowrap' }}>{t}{k && <Hint k={k} />}</span>)}
    </div>
  )
}

function Line({ cols, e, selected, onSelect, children }: { cols: string; e: Entry; selected: boolean; onSelect: () => void; children: ReactNode }) {
  return (
    <div role="row" aria-label={e.label} aria-selected={selected} onClick={onSelect} onFocus={onSelect}
      style={{ ...row(cols), cursor: 'pointer', background: selected ? '#223246' : undefined, opacity: unused(e) && !selected ? 0.72 : 1 }}>{children}</div>
  )
}

/** A text field of a row. `ask`: empty, it waits for a value (amber edge). */
function Field({ label, value, number, ask, list, onChange }: { label: string; value: string; number?: boolean; ask?: boolean; list?: string; onChange: (t: string) => void }) {
  const bad = !!number && value.trim() !== '' && numOf(value) === null
  return (
    <span role="cell" style={{ minWidth: 0 }}>
      <input aria-label={label} aria-invalid={bad || undefined} value={value} list={list} spellCheck={false} placeholder={ask ? 'enter' : ''}
        style={{ ...input, ...(bad ? { borderColor: 'var(--fail)' } : ask && !value.trim() ? { borderColor: '#6B5A24' } : {}) }} onChange={(e) => onChange(e.target.value)} />
    </span>
  )
}

function Confirm({ e, onChange }: { e: Entry; onChange: (on: boolean) => void }) {
  return <span role="cell"><input type="checkbox" aria-label={`${e.label} confirmed`} checked={e.confirmed} disabled={unused(e)} onChange={(x) => onChange(x.target.checked)} /></span>
}

function Board({ draft, edit }: { draft: SiDraft; edit: (f: (d: SiDraft) => SiDraft) => void }) {
  const [ref, setRef] = useState('')
  const addRef = () => { const r = ref.trim(); if (r && !draft.series.some((s) => s.ref === r)) edit((d) => ({ ...d, series: [{ ref: r, on: true, why: 'entered by you' }, ...d.series] })); setRef('') }
  const label = { display: 'flex', alignItems: 'center', gap: 6 } as const
  return (
    <div style={{ padding: '0 10px 14px', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', gap: 24 }}>
        <label style={label}>Etch difference<Hint k="siEtch" /><input aria-label="Etch difference µm" value={draft.etch} placeholder="0" style={{ ...input, width: 60 }} onChange={(e) => edit((d) => ({ ...d, etch: e.target.value }))} />µm</label>
        <label style={label}>Solder mask εr<Hint k="siMask" /><input aria-label="Solder mask εr" value={draft.mask} placeholder="from board" style={{ ...input, width: 90 }} onChange={(e) => edit((d) => ({ ...d, mask: e.target.value }))} /></label>
      </div>
      <div style={label}>Series parts a signal passes through<Hint k="siSeries" />
        <input aria-label="Add series part" value={ref} list="si-refs" placeholder="reference" style={{ ...input, width: 90, marginLeft: 8 }} onChange={(e) => setRef(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') addRef() }} />
        <button type="button" className="btn" style={{ height: 22 }} disabled={!ref.trim()} onClick={addRef}>Add</button></div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px' }}>
        {draft.series.length === 0 && <span style={help}>None found.</span>}
        {draft.series.map((s) => (
          <label key={s.ref} title={s.why} className="mono" style={{ cursor: 'pointer' }}>
            <input type="checkbox" checked={s.on} onChange={(e) => edit((d) => ({ ...d, series: d.series.map((x) => (x.ref === s.ref ? { ...x, on: e.target.checked } : x)) }))} />{s.ref}
          </label>
        ))}
      </div>
      {draft.accepted.length > 0 && <div>Accepted broken planes</div>}
      {draft.accepted.map((a, i) => (
        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button type="button" className="btn" style={{ height: 20, padding: '0 6px' }} aria-label={`Stop accepting the broken plane under ${a.net}`} onClick={() => edit((d) => ({ ...d, accepted: d.accepted.filter((_, k) => k !== i) }))}>Remove</button>
          <span className="mono">{`${a.net} · ${a.layer} (${a.x_mm.toFixed(1)}, ${a.y_mm.toFixed(1)})`}</span><span style={help}>{a.reason}</span>
        </div>
      ))}
    </div>
  )
}

/** The signals of the selected entry: filter, add, remove, or move some to a target of their own. */
function Members({ e, nets, pairs, set, remove, move }: {
  e: Entry; nets: string[]; pairs: [string, string][]; set: (m: Member[]) => void; remove: () => void; move?: (ticked: ReadonlySet<string>) => void
}) {
  const [filter, setFilter] = useState('')
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set())
  const [net, setNet] = useState('')
  const [mate, setMate] = useState('')
  const want: 'pair' | 'net' = e.type === 'target' ? (e.kind === 'diff' ? 'pair' : 'net') : e.members.some((m) => m.length === 2) ? 'pair' : 'net'
  const known = new Set(nets), has = new Set(e.members.flat())
  const next: Member | null = want === 'net' ? [net] : (mate ? [net, mate] : pairOf(net, pairs) ?? null)
  const problem = !net ? null : !next ? 'Name the other half too.' : next.find((n) => !known.has(n)) !== undefined ? `${next.find((n) => !known.has(n))} is not a net of this board.`
    : next.some((n) => has.has(n)) ? 'Already in the list.' : next[0] === next[1] ? 'The halves are the same net.' : null
  const add = () => { if (next && net && !problem) { set([...e.members, next]); setNet(''); setMate('') } }
  const rows = e.members.filter((m) => name(m).toLowerCase().includes(filter.trim().toLowerCase()))
  const flip = (k: string) => setTicked((s) => { const x = new Set(s); if (!x.delete(k)) x.add(k); return x })
  const allOn = rows.length > 0 && rows.every((m) => ticked.has(m[0]))
  const n = e.members.filter((m) => ticked.has(m[0])).length
  return (
    <>
      <div style={{ padding: '10px 14px 6px', display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ color: 'var(--text)', fontWeight: 600, whiteSpace: 'normal' }}>{e.label}</div>
        {e.reason && <div style={help}>{`Suggested: ${e.reason}.`}</div>}
        <input aria-label="Filter signals" value={filter} placeholder="Filter" style={input} onChange={(x) => setFilter(x.target.value)} />
        {rows.length > 0 && <label style={{ color: 'var(--muted)' }}><input type="checkbox" checked={allOn} onChange={() => setTicked(allOn ? new Set() : new Set([...ticked, ...rows.map((m) => m[0])]))} />{filter ? `All ${rows.length} shown` : `All ${rows.length}`}</label>}
      </div>
      <div role="list" aria-label={`Signals of ${e.label}`} style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto', padding: '0 14px' }}>
        {rows.map((m) => (
          <label key={m[0]} role="listitem" className="mono" title={name(m)} style={{ display: 'flex', alignItems: 'center', minHeight: 20, cursor: 'pointer' }}>
            <input type="checkbox" aria-label={name(m)} checked={ticked.has(m[0])} onChange={() => flip(m[0])} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name(m)}</span>
          </label>
        ))}
      </div>
      <div style={{ padding: '8px 14px 10px', borderTop: '1px solid var(--line)', display: 'flex', flexDirection: 'column', gap: 6 }}>
        {n > 0 && (
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="btn" onClick={() => { set(e.members.filter((m) => !ticked.has(m[0]))); setTicked(new Set()) }}>{`Take out ${n}`}</button>
            {move && n < e.members.length && <button type="button" className="btn" title="For signals that need another impedance" onClick={() => move(ticked)}>{`Move ${n} to a new target`}</button>}
          </div>
        )}
        <div style={{ display: 'flex', gap: 6 }}>
          <input aria-label={want === 'pair' ? 'Add pair, first net' : 'Add net'} value={net} list="si-nets" placeholder={want === 'pair' ? 'Net of a pair' : 'Net'} style={input} onChange={(x) => setNet(x.target.value.trim())} onKeyDown={(x) => { if (x.key === 'Enter') add() }} />
          {want === 'pair' && <input aria-label="Add pair, second net" value={mate} list="si-nets" placeholder={(net && pairOf(net, pairs)?.find((x) => x !== net)) || 'other half'} style={input} onChange={(x) => setMate(x.target.value.trim())} />}
          <button type="button" className="btn" style={{ height: 22 }} disabled={!net || !!problem} onClick={add}>Add</button>
        </div>
        {problem && <div style={{ ...help, color: 'var(--warn)' }}>{problem}</div>}
        <button type="button" className="btn" onClick={remove}>{e.type === 'target' ? 'Delete this target' : 'Delete this group'}</button>
      </div>
    </>
  )
}
