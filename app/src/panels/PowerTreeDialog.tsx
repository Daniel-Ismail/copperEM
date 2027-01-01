import { useEffect, useId, useMemo, useState, type CSSProperties, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import type { TreeCheck, TreeProposal, TreeResult } from '../engine/types'
import { eng } from '../format'
import { useApp, useAppStore } from '../store/context'
import { onTree } from '../store/tree'
import { Assumed } from './Assumed'
import { Hint } from './Hint'
import type { HintKey } from './hints'
import {
  copyValues, draftErrors, draftOf, editPart, emptyPart, idleParts, isLink, loadError, partGaps, rowsOf, short, shortNets, sinksOf, stamp, treeOf, TYPES, unconfirm, valueError, valuesOf,
  type LoadDraft, type PartDraft, type PartType, type Place, type TreeDraft, type ValueKey,
} from './powerTree'

const input = {
  minWidth: 0, boxSizing: 'border-box', height: 22, padding: '0 6px', borderWidth: 1, borderStyle: 'solid', borderColor: '#343941', borderRadius: 3,
  background: '#141619', color: 'var(--text)', font: '11.5px var(--font-mono)',
} as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const warn = { ...help, color: 'var(--warn)' } as const
const oneLine = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const
const primary = { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } as const
const COLS = '170px 104px minmax(70px, 1fr) 208px 248px 74px'
const row = { display: 'grid', gridTemplateColumns: COLS, alignItems: 'center', gap: 8, minHeight: 28, padding: '0 10px', borderBottom: '1px solid var(--line-soft)' } as const
const UNIT: Record<ValueKey, string> = { voltage: 'V', effMin: '', effMax: '%', iq: 'mA', r: 'mΩ', vf: 'V' }
const ARIA: Record<ValueKey, string> = {
  voltage: 'output voltage V', effMin: 'lowest efficiency %', effMax: 'highest efficiency %', iq: 'operating current mA', r: 'resistance mΩ', vf: 'forward voltage V',
}
const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** Host of the Power tree window: a new window for every board, so a tree read from one never shows on another. */
export function PowerTreeDialog() {
  const { open, boardId } = useApp(useShallow((s) => ({ open: s.treeOpen, boardId: s.project?.board.board_id })))
  return open && boardId ? <Dialog key={boardId} /> : null
}

function Dialog() {
  const store = useAppStore()
  const titleId = useId()
  const { project, panel, running, run, phase } = useApp(useShallow((s) => ({ project: s.project!, panel: s.kicadPanel, running: s.running !== null, run: s.treeRun, phase: s.phase })))
  const [draft, setDraft] = useState<TreeDraft | null>(() => (project.tree ? draftOf(project.tree, project.rails) : null))
  const [found, setFound] = useState<TreeProposal | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [check, setCheck] = useState<TreeCheck | null>(null)
  const [shown, setShown] = useState<number | null>(null)
  const [asking, setAsking] = useState(false)
  /** confirmed parts that have changed on the board since, by `ref|net` */
  const [changed, setChanged] = useState<string[]>([])

  /** Reads the tree from the board; `replace` puts it in place of the one shown. */
  const detect = (replace: boolean, supplyRef?: string) => store.getState().detectTree(supplyRef).then((r) => {
    const st = store.getState()
    if (st.project?.board.board_id !== project.board.board_id) return
    setFound(r)
    setError(null)
    if (replace) { setDraft(r.tree ? draftOf(r.tree, st.project.rails) : null); setShown(null) }
  }, (e: unknown) => setError(msg(e)))
  // the window opens on the project's tree, or on the one read from the board; the reasons come from the board either way
  useEffect(() => { void detect(!project.tree) }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const tree = useMemo(() => (draft ? treeOf(draft) : null), [draft])
  const sinks = useMemo(() => (draft ? sinksOf(draft) : {}), [draft])
  const rails = useMemo(() => project.rails.map((r) => (sinks[r.net] ? { ...r, sinks: sinks[r.net] } : r)), [project.rails, sinks])
  const errors = useMemo(() => (draft ? draftErrors(draft) : []), [draft])
  const saved = useMemo(() => (project.tree ? draftOf(project.tree, project.rails) : null), [project.tree, project.rails])
  const dirty = !!draft && (!saved || JSON.stringify([tree, sinks]) !== JSON.stringify([treeOf(saved), sinksOf(saved)]) || errors.length > 0)

  useEffect(() => {
    if (!tree) return
    let gone = false
    const timer = setTimeout(() => {
      store.getState().checkTree(tree, rails).then((c) => {
        if (gone) return
        setCheck(c)
        if (c.changed.length) { setChanged((x) => [...x, ...c.changed.map((y) => `${y.ref}|${y.net}`)]); setDraft((d) => d && unconfirm(d, c.changed)) }
      }, (e: unknown) => { if (!gone) setCheck({ error: msg(e), missing: [], idle: [], open: [], fingerprints: {}, changed: [] }) })
    }, 200)
    return () => { gone = true; clearTimeout(timer) }
  }, [store, tree, rails])

  const close = () => store.getState().setTreeOpen(false)
  // a tree only read from the board is no work lost; anything typed is
  const [touched, setTouched] = useState(false)
  const leave = () => { if (touched && dirty) setAsking(true); else close() }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); leave() } }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  const edit = (f: (d: TreeDraft) => TreeDraft) => { setTouched(true); setAsking(false); setDraft((d) => d && f(d)) }
  /** Saves the tree with what the board says now about every newly confirmed part; false when the engine could not be asked. */
  const save = async (): Promise<boolean> => {
    if (!draft || !tree) return false
    try {
      const done = stamp(draft, (await store.getState().checkTree(tree, rails)).fingerprints)
      if (store.getState().project?.board.board_id !== project.board.board_id) return false
      store.getState().setTree(treeOf(done), sinks)
      setDraft(done); setTouched(false)
      return true
    } catch (e) { setCheck({ error: msg(e), missing: [], idle: [], open: [], fingerprints: {}, changed: [] }); return false }
  }
  const solve = async () => {
    if (dirty && !await save()) return
    if (!panel) { void store.getState().runTree(); return }
    // beside KiCad the run is on KiCad's board as it is now, and its result is in the small window
    store.getState().setKicadWhole(true)
    close()
    void store.getState().runInKicad()
  }
  const setUpRails = async () => {
    if (errors.length) { setAsking(true); return } // unfinished entries cannot be saved: ask before they are lost
    if (dirty && touched && !await save()) return
    close(); store.getState().setRailSetupOpen(true)
  }
  const blocked = errors[0] ?? check?.error ?? (check?.missing.length ? `Still to be entered: ${shortNets(check.missing.slice(0, 4).join('; '))}${check.missing.length > 4 ? ` and ${check.missing.length - 4} more` : ''}` : null)
  const idle = draft ? idleParts(draft) : new Set<number>()
  const toConfirm = draft ? draft.parts.filter((p) => !p.confirmed && !partGaps(p).length) : []
  const unconfirmed = draft ? draft.parts.filter((p) => !p.confirmed && !idle.has(p.id)).length : 0
  const result = run.result
  const stale = run.stale || dirty
  const part = draft?.parts.find((p) => p.id === shown)

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} style={{
        width: 'min(1300px, calc(100vw - 40px))', height: 'min(800px, calc(100vh - 40px))', display: 'flex', flexDirection: 'column',
        background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)',
      }}>
        <div id={titleId} className="ph" style={{ height: 30, flex: '0 0 30px' }}>Power tree</div>
        <div style={{ ...help, padding: '8px 14px', borderBottom: '1px solid var(--line)' }}>
          Every converter and series part between the supply and the loads, solved together on one ground. Check what was read from your board, enter the missing values, and confirm each part.
        </div>
        {error !== null && !draft ? <div role="alert" style={{ flex: '1 1 0', padding: 14, color: 'var(--fail-text)', whiteSpace: 'normal' }}>{`The board could not be read: ${error}`}</div>
          : !draft && !found ? <div role="status" style={{ flex: '1 1 0', padding: 14, color: 'var(--muted)' }}>Reading the board…</div>
            : !draft ? (
              <div style={{ flex: '1 1 0', padding: 14 }}>
                <div style={{ color: 'var(--text)', whiteSpace: 'normal' }}>No part of this board looks like its supply.</div>
                <div style={{ ...help, marginTop: 6 }}>If the input net has another class, set it to power in the Net classification tab, then open this window again.</div>
                {found!.questions.map((q) => <div key={q} style={{ ...warn, marginTop: 6 }}>{q}</div>)}
              </div>
            ) : (
              <div style={{ flex: '1 1 0', minHeight: 0, display: 'flex' }}>
                <div style={{ flex: '1 1 0', minWidth: 0, overflow: 'auto' }}>
                  <Notes found={found} />
                  <div role="table" aria-label="Power tree parts" style={{ minWidth: 934 }}>
                    <div role="row" style={{ ...row, minHeight: 24, position: 'sticky', top: 0, zIndex: 1, background: 'var(--panel)', color: 'var(--muted)', fontSize: 10.5 }}>
                      <Head>Part</Head><Head k="treeType">Type</Head><Head>Feeds</Head><Head k="treeValues">Values</Head>
                      <Head>At full load{result && stale ? <>{' '}<Tag text="STALE" /></> : null}</Head><Head k="treeConfirm">Confirmed</Head>
                    </div>
                    <SupplyRow draft={draft} found={found} edit={edit} pick={(ref) => { setTouched(true); void detect(true, ref) }}
                      amps={result ? eng(result.supply_a, 'A') : ''} />
                    {rowsOf(draft).map(({ part: p, depth, loose }) => (
                      <PartRow key={p.id} p={p} depth={depth} loose={loose} idle={idle.has(p.id)} changed={!p.confirmed && changed.includes(`${p.ref}|${p.to}`)} selected={p.id === shown} result={result}
                        onSelect={() => setShown(p.id)} edit={(patch) => edit((d) => editPart(d, p.id, patch))} />
                    ))}
                  </div>
                  <div style={{ display: 'flex', gap: 6, padding: '8px 10px' }}>
                    {(['buck', 'link'] as const).map((t) => (
                      <button key={t} type="button" className="btn" onClick={() => { const p = emptyPart(t); edit((d) => ({ ...d, parts: [...d.parts, p] })); setShown(p.id) }}>
                        {t === 'buck' ? '+ Add converter' : '+ Add series part'}</button>
                    ))}
                    {toConfirm.length > 0 && (
                      <button type="button" className="btn" title="Confirms every part whose values are all entered"
                        onClick={() => edit((d) => ({ ...d, parts: d.parts.map((p) => (partGaps(p).length ? p : { ...p, confirmed: true })) }))}>
                        {`I checked them: confirm ${plural(toConfirm.length, 'part')}`}</button>
                    )}
                  </div>
                  {result && <RailResults result={result} stale={stale} onShow={(net) => {
                    const i = store.getState().project!.rails.findIndex((r) => r.net === net)
                    store.getState().setActiveRail(i); store.getState().setTab('board'); leave()
                  }} />}
                  <OpenParts check={check} draft={draft} edit={edit} />
                </div>
                <div style={{ flex: '0 0 300px', borderLeft: '1px solid var(--line)', overflowY: 'auto', padding: '10px 14px', display: 'flex', flexDirection: 'column', gap: 12 }}>
                  {part ? (
                    <PartForm key={part.id} p={part} nets={project.board.nets} reason={found?.reasons[`${part.ref}|${part.to}`]}
                      edit={(patch) => edit((d) => editPart(d, part.id, patch))} copy={() => edit((d) => copyValues(d, part))}
                      canCopy={JSON.stringify(copyValues(draft, part)) !== JSON.stringify(draft)}
                      remove={() => { edit((d) => ({ ...d, parts: d.parts.filter((x) => x.id !== part.id) })); setShown(null) }} />
                  ) : <div style={help}>Select a part to see why it is in the tree, its connections and the loads behind it.</div>}
                  <Loads net={part ? part.to : draft.supply.net} draft={draft} edit={edit} setUp={() => void setUpRails()} />
                </div>
              </div>
            )}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', borderTop: '1px solid var(--line)' }}>
          <div role="status" aria-label="Power tree progress" style={{ ...(run.error && !running ? { ...help, color: 'var(--fail-text)' } : blocked || asking ? warn : help), flex: '1 1 0', minWidth: 0 }}>
            {asking ? `The changes in this window are not saved.${errors.length ? ` To keep them, first correct: ${errors[0]}` : ''}`
              : running && phase === 'dc' ? (run.progress ? `Solving, step ${run.progress.step} of ${run.progress.steps}: ${run.progress.text}` : 'Solving…')
                : blocked ? blocked
                  : run.error ? run.error
                    : draft && (unconfirmed || check?.open.length) ? `Can be solved, but not signed off: ${[unconfirmed ? `${plural(unconfirmed, 'part')} to confirm` : '', check?.open.length ? `${plural(check.open.length, 'part')} without a current` : ''].filter(Boolean).join(', ')}.`
                      : draft ? 'Complete. The rails of this tree are solved together, also with Run DC and Run all.' : ''}
          </div>
          {asking ? (
            <>
              <button type="button" className="btn" onClick={close}>Discard changes</button>
              <button type="button" className="btn" style={primary} onClick={() => setAsking(false)}>Keep editing</button>
            </>
          ) : (
            <>
              {project.tree && <button type="button" className="btn" disabled={running} title="The rails are solved one by one again"
                onClick={() => { store.getState().setTree(null); close() }}>Remove tree</button>}
              {draft && <button type="button" className="btn" disabled={running} title="Replaces this tree and the values entered in it" onClick={() => { setTouched(true); void detect(true) }}>Read from board again</button>}
              <button type="button" className="btn" onClick={leave}>{dirty ? 'Cancel' : 'Close'}</button>
              <button type="button" className="btn" disabled={!draft || !dirty || errors.length > 0 || running} onClick={() => void save()}>Save</button>
              <button type="button" className="btn" disabled={!draft || !!blocked || !check || running} onClick={() => void solve()}
                style={!draft || blocked || !check || running ? undefined : primary}>{panel ? (dirty ? 'Save and run on this layout' : 'Run on this layout') : dirty ? 'Save and solve' : 'Solve'}</button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}

function Head({ children, k }: { children: ReactNode; k?: HintKey }) {
  return <span role="columnheader" style={{ whiteSpace: 'nowrap' }}>{children}{k && <Hint k={k} />}</span>
}

function Notes({ found }: { found: TreeProposal | null }) {
  if (!found || !(found.questions.length + found.alternatives.length)) return null
  return (
    <details open={found.questions.length > 0} style={{ ...help, padding: '8px 12px', borderBottom: '1px solid var(--line)' }}>
      <summary style={{ cursor: 'pointer' }}>{`${plural(found.questions.length + found.alternatives.length, 'note')} from reading the board`}</summary>
      {found.questions.map((q) => <div key={q} style={{ ...warn, marginTop: 4 }}>{q}</div>)}
      {found.alternatives.map((q) => <div key={q} style={{ marginTop: 4 }}>{q}</div>)}
    </details>
  )
}

function Num({ label, value, unit, error, width = 52, optional, onChange }: { label: string; value: string; unit?: string; error?: string | null; width?: number; optional?: boolean; onChange: (t: string) => void }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }} title={error ?? undefined}>
      <input aria-label={label} aria-invalid={!!error || undefined} value={value} spellCheck={false} placeholder={optional ? '' : 'enter'}
        style={{ ...input, width, ...(error ? { borderColor: 'var(--fail)' } : value.trim() || optional ? {} : { borderColor: '#6B5A24' }) }}
        onClick={(e) => e.stopPropagation()} onChange={(e) => onChange(e.target.value)} />
      {unit && <span style={{ color: 'var(--muted)' }}>{unit}</span>}
    </span>
  )
}

