import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { zoneNets } from '../board/view'
import type { JumperState, RailJumper, RailSuggestion, RailSuggestions } from '../engine/types'
import { eng } from '../format'
import { useApp, useAppStore } from '../store/context'
import type { Selection } from '../store/store'
import { Assumed } from './Assumed'
import { Hint } from './Hint'
import type { HintKey } from './hints'
import {
  activeLoads, currentOf, currentText, draftOf, loadsOf, missing, openCurrents, parseCurrent, parseVoltage, portOf, redraft, returnOf, returnsOf, setupOf, type Drafts, type RailDraft,
} from './railSetup'

const input = {
  minWidth: 0, boxSizing: 'border-box', height: 22, padding: '0 6px', border: '1px solid #343941', borderRadius: 3,
  background: '#141619', color: 'var(--text)', font: '11.5px var(--font-mono)',
} as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const warn = { ...help, color: 'var(--warn)' } as const
const oneLine = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const
const short = (net: string) => net.split('/').pop() || net

/**
 * Host of the guided rail setup: a new one for every board, so suggestions never outlive the board they were read from.
 * `docked`: beside the board (the workbench), where the board shows what is being filled in and takes clicks; else a window
 * over everything (the small window beside KiCad, which has no board of its own).
 */
export function RailSetupDialog({ docked = false }: { docked?: boolean }) {
  const { open, boardId } = useApp(useShallow((s) => ({ open: s.railSetupOpen, boardId: s.project?.board.board_id })))
  return open && boardId ? <Dialog key={boardId} docked={docked} /> : null
}

/** What the board should light up, and what a click on it is for. */
interface OnBoard { show: (net: string, ref?: string, more?: string) => void; picked: string | null; picking: boolean; setPicking: (on: boolean) => void; docked: boolean }