function SupplyRow({ draft, found, edit, pick, amps }: {
  draft: TreeDraft; found: TreeProposal | null; edit: (f: (d: TreeDraft) => TreeDraft) => void; pick: (ref: string) => void; amps: string
}) {
  const others = found?.supplies ?? [], s = draft.supply
  const known = others.some((o) => o.ref === s.ref)
  return (
    <div role="row" style={row}>
      <span role="cell" style={{ display: 'flex', alignItems: 'center' }}>
        <select className="sel" aria-label="Supply" value={s.ref} title="Another supply reads its own tree from the board" style={{ width: 150 }} onChange={(e) => pick(e.target.value)}>
          {!known && <option value={s.ref}>{s.ref}</option>}
          {others.map((o) => <option key={o.ref} value={o.ref}>{`${o.ref} · ${plural(o.reaches, 'net')}`}</option>)}
        </select><Hint k="treeSupply" />
      </span>
      <span role="cell" style={{ color: 'var(--text-2)' }}>Supply</span>
      <span role="cell" className="mono" title={s.net} style={oneLine}>{short(s.net)}</span>
      <span role="cell"><Num label="Supply voltage" value={s.voltage} unit="V" onChange={(t) => edit((d) => ({ ...d, supply: { ...d.supply, voltage: t } }))} /></span>
      <span role="cell" className="mono" style={{ ...oneLine, color: 'var(--text-2)' }}>{amps}</span>
      <span role="cell" />
    </div>
  )
}

function pointOf(p: PartDraft, result: TreeResult | undefined): { text: string; title: string } | null {
  if (isLink(p.type)) {
    const k = result?.links.find((x) => x.ref === p.ref && x.to_net === p.to)
    return k ? { text: `${eng(k.i, 'A')} · drops ${eng(k.drop_v, 'V')}`, title: 'Current through the part and the voltage it takes' } : null
  }
  const c = result?.converters.find((x) => x.ref === p.ref && x.out_net === p.to)
  return c ? {
    text: `in ${eng(c.i_in, 'A')} · out ${eng(c.i_out, 'A')} · GND ${eng(c.ground_a, 'A')}`,
    title: `Input ${eng(c.v_in, 'V')} (${eng(c.v_in_min, 'V')} to ${eng(c.v_in_max, 'V')} over all loads), loss ${eng(c.loss_w, 'W')}. GND: the current returning at its ground pads; a negative one flows out of the ground.`,
  } : null
}

function PartRow({ p, depth, loose, idle, changed, selected, result, onSelect, edit }: {
  p: PartDraft; depth: number; loose: boolean; idle: boolean; changed: boolean; selected: boolean; result: TreeResult | undefined
  onSelect: () => void; edit: (patch: Partial<PartDraft>) => void
}) {
  const name = p.ref || 'New part', gaps = partGaps(p), point = pointOf(p, result)
  return (
    <div role="row" aria-label={name} aria-selected={selected} onClick={onSelect} style={{ ...row, cursor: 'pointer', background: selected ? '#2A3A4C' : undefined }}>
      <span role="cell" style={{ ...oneLine, paddingLeft: Math.min(depth, 8) * 14 }}>
        <span aria-hidden="true" style={{ color: 'var(--muted)' }}>└ </span>
        <button type="button" onClick={onSelect} style={{ padding: 0, border: 0, background: 'none', color: 'var(--text)', font: 'inherit', cursor: 'pointer' }}>{name}</button>
        {loose && <span style={{ color: 'var(--warn)', fontSize: 10.5 }}> not connected</span>}
        {changed && <span title="It is not on the board as it was when you confirmed it: check it again" style={{ color: 'var(--warn)', fontSize: 10.5 }}> changed on the board</span>}
        {!loose && !changed && idle && <span title="No load is entered behind it: it is not solved" style={{ color: 'var(--muted)', fontSize: 10.5 }}> no load</span>}
      </span>
      <span role="cell">
        <select className="sel" aria-label={`${name} type`} value={p.type} style={{ width: 100 }} onClick={(e) => e.stopPropagation()} onChange={(e) => edit({ type: e.target.value as PartType })}>
          {TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
        </select>
      </span>
      <span role="cell" className="mono" title={p.to} style={oneLine}>{p.to ? short(p.to) : '—'}</span>
      <span role="cell" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {valuesOf(p.type).map((k) => (
          <Num key={k} label={`${name} ${ARIA[k]}`} value={p[k]} unit={k === 'effMin' ? 'to' : UNIT[k]} error={valueError(p, k)} optional={idle} width={k === 'effMin' || k === 'effMax' ? 46 : 52} onChange={(t) => edit({ [k]: t })} />
        ))}
      </span>
      <span role="cell" className="mono" title={point?.title} style={{ ...oneLine, color: 'var(--text-2)', fontSize: 11 }}>{point?.text ?? ''}</span>
      <span role="cell" title={gaps.length ? `Enter first: ${gaps.join(', ')}` : undefined}>
        <input type="checkbox" aria-label={`${name} confirmed`} checked={p.confirmed} disabled={gaps.length > 0 && !p.confirmed} style={{ margin: 0 }}
          onClick={(e) => e.stopPropagation()} onChange={(e) => edit({ confirmed: e.target.checked })} />
      </span>
    </div>
  )
}

function Field({ label, k, children }: { label: string; k?: HintKey; children: ReactNode }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '104px minmax(0, 1fr)', alignItems: 'center', gap: 6 }}>
      <span style={{ color: 'var(--muted)', fontSize: 11.5, whiteSpace: 'nowrap' }}>{label}{k && <Hint k={k} />}</span>{children}
    </div>
  )
}