function Dialog({ docked }: { docked: boolean }) {
  const store = useAppStore()
  const titleId = useId()
  const { rails, running, panel } = useApp(useShallow((s) => ({ rails: s.project!.rails, running: s.running !== null, panel: s.kicadPanel })))
  const [found, setFound] = useState<RailSuggestions | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<Drafts>({})
  const [shown, setShown] = useState<string | null>(null)
  const [jumpers, setJumpers] = useState<Record<string, JumperState>>(() => store.getState().project?.jumpers ?? {})
  const [picked, setPicked] = useState<{ ref: string; n: number } | null>(null)
  const [picking, setPicking] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const asked = useRef(0) // the newest rails.suggest: an older one that lands later is dropped
  const own = useRef(false) // the selection is being changed from here, not on the board
  const close = () => store.getState().setRailSetupOpen(false)

  /** Lights up a net on the board, with a part and a second net when given. */
  const show = useCallback((net: string, ref?: string, more?: string) => {
    const st = store.getState()
    own.current = true
    st.select('net', net)
    if (more && more !== net) st.select('net', more, { add: true })
    if (ref) st.select('part', ref, { add: true })
    own.current = false
  }, [store])
  const openRail = useCallback((net: string, zoom = true) => {
    setShown(net); setPicked(null); setPicking(false); setNote(null)
    show(net)
    if (zoom) store.getState().requestZoom({ kind: 'selection' })
  }, [store, show])

  useEffect(() => {
    const mine = ++asked.current
    store.getState().suggestRails().then((r) => {
      if (mine !== asked.current) return
      const st = store.getState(), inProject = st.project?.rails ?? []
      setDrafts(Object.fromEntries(r.rails.map((s) => [s.net, draftOf(s, inProject.find((x) => x.net === s.net))])))
      setFound(r)
      const first = r.rails.find((s) => st.selection.nets.includes(s.net)) ?? r.rails[0]
      if (first) openRail(first.net)
    }, (e: unknown) => { if (mine === asked.current) setError(e instanceof Error ? e.message : String(e)) })
    return () => { asked.current++ }
  }, [store, openRail])

  useEffect(() => {
    // beside the board Esc belongs to whatever has the focus: on the board it clears the selection
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || (docked && !box.current?.contains(document.activeElement))) return
      e.preventDefault(); close()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [docked])

  const inProject = useMemo(() => new Set(rails.filter((r) => r.source.ref).map((r) => r.net)), [rails])
  const list = found?.rails ?? []
  const current = list.find((s) => s.net === shown)
  const left = (s: RailSuggestion) => missing(found!, drafts, s)
  const wanted = (s: RailSuggestion) => !inProject.has(s.net) || drafts[s.net].touched
  const complete = list.filter((s) => wanted(s) && !left(s).length)
  // suggestions alone complete most rails: only those the user worked on, and the one on screen, go in with Add
  const ready = complete.filter((s) => drafts[s.net].touched || s.net === shown)
  const started = list.filter((s) => drafts[s.net].touched && left(s).length)
  const edit = (net: string, patch: Partial<RailDraft>) => setDrafts((d) => ({ ...d, [net]: { ...d[net], ...patch, touched: true } }))
  const add = (which: RailSuggestion[]) => { store.getState().applyRails(which.map((s) => setupOf(found!, drafts, s)), jumpers); close() }

  const setJumper = (ref: string, state: JumperState) => {
    const next = { ...jumpers, [ref]: state }, mine = ++asked.current
    setJumpers(next)
    store.getState().suggestRails(next).then((r) => {
      if (mine !== asked.current || !found) return
      setDrafts((d) => redraft(found, d, r, ref, store.getState().project?.rails ?? []))
      setFound(r)
      setShown((net) => (r.rails.some((s) => s.net === net) ? net : r.rails[0]?.net ?? null))
    }, (e: unknown) => { if (mine === asked.current) { setJumpers(jumpers); setNote(`The jumper could not be changed: ${e instanceof Error ? e.message : String(e)}`) } })
  }

  // ---- a click on the board (or in KiCad, when it is linked) ----
  const onBoard = (sel: Selection) => {
    const nets = [...sel.nets, ...sel.zones.map((z) => zoneNets(store.getState().geometry).get(z) ?? '')]
    const ref = sel.parts.at(-1), has = (s: RailSuggestion) => s.loads.some((l) => l.ref === ref) || s.sources.some((x) => x.ref === ref)
    const byNet = list.find((x) => nets.includes(x.net))
    setNote(null)
    if (ref && (picking || (byNet ? has(byNet) : list.some(has) || !nets.some(Boolean)))) {
      if (picking && current) {
        if (current.sources.some((x) => x.ref === ref)) { edit(current.net, { source: ref, ret: null }); setPicking(false); show(current.net, ref) }
        else setNote(`${ref} is not a part that can feed ${short(current.net)}. Click another one.`)
        return
      }
      const s = byNet && has(byNet) ? byNet : current && has(current) ? current : list.find((x) => x.loads.some((l) => l.ref === ref && l.likely)) ?? list.find(has)
      if (!s) { setNote(`${ref} is not on a supply of this list.`); return }
      setShown(s.net); setPicked((p) => ({ ref, n: (p?.n ?? 0) + 1 })); show(s.net, ref)
    } else if (nets.some(Boolean)) {
      if (picking) { setNote('Click a part, not a net.'); return }
      if (byNet) { setShown(byNet.net); setPicked(null); show(byNet.net) } else setNote(`${short(nets.find(Boolean)!)} is not a supply of this list.`)
    }
  }
  const latest = useRef(onBoard)
  latest.current = onBoard
  useEffect(() => store.subscribe((s, prev) => { if (s.selection !== prev.selection && !own.current) latest.current(s.selection) }), [store])
  // the part clicked on the board: its row in view and its current ready to type
  useEffect(() => {
    if (!picked) return
    const row = box.current?.querySelector(`[data-part="${CSS.escape(picked.ref)}"]`)
    row?.scrollIntoView?.({ block: 'nearest' })
    row?.querySelector<HTMLInputElement>('input[data-current]:not(:disabled)')?.focus({ preventScroll: true })
  }, [picked])

  const board: OnBoard = { show, picked: picked?.ref ?? null, picking, setPicking, docked }
  const frame = (
    <div ref={box} role="dialog" aria-modal={docked ? undefined : true} aria-labelledby={titleId} style={{
      display: 'flex', flexDirection: 'column', background: 'var(--panel)', ...(docked ? { flex: '1 1 0', minHeight: 0 } : {
        width: 'min(960px, calc(100vw - 40px))', height: 'min(660px, calc(100vh - 40px))', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)',
      }),
    }}>
      <div id={titleId} className="ph" style={{ height: docked ? undefined : 30, flex: '0 0 auto' }}>Set up rails for me</div>
      <div style={{ ...help, padding: '8px 14px', borderBottom: '1px solid var(--line)' }}>
        {`Pick a supply and check what CopperEM suggests. Currents in amber are suggestions: correct them, or confirm them once checked. ${docked ? 'Click a part or net on the board to find it here.' : 'Point at an i for an explanation.'}`}
      </div>
      {note && <div role="status" aria-label="Board note" style={{ ...warn, padding: '6px 14px', borderBottom: '1px solid var(--line)' }}>{note}</div>}
      {error !== null ? <div role="alert" style={{ flex: '1 1 0', padding: 14, color: 'var(--fail-text)', whiteSpace: 'normal' }}>{`The board could not be read for suggestions: ${error}`}</div>
        : !found ? <div role="status" style={{ flex: '1 1 0', padding: 14, color: 'var(--muted)' }}>Reading the board…</div>
          : !list.length ? <NoRails found={found} />
            : (
              <div style={{ flex: '1 1 0', minHeight: 0, display: 'flex' }}>
                <div style={{ flex: docked ? '0 0 136px' : '0 0 250px', overflowY: 'auto', borderRight: '1px solid var(--line)' }}>
                  <div role="listbox" aria-label="Rails found">
                    {list.map((s) => (
                      <RailRow key={s.net} s={s} left={left(s)} open={openCurrents(found, drafts, s)} selected={s.net === shown}
                        inProject={!wanted(s)} onSelect={() => openRail(s.net)} />
                    ))}
                  </div>
                  <Skipped found={found} />
                </div>
                {current && <RailForm key={current.net} s={current} found={found} drafts={drafts} inProject={inProject.has(current.net)} board={board}
                  edit={(p) => edit(current.net, p)} setJumper={setJumper} />}
              </div>
            )}
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, padding: '10px 14px', borderTop: '1px solid var(--line)' }}>
        <div role="status" aria-label="Setup progress" style={{ ...(started.length ? warn : help), flex: '1 1 160px', minWidth: 0 }}>
          {started.length ? `Not finished, will not be added: ${started.map((s) => `${short(s.net)} (needs ${left(s).join(', ')})`).join('; ')}`
            : ready.length ? (panel ? 'Next: press Run.' : 'Next: press Run all in Analysis setup.') : 'A rail can be added once its voltage, source and currents are known.'}
        </div>
        <button type="button" className="btn" onClick={close}>Cancel</button>
        {complete.length > ready.length && <button type="button" className="btn" disabled={running} title={complete.map((s) => short(s.net)).join(', ')} onClick={() => add(complete)}>{`Add all ${complete.length}`}</button>}
        <button type="button" className="btn" disabled={!ready.length || running} onClick={() => add(ready)}
          style={ready.length && !running ? { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } : undefined}>
          {ready.length > 1 ? `Add ${ready.length} rails` : ready.length ? `Add ${short(ready[0].net)}` : 'Add rail'}</button>
      </div>
    </div>
  )
  return docked ? frame : (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}>{frame}</div>
  )
}