const full: CSSProperties = { ...input, width: '100%' }

function PartForm({ p, nets, reason, edit, copy, canCopy, remove }: {
  p: PartDraft; nets: string[]; reason: string | undefined; edit: (patch: Partial<PartDraft>) => void; copy: () => void; canCopy: boolean; remove: () => void
}) {
  const listId = useId()
  const place = (k: Place, label: string, hint?: HintKey) => (
    <Field label={label} k={hint}><input aria-label={label} value={p[k]} placeholder={p.ref || 'the converter'} spellCheck={false} style={full} onChange={(e) => edit({ [k]: e.target.value })} /></Field>
  )
  const net = (k: 'from' | 'to', label: string) => (
    <Field label={label}><input aria-label={label} list={listId} value={p[k]} title={p[k]} placeholder="net" spellCheck={false} style={full} onChange={(e) => edit({ [k]: e.target.value })} /></Field>
  )
  return (
    <section aria-label="Selected part" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ color: 'var(--text)', fontWeight: 600 }}>{p.ref || 'New part'}</div>
      {reason && <div style={help}>{`${reason[0].toUpperCase()}${reason.slice(1)}.`}</div>}
      <datalist id={listId}>{nets.map((n) => <option key={n} value={n} />)}</datalist>
      <Field label="Reference"><input aria-label="Reference" value={p.ref} placeholder="e.g. U1" spellCheck={false} style={full} onChange={(e) => edit({ ref: e.target.value })} /></Field>
      {net('from', 'Input net')}
      {net('to', 'Output net')}
      {!isLink(p.type) && (
        <>
          {place('in_ref', 'Input part')}
          {place('out_ref', 'Output part')}
          <Field label="Sense point" k="treeSense"><input aria-label="Sense point" value={p.sense_ref} placeholder={p.out_ref || p.ref || 'the output part'} spellCheck={false} style={full} onChange={(e) => edit({ sense_ref: e.target.value })} /></Field>
          {place('ground_ref', 'Return pads', 'treeGround')}
          {place('reference_ref', 'Reference pads')}
          <Field label="Own current" k="treeIq"><span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <input aria-label="Operating current mA" aria-invalid={!!valueError(p, 'iq') || undefined} value={p.iq} placeholder="0" spellCheck={false}
              style={{ ...input, width: 70, ...(valueError(p, 'iq') ? { borderColor: 'var(--fail)' } : {}) }} onChange={(e) => edit({ iq: e.target.value })} />
            <span style={{ color: 'var(--muted)' }}>mA</span></span></Field>
        </>
      )}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {canCopy && <button type="button" className="btn" onClick={copy} title="Only where nothing is entered yet; confirm each part afterwards">
          {isLink(p.type) ? 'Copy resistance to the empty ones' : 'Copy efficiency to the empty ones'}</button>}
        <button type="button" className="btn" onClick={remove}>Remove part</button>
      </div>
    </section>
  )
}