function RailRow({ s, left, open, selected, inProject, onSelect }: { s: RailSuggestion; left: string[]; open: number; selected: boolean; inProject: boolean; onSelect: () => void }) {
  return (
    <button type="button" role="option" aria-selected={selected} aria-label={s.net} title={s.net} onClick={onSelect} style={{
      display: 'block', width: '100%', padding: '6px 12px', border: 0, borderBottom: '1px solid var(--line-soft)', textAlign: 'left', cursor: 'pointer',
      background: selected ? '#2A3A4C' : 'transparent', color: 'var(--text)',
    }}>
      <div className="mono" style={oneLine}>{short(s.net)}</div>
      <div style={{ ...oneLine, fontSize: 10.5, color: inProject || (!left.length && !open) ? 'var(--ok)' : left.length ? 'var(--muted)' : 'var(--warn)' }}>
        {inProject ? '✓ in the project' : left.length ? `needs ${left.join(', ')}` : open ? `${open} to confirm` : '✓ ready to add'}
      </div>
    </button>
  )
}

function Skipped({ found }: { found: RailSuggestions }) {
  if (!found.skipped.length) return null
  return (
    <details style={{ ...help, padding: '8px 12px' }}>
      <summary style={{ cursor: 'pointer' }}>{`${found.skipped.length} power net${found.skipped.length === 1 ? '' : 's'} not suggested`}</summary>
      {found.skipped.map((k) => <div key={k.net} title={k.net} style={{ marginTop: 4 }}><span className="mono">{short(k.net)}</span>{`: ${k.reason}`}</div>)}
      <div style={{ marginTop: 4 }}>To analyse one anyway, use Rail, Add rail… in Analysis setup.</div>
    </details>
  )
}

function NoRails({ found }: { found: RailSuggestions }) {
  return (
    <div style={{ flex: '1 1 0', overflowY: 'auto', padding: 14 }}>
      <div style={{ color: 'var(--text)', whiteSpace: 'normal' }}>No supply net with a load was found.</div>
      <div style={{ ...help, margin: '6px 0' }}>If a net should be a supply, set its class to power in the Net classification tab, then open this window again.</div>
      <Skipped found={found} />
    </div>
  )
}

/** One field group: the professional term, its hint, and in a few words what is wanted. */
function Step({ n, title, ask, hint, done, children }: { n: number; title: string; ask: string; hint: HintKey; done: boolean; children: ReactNode }) {
  return (
    <section aria-label={`Step ${n}`} style={{ display: 'flex', gap: 10 }}>
      <span aria-hidden="true" data-done={done || undefined} style={{
        flex: '0 0 18px', height: 18, borderRadius: 9, fontSize: 10.5, lineHeight: '18px', textAlign: 'center',
        background: done ? '#23402B' : '#2F4A66', color: done ? 'var(--ok)' : '#EAF4FF',
      }}>{done ? '✓' : n}</span>
      <div style={{ flex: '1 1 0', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 5 }}>
        <div style={{ display: 'flex', alignItems: 'center', fontSize: 12, lineHeight: '18px' }}>
          <span style={{ flex: '0 0 auto', color: 'var(--text)', fontWeight: 600 }}>{title}</span><Hint k={hint} />
          <span style={{ ...oneLine, minWidth: 0, marginLeft: 10, color: 'var(--muted)', fontSize: 11 }}>{ask}</span>
        </div>
        {children}
      </div>
    </section>
  )
}

/** The rail at a glance: where the current comes from, the net, and what draws it. */
function Overview({ from, net, volts, loads, total }: { from: string; net: string; volts: string; loads: number; total: number }) {
  const box = (head: string, value: string, note: string, strong = false) => (
    <div style={{ flex: '1 1 0', minWidth: 0, padding: '6px 10px', border: `1px solid ${strong ? '#2C77B8' : 'var(--line)'}`, borderRadius: 3, background: 'var(--bg)' }}>
      <div style={{ color: 'var(--muted)', fontSize: 10.5 }}>{head}</div>
      <div className="mono" title={value} style={{ ...oneLine, color: 'var(--text)', fontSize: 12.5, lineHeight: '19px' }}>{value}</div>
      <div style={{ ...oneLine, color: 'var(--text-2)', fontSize: 11 }}>{note}</div>
    </div>
  )
  const arrow = <span aria-hidden="true" style={{ alignSelf: 'center', color: 'var(--muted)', fontSize: 14 }}>→</span>
  return (
    <div role="group" aria-label="Rail overview" style={{ display: 'flex', gap: 8 }}>
      {box('Source', from || 'not chosen', 'power comes in')}{arrow}
      {box('Rail', net, volts, true)}{arrow}
      {box('Loads', loads ? `${loads} part${loads === 1 ? '' : 's'}` : 'none', total > 0 ? `${eng(total, 'A')} in total` : 'no current entered yet')}
    </div>
  )
}