function Loads({ net, draft, edit, setUp }: { net: string; draft: TreeDraft; edit: (f: (d: TreeDraft) => TreeDraft) => void; setUp: () => void }) {
  const list = draft.loads[net]
  const set = (f: (l: LoadDraft[]) => LoadDraft[]) => edit((d) => ({ ...d, loads: { ...d.loads, [net]: f(d.loads[net] ?? []) } }))
  if (!net) return null
  return (
    <section aria-label="Loads of the net" style={{ display: 'flex', flexDirection: 'column', gap: 5, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
      <div style={{ ...oneLine, color: 'var(--text)', fontWeight: 600 }} title={net}>{`Loads on ${short(net)}`}<Hint k="treeLoads" /></div>
      {!list ? (
        <>
          <div style={help}>This net has no rail in the project, so no load of its own is counted.</div>
          <button type="button" className="btn" style={{ alignSelf: 'flex-start' }} onClick={setUp}>Set up rails for me…</button>
        </>
      ) : (
        <>
          {list.length > 0 && <div style={{ display: 'grid', gridTemplateColumns: '1fr 74px 74px 18px', gap: 4, color: 'var(--muted)', fontSize: 10.5 }}><span>Part</span><span>Highest A</span><span>Lowest A</span></div>}
          {list.map((l, i) => {
            const bad = loadError(l), change = (patch: Partial<LoadDraft>) => set((x) => x.map((y, k) => (k === i ? { ...y, ...patch } : y)))
            return (
              <div key={i} title={bad ?? undefined} style={{ display: 'grid', gridTemplateColumns: '1fr 74px 74px 18px', gap: 4, alignItems: 'center' }}>
                <input aria-label={`Load ${i + 1} ref`} value={l.ref} spellCheck={false} style={full} onChange={(e) => change({ ref: e.target.value, assumed: undefined })} />
                <input aria-label={`${l.ref || `Load ${i + 1}`} highest current A`} aria-invalid={!!bad || undefined} value={l.max} placeholder="enter" spellCheck={false}
                  style={{ ...full, ...(bad ? { borderColor: l.max.trim() ? 'var(--fail)' : '#6B5A24' } : {}) }} onChange={(e) => change({ max: e.target.value, assumed: undefined })} />
                <input aria-label={`${l.ref || `Load ${i + 1}`} lowest current A`} value={l.min} placeholder="0" spellCheck={false} style={full} onChange={(e) => change({ min: e.target.value })} />
                <button type="button" className="ib" aria-label={`Remove load ${l.ref || i + 1}`} style={{ width: 18, height: 18, fontSize: 14 }} onClick={() => set((x) => x.filter((_, k) => k !== i))}>×</button>
                {l.assumed && <div style={{ gridColumn: '1 / -1' }}><Assumed part={l.ref} why={l.assumed} onConfirm={() => change({ assumed: undefined })} /></div>}
              </div>
            )
          })}
          <button type="button" className="btn" style={{ alignSelf: 'flex-start' }} onClick={() => set((x) => [...x, { ref: '', max: '', min: '' }])}>+ Add load</button>
        </>
      )}
    </section>
  )
}

function OpenParts({ check, draft, edit }: { check: TreeCheck | null; draft: TreeDraft; edit: (f: (d: TreeDraft) => TreeDraft) => void }) {
  const open = check?.open ?? []
  if (!open.length && !draft.ignored.length) return null
  const ignore = (labels: string[]) => edit((d) => ({ ...d, ignored: [...d.ignored, ...labels.filter((x) => !d.ignored.includes(x))] }))
  return (
    <section aria-label="Parts without a current" style={{ borderTop: '1px solid var(--line)', padding: '8px 10px', display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div style={{ display: 'flex', alignItems: 'center', color: open.length ? 'var(--warn)' : 'var(--text)', fontWeight: 600 }}>
        {open.length ? `${plural(open.length, 'part')} without a current` : 'Every part on this ground has a current or is ignored'}<Hint k="treeOpen" />
        {open.length > 1 && <button type="button" className="btn" style={{ marginLeft: 10 }} title="Their current is then left out of the ground result" onClick={() => ignore(open.map((o) => o.label))}>{`Ignore all ${open.length}`}</button>}
      </div>
      {open.map((o) => {
        const canLoad = !!draft.loads[o.net]
        return (
          <div key={o.label} style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 24 }}>
            <span className="mono" title={o.label} style={{ ...oneLine, flex: '0 0 170px' }}>{`${o.ref} · ${short(o.net)}`}</span>
            <span title={o.reason} style={{ ...help, ...oneLine, flex: '1 1 0', minWidth: 0 }}>{o.reason}</span>
            {canLoad && <button type="button" className="btn" aria-label={`Add ${o.label} as load`} onClick={() => edit((d) => ({ ...d, loads: { ...d.loads, [o.net]: [...d.loads[o.net], { ref: o.ref, max: '', min: '' }] } }))}>Add as load</button>}
            <button type="button" className="btn" aria-label={`Ignore ${o.label}`} onClick={() => ignore([o.label])}>Ignore</button>
          </div>
        )
      })}
      {draft.ignored.length > 0 && (
        <details style={help}>
          <summary style={{ cursor: 'pointer' }}>{`${plural(draft.ignored.length, 'part')} ignored`}</summary>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
            {draft.ignored.map((x) => (
              <button key={x} type="button" className="btn" aria-label={`Count ${x} again`} title="Count this part again" style={{ height: 20, fontSize: 11 }}
                onClick={() => edit((d) => ({ ...d, ignored: d.ignored.filter((y) => y !== x) }))}>{`${x} ×`}</button>
            ))}
          </div>
        </details>
      )}
    </section>
  )
}

function RailResults({ result, stale, onShow }: { result: TreeResult; stale: boolean; onShow: (net: string) => void }) {
  const th = { textAlign: 'left', padding: '0 10px', height: 22, color: 'var(--muted)', font: '600 10.5px var(--font-ui)', whiteSpace: 'nowrap' } as const
  const td = { padding: '0 10px', height: 24, whiteSpace: 'nowrap' } as const
  return (
    <section aria-label="Rail results" style={{ borderTop: '1px solid var(--line)', padding: '8px 0' }}>
      <div style={{ padding: '0 10px 4px', color: 'var(--text)', fontWeight: 600 }}>Rails at their worst load combination{stale && <>{' '}<Tag text="STALE" /></>}</div>
      <table aria-label="Rail results" className="mono" style={{ borderCollapse: 'collapse', fontSize: 11.5, width: '100%', opacity: stale ? 0.6 : 1 }}>
        <thead><tr>{['Rail', 'Worst load', 'Copper', 'Series parts', 'GND rise', 'Total', 'Budget', ''].map((h) => <th key={h} scope="col" style={th}>{h}</th>)}</tr></thead>
        <tbody>
          {Object.entries(result.rails).map(([net, r]) => {
            const w = r.loads.reduce((a, b) => (b.total_v > a.total_v ? b : a), r.loads[0])
            return (
              <tr key={net} style={{ borderTop: '1px solid var(--line-soft)' }}>
                <td style={td}><button type="button" title={`${net}: show it on the board`} onClick={() => onShow(net)} style={{ padding: 0, border: 0, background: 'none', color: '#8CC4F5', font: 'inherit', cursor: 'pointer' }}>{short(net)}</button></td>
                <td style={td}>{w?.ref ?? '—'}</td>
                {(['copper_v', 'links_v', 'ground_v', 'total_v'] as const).map((k) => <td key={k} style={td}>{w ? eng(w[k], 'V') : '—'}</td>)}
                <td style={td}>{eng(r.budget_v, 'V')}</td>
                <td title={r.problems.join('; ') || undefined} style={{ ...td, color: r.passed ? 'var(--ok)' : 'var(--fail-text)' }}>{r.passed ? 'within budget' : r.problems.length ? 'converter out of range' : 'over budget'}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {result.tree.ignored.length > 0 && <div style={{ ...help, padding: '4px 10px 0' }}>{`Without the current of ${plural(result.tree.ignored.length, 'ignored part')}.`}</div>}
    </section>
  )
}

/** The tree's line in Analysis setup: the way into the window, and whether the active rail is on the tree. */
export function PowerTreeButton() {
  const store = useAppStore()
  const { tree, net } = useApp(useShallow((s) => ({ tree: s.project?.tree, net: s.project?.rails[s.activeRail]?.net })))
  return (
    <>
      <button type="button" className="btn" style={{ display: 'flex', justifyContent: 'center', width: '100%', marginTop: 4 }} title="Every converter and series part, solved together on one ground"
        onClick={() => store.getState().setTreeOpen(true)}>Power tree…</button>
      {onTree(tree, net) && <div style={{ ...help, marginTop: 4 }}>This rail is in the power tree: Run DC solves it with the rails that share its ground.</div>}
    </>
  )
}