function RailForm({ s, found, drafts, inProject, board, edit, setJumper }: {
  s: RailSuggestion; found: RailSuggestions; drafts: Drafts; inProject: boolean; board: OnBoard; edit: (p: Partial<RailDraft>) => void; setJumper: (ref: string, state: JumperState) => void
}) {
  const d = drafts[s.net], of = new Map(loadsOf(s, d).map((l) => [l.ref, currentOf(found, drafts, s, l)]))
  const loads = loadsOf(s, d), on = activeLoads(s, d), port = portOf(s, d)
  const source = s.sources.find((x) => x.ref === d.source)
  const empty = on.filter((l) => !(d.current[l.ref] ?? '').trim() && of.get(l.ref)!.amps === null)
  const ret = returnOf(s, d), returns = returnsOf(s, d)
  const askReturn = s.ref_net !== null && !!source && (!source.on_ref_net || !!ret)
  // the GND return is solved between the return source's and every load's ground pads: one part without one stops it
  const noReturn = s.ref_net === null ? [] : on.filter((l) => !l.on_ref_net).map((l) => l.ref)
  const total = on.reduce((sum, l) => sum + (of.get(l.ref)!.amps ?? 0), 0)
  const open = on.filter((l) => of.get(l.ref)!.amps !== null && !of.get(l.ref)!.sure)
  const setCurrent = (values: Record<string, string>) => edit({ current: { ...d.current, ...values }, assumed: Object.fromEntries(Object.entries(d.assumed).filter(([ref]) => !(ref in values))) })
  const jumpers = s.jumpers ?? [], after = jumpers.length ? 1 : 0
  const label = (o: { ref: string; value: string }) => (o.value && o.value !== o.ref ? `${o.ref} · ${o.value}` : o.ref)
  const badVoltage = d.voltage.trim() !== '' && parseVoltage(d.voltage) === null
  const portLoad = on.find((l) => l.ref === port)
  return (
    <div style={{ flex: '1 1 0', minWidth: 0, overflowY: 'auto', padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div>
        <Overview from={d.source} net={short(s.net)} loads={on.length} total={total}
          volts={parseVoltage(d.voltage) === null ? 'voltage not set' : eng(parseVoltage(d.voltage)!, 'V')} />
        {s.ref_net === null && <div style={{ ...warn, marginTop: 6 }}>No ground net was found on its parts: set this rail up by hand with Rail, Add rail… in Analysis setup.</div>}
        {inProject && <div style={{ ...warn, marginTop: 6 }}>This rail is already in the project. If you change it here, its source, return source, loads and port are replaced.</div>}
      </div>

      <Step n={1} title="Voltage" ask="Nominal voltage of this supply" hint="voltage" done={parseVoltage(d.voltage) !== null}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <input aria-label="Rail voltage" aria-invalid={badVoltage || undefined} value={d.voltage} spellCheck={false} style={{ ...input, width: 90 }} onChange={(e) => edit({ voltage: e.target.value })} />
          <span style={{ color: 'var(--muted)' }}>V</span>
          <span style={help}>{badVoltage ? 'must be a positive number' : s.voltage === null ? `${s.voltage_reason}: enter it` : s.voltage_reason}</span>
        </div>
      </Step>

      <Step n={2} title="Source" ask="The part that feeds this net" hint="source" done={!!source}>
        <select className="sel" aria-label="Power source" value={d.source} style={{ width: 340, maxWidth: '100%' }} onFocus={() => board.show(s.net, d.source || undefined)}
          onChange={(e) => { edit({ source: e.target.value, ret: null }); board.show(s.net, e.target.value) }}>
          {!source && <option value="" disabled>Choose a part</option>}
          {s.sources.map((o) => <option key={o.ref} value={o.ref}>{label(o)}</option>)}
        </select>
        {board.docked && (
          <button type="button" className="btn" aria-pressed={board.picking} style={{ alignSelf: 'flex-start', height: 22, ...(board.picking ? { borderColor: '#2C77B8', color: '#EAF4FF' } : {}) }}
            onClick={() => { board.show(s.net); board.setPicking(!board.picking) }}>{board.picking ? 'Click the part on the board…' : 'Pick on the board'}</button>
        )}
        <div style={source ? help : warn}>{!source ? s.source_reason : d.source === s.source ? `Suggested: ${s.source_reason}.` : source.reason ? `${source.reason}.` : 'Your choice.'}
</div>
        {askReturn && (
          <>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 3 }}>
              <span style={{ color: 'var(--text-2)', fontSize: 11.5 }}>Return source</span><Hint k="returnSource" />
              <select className="sel" aria-label="Return source" value={ret} style={{ flex: '0 1 236px', minWidth: 0 }} onChange={(e) => edit({ ret: e.target.value })}>
                <option value="" disabled={!source!.on_ref_net}>{source!.on_ref_net ? `${source!.ref} (the source)` : 'Choose a part'}</option>
                {ret && !returns.some((r) => r.ref === ret) && <option value={ret}>{ret}</option>}
                {returns.map((r) => <option key={r.ref} value={r.ref}>{label(r)}</option>)}
              </select>
            </div>
            <div style={ret ? help : warn}>{!ret ? `${source!.ref} has no pad on ${s.ref_net}${source!.return_reason ? `. ${source!.return_reason[0].toUpperCase()}${source!.return_reason.slice(1)}` : ''}. Without a return source the drop in the ground return is not solved, and the rail stays "Not signed off".`
              : ret === source!.return_ref ? `Suggested, because ${source!.ref} has no pad on ${s.ref_net}: ${source!.return_reason}. Check it.` : 'Your choice.'}</div>
          </>
        )}
      </Step>

      {jumpers.length > 0 && (
        <Step n={3} title="Jumpers" ask="As they are on your real board" hint="jumper" done={jumpers.every((j) => j.set_by_user || j.drawn === j.state && j.drawn !== 'open')}>
          {jumpers.map((j) => <Jumper key={j.ref} j={j} net={s.net} board={board} set={(state) => setJumper(j.ref, state)} />)}
        </Step>
      )}

      <Step n={3 + after} title="Sinks (loads)" ask="The parts that draw current, with their maximum supply current" hint="sinks" done={on.length > 0 && !empty.length && !open.length}>
        <div style={help}>Enter amps (0.5) or milliamps (500m). Amber values are suggestions, mostly on the high side. Untick a part that draws almost nothing.</div>
        <div role="table" aria-label="Loads" style={{ border: '1px solid var(--line)', borderRadius: 3 }}>
          {loads.map((l) => {
            const c = of.get(l.ref)!, text = d.current[l.ref] ?? '', bad = !!d.on[l.ref] && text.trim() !== '' && parseCurrent(text) === null
            return (
              <div key={l.ref} role="row" data-part={l.ref} aria-selected={board.picked === l.ref || undefined} onFocus={() => board.show(s.net, l.ref, l.feeds?.[0])} style={{
                padding: '4px 8px', borderBottom: '1px solid var(--line-soft)', opacity: d.on[l.ref] ? 1 : 0.6, background: board.picked === l.ref ? '#2A3A4C' : undefined,
              }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input type="checkbox" aria-label={`${l.ref} draws current`} checked={!!d.on[l.ref]} onChange={(e) => edit({ on: { ...d.on, [l.ref]: e.target.checked } })} style={{ margin: 0 }} />
                <button type="button" title={`Show ${label(l)} on the board`} onClick={() => board.show(s.net, l.ref, l.feeds?.[0])}
                  style={{ ...oneLine, flex: '1 1 0', minWidth: 0, padding: 0, border: 0, background: 'transparent', color: 'var(--text)', font: 'inherit', textAlign: 'left', cursor: 'pointer' }}>{label(l)}</button>
                {d.on[l.ref] && c.amps !== null && !c.sure && <Assumed part={l.ref} why={c.why[0].toUpperCase() + c.why.slice(1)} tag={c.tag} onConfirm={() => setCurrent({ [l.ref]: currentText(c.amps!) })} />}
                <input data-current className={c.sure ? undefined : 'suggested'} aria-label={`${l.ref} current A`} aria-invalid={bad || undefined} value={text} disabled={!d.on[l.ref]} placeholder={!d.on[l.ref] ? 'left out' : c.amps === null ? 'enter' : currentText(c.amps)} spellCheck={false}
                  style={{ ...input, width: 80, flex: '0 0 80px', ...(bad ? { borderColor: 'var(--fail)' } : {}) }} onChange={(e) => setCurrent({ [l.ref]: e.target.value })} />
                <span style={{ color: 'var(--muted)' }}>A</span>
                </div>
                <div style={{ ...help, paddingLeft: 19 }}>{l.reason}{d.on[l.ref] && !text.trim() && c.why ? `. ${c.why[0].toUpperCase()}${c.why.slice(1)}` : ''}</div>
              </div>
            )
          })}
        </div>
        {open.length > 1 && (
          <button type="button" className="btn" style={{ alignSelf: 'flex-start', height: 22 }}
            onClick={() => setCurrent(Object.fromEntries(open.map((l) => [l.ref, currentText(of.get(l.ref)!.amps!)])))}>{`I checked them: confirm all ${open.length}`}</button>
        )}
        {open.length > 0 && <div style={warn}>{`${open.length} current${open.length === 1 ? ' is a suggestion' : 's are suggestions'}. You can run with ${open.length === 1 ? 'it' : 'them'}, but the rail stays "Not signed off" until you confirm or correct ${open.length === 1 ? 'it' : 'them'}.`}</div>}
        {empty.length > 0 && empty.length < on.length && (
          <button type="button" className="btn" style={{ alignSelf: 'flex-start', height: 22 }}
            onClick={() => edit({ on: { ...d.on, ...Object.fromEntries(empty.map((l) => [l.ref, false])) } })}>
            {`Leave out the ${empty.length} part${empty.length === 1 ? '' : 's'} without a current`}</button>
        )}
        {noReturn.length > 0 && (
          <div style={warn}>{`${noReturn.join(', ')} ${noReturn.length === 1 ? 'has' : 'have'} no pad on ${s.ref_net}, so the drop in the ground return cannot be solved. You still get the supply result, but the rail stays "Not signed off".`}</div>
        )}
        {total > 0 && <div style={help}>{`The impedance target assumes a load step of half the total, ${eng(total / 2, 'A')}. You can change it afterwards, as Load step.`}</div>}
      </Step>

      <Step n={4 + after} title="Impedance port" ask="The chip at which the supply impedance is checked" hint="port" done={!!port}>
        <select className="sel" aria-label="Impedance port" value={port} disabled={!on.length} style={{ width: 340, maxWidth: '100%' }} onFocus={() => board.show(s.net, port || undefined)}
          onChange={(e) => { edit({ port: e.target.value }); board.show(s.net, e.target.value) }}>
          {on.map((l) => <option key={l.ref} value={l.ref}>{label(l)}</option>)}
        </select>
        {portLoad && !portLoad.on_ref_net && s.ref_net !== null && <div style={warn}>{`${portLoad.ref} has no pad on ${s.ref_net}: its ground connection has to be estimated. Choose a part that has one if you can.`}</div>}
      </Step>
    </div>
  )
}

/** One jumper of the rail: how it is drawn, and how it is on the real board. */
function Jumper({ j, net, board, set }: { j: RailJumper; net: string; board: OnBoard; set: (state: JumperState) => void }) {
  const ways = Object.entries(j.ways ?? {}) as [JumperState, string[]][]
  const closed = j.state !== 'open' && j.state !== ''
  const drawn = !j.drawn ? 'KiCad does not show how it is set' : ways.length && j.drawn !== 'open' ? `Drawn with pads ${j.drawn} joined in KiCad` : `Drawn ${j.drawn} in KiCad`
  const taken = j.set_by_user ? ', set by you' : !j.state ? '. Choose how it is on your board' : closed && j.drawn !== j.state ? `; taken as bridged. Set it to Open if it is not closed on your board` : ''
  return (
    <div data-part={j.ref} onFocus={() => board.show(net, j.ref, j.other || undefined)} style={{ padding: '3px 0', background: board.picked === j.ref ? '#2A3A4C' : undefined }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="mono" title={j.value} style={{ color: 'var(--text)' }}>{j.ref}</span>
        <span title={j.other} style={{ ...oneLine, flex: '1 1 0', minWidth: 0, color: 'var(--text-2)', fontSize: 11.5 }}>{j.other ? `${short(net)} ↔ ${short(j.other)}` : 'not joined to this net'}</span>
        <select className="sel" aria-label={`${j.ref} on your board`} value={j.state} style={{ flex: `0 1 ${ways.length ? 190 : 92}px`, minWidth: 0 }} onChange={(e) => set(e.target.value as JumperState)}>
          {!j.state && <option value="" disabled>Choose…</option>}
          {ways.length ? ways.map(([w, nets]) => <option key={w} value={w}>{`${w}: ${nets.map(short).join(' ↔ ')}`}</option>) : <option value="bridged">Bridged</option>}
          <option value="open">Open</option>
        </select>
      </div>
      <div style={help}>{`${drawn}${taken}.`}</div>
      {j.conflict && <div style={closed ? warn : help}>{`Both nets have a supply of their own${closed ? '. Bridged, this ties the two together, and one can push current back into the other' : ', so it is taken as open'}.`}</div>}
      {j.board && closed && <div style={warn}>{`${j.board} is a whole board that can make this supply itself. Bridge only the one input you power it from: with two, one supply pushes current back into the other.`}</div>}
    </div>
  )
}
