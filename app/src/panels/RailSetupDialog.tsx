import { useEffect, useId, useMemo, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { RailSuggestion, RailSuggestions } from '../engine/types'
import { eng } from '../format'
import { useApp, useAppStore } from '../store/context'
import { activeLoads, draftOf, loadsOf, missing, parseCurrent, parseVoltage, portOf, setupOf, type RailDraft } from './railSetup'

const input = {
  minWidth: 0, boxSizing: 'border-box', height: 22, padding: '0 6px', border: '1px solid #343941', borderRadius: 3,
  background: '#141619', color: 'var(--text)', font: '11.5px var(--font-mono)',
} as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const warn = { ...help, color: 'var(--warn)' } as const
const oneLine = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const
const short = (net: string) => net.split('/').pop() || net

/** Host of the guided rail setup: a new window for every board, so suggestions never outlive the board they were read from. */
export function RailSetupDialog() {
  const { open, boardId } = useApp(useShallow((s) => ({ open: s.railSetupOpen, boardId: s.project?.board.board_id })))
  return open && boardId ? <Dialog key={boardId} /> : null
}

function Dialog() {
  const store = useAppStore()
  const titleId = useId()
  const { rails, running } = useApp(useShallow((s) => ({ rails: s.project!.rails, running: s.running !== null })))
  const [found, setFound] = useState<RailSuggestions | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<Record<string, RailDraft>>({})
  const [shown, setShown] = useState<string | null>(null)
  const close = () => store.getState().setRailSetupOpen(false)

  useEffect(() => {
    let gone = false
    store.getState().suggestRails().then((r) => {
      if (gone) return
      const inProject = store.getState().project?.rails ?? []
      setDrafts(Object.fromEntries(r.rails.map((s) => [s.net, draftOf(s, inProject.find((x) => x.net === s.net))])))
      setShown(r.rails[0]?.net ?? null)
      setFound(r)
    }, (e: unknown) => { if (!gone) setError(e instanceof Error ? e.message : String(e)) })
    return () => { gone = true }
  }, [store])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); close() } }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const inProject = useMemo(() => new Set(rails.filter((r) => r.source.ref).map((r) => r.net)), [rails])
  const list = found?.rails ?? []
  const wanted = (s: RailSuggestion) => !inProject.has(s.net) || drafts[s.net].touched
  const ready = list.filter((s) => wanted(s) && !missing(s, drafts[s.net]).length)
  const started = list.filter((s) => drafts[s.net].touched && missing(s, drafts[s.net]).length)
  const current = list.find((s) => s.net === shown)
  const edit = (net: string, patch: Partial<RailDraft>) => setDrafts((d) => ({ ...d, [net]: { ...d[net], ...patch, touched: true } }))
  const add = () => { store.getState().applyRails(ready.map((s) => setupOf(s, drafts[s.net]))); close() }

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} style={{
        width: 'min(960px, calc(100vw - 40px))', height: 'min(660px, calc(100vh - 40px))', display: 'flex', flexDirection: 'column',
        background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)',
      }}>
        <div id={titleId} className="ph" style={{ height: 30, flex: '0 0 30px' }}>Set up rails for me</div>
        <div style={{ ...help, padding: '8px 14px', borderBottom: '1px solid var(--line)' }}>
          A rail is one supply net, such as +3V3. These suggestions are read from your board: check them, then enter the current each
          part draws (from its datasheet). You only need to fill in the rails you want to analyse.
        </div>
        {error !== null ? <div role="alert" style={{ flex: '1 1 0', padding: 14, color: 'var(--fail-text)', whiteSpace: 'normal' }}>{`The board could not be read for suggestions: ${error}`}</div>
          : !found ? <div role="status" style={{ flex: '1 1 0', padding: 14, color: 'var(--muted)' }}>Reading the board…</div>
            : !list.length ? <NoRails found={found} />
              : (
                <div style={{ flex: '1 1 0', minHeight: 0, display: 'flex' }}>
                  <div style={{ flex: '0 0 250px', overflowY: 'auto', borderRight: '1px solid var(--line)' }}>
                    <div role="listbox" aria-label="Rails found">
                      {list.map((s) => (
                        <RailRow key={s.net} s={s} left={missing(s, drafts[s.net])} selected={s.net === shown}
                          inProject={!wanted(s)} onSelect={() => setShown(s.net)} />
                      ))}
                    </div>
                    <Skipped found={found} />
                  </div>
                  {current && <RailForm key={current.net} s={current} d={drafts[current.net]} inProject={inProject.has(current.net)}
                    edit={(p) => edit(current.net, p)} />}
                </div>
              )}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', borderTop: '1px solid var(--line)' }}>
          <div role="status" aria-label="Setup progress" style={{ ...(started.length ? warn : help), flex: '1 1 0', minWidth: 0 }}>
            {started.length ? `Not finished, will not be added: ${started.map((s) => `${short(s.net)} (needs ${missing(s, drafts[s.net]).join(', ')})`).join('; ')}`
              : ready.length ? 'Next: press Run all in Analysis setup.' : 'Enter a current for every ticked part of a rail to add it.'}
          </div>
          <button type="button" className="btn" onClick={close}>Cancel</button>
          <button type="button" className="btn" disabled={!ready.length || running} onClick={add}
            style={ready.length && !running ? { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } : undefined}>
            {ready.length > 1 ? `Add ${ready.length} rails` : ready.length ? `Add ${short(ready[0].net)}` : 'Add rail'}</button>
        </div>
      </div>
    </div>
  )
}

function RailRow({ s, left, selected, inProject, onSelect }: { s: RailSuggestion; left: string[]; selected: boolean; inProject: boolean; onSelect: () => void }) {
  return (
    <button type="button" role="option" aria-selected={selected} aria-label={s.net} title={s.net} onClick={onSelect} style={{
      display: 'block', width: '100%', padding: '6px 12px', border: 0, borderBottom: '1px solid var(--line-soft)', textAlign: 'left', cursor: 'pointer',
      background: selected ? '#2A3A4C' : 'transparent', color: 'var(--text)',
    }}>
      <div className="mono" style={oneLine}>{short(s.net)}</div>
      <div style={{ ...oneLine, fontSize: 10.5, color: inProject || !left.length ? 'var(--ok)' : 'var(--muted)' }}>
        {inProject ? '✓ in the project' : left.length ? `needs ${left.join(', ')}` : '✓ ready to add'}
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

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <section aria-label={title} style={{ display: 'flex', gap: 10 }}>
      <span aria-hidden="true" style={{ flex: '0 0 18px', height: 18, borderRadius: 9, background: '#2F4A66', color: '#EAF4FF', fontSize: 10.5, lineHeight: '18px', textAlign: 'center' }}>{n}</span>
      <div style={{ flex: '1 1 0', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 5 }}>
        <div style={{ color: 'var(--text)', fontWeight: 600, fontSize: 12, lineHeight: '18px' }}>{title}</div>
        {children}
      </div>
    </section>
  )
}

function RailForm({ s, d, inProject, edit }: { s: RailSuggestion; d: RailDraft; inProject: boolean; edit: (p: Partial<RailDraft>) => void }) {
  const loads = loadsOf(s, d), on = activeLoads(s, d), port = portOf(s, d)
  const source = s.sources.find((x) => x.ref === d.source)
  const empty = on.filter((l) => !(d.current[l.ref] ?? '').trim())
  // the GND return is solved between the source's and every load's ground pads: one part without one stops it
  const noReturn = s.ref_net === null ? [] : [...(source && !source.on_ref_net ? [source.ref] : []), ...on.filter((l) => !l.on_ref_net).map((l) => l.ref)]
  const total = on.reduce((sum, l) => sum + (parseCurrent(d.current[l.ref] ?? '') ?? 0), 0)
  const label = (o: { ref: string; value: string }) => (o.value && o.value !== o.ref ? `${o.ref} · ${o.value}` : o.ref)
  const badVoltage = d.voltage.trim() !== '' && parseVoltage(d.voltage) === null
  const portLoad = on.find((l) => l.ref === port)
  return (
    <div style={{ flex: '1 1 0', minWidth: 0, overflowY: 'auto', padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div>
        <div className="mono" style={{ ...oneLine, color: 'var(--text)', fontSize: 13 }} title={s.net}>{s.net}</div>
        <div style={help}>{s.ref_net === null ? 'No ground net was found on its parts: set this rail up by hand with Rail, Add rail… in Analysis setup.' : `Current returns through ${s.ref_net}.`}</div>
        {inProject && <div style={warn}>This rail is already in the project. If you change it here, its source, loads and port are replaced.</div>}
      </div>

      <Step n={1} title="What voltage is it?">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <input aria-label="Rail voltage" aria-invalid={badVoltage || undefined} value={d.voltage} spellCheck={false} style={{ ...input, width: 90 }} onChange={(e) => edit({ voltage: e.target.value })} />
          <span style={{ color: 'var(--muted)' }}>V</span>
          <span style={help}>{badVoltage ? 'must be a positive number' : s.voltage === null ? `${s.voltage_reason}: enter it` : s.voltage_reason}</span>
        </div>
      </Step>

      <Step n={2} title="Where does the power come in?">
        <select className="sel" aria-label="Power source" value={d.source} style={{ width: 340, maxWidth: '100%' }} onChange={(e) => edit({ source: e.target.value })}>
          {!source && <option value="" disabled>Choose a part</option>}
          {s.sources.map((o) => <option key={o.ref} value={o.ref}>{label(o)}</option>)}
        </select>
        <div style={source ? help : warn}>{!source ? s.source_reason : d.source === s.source ? `Suggested: ${s.source_reason}.` : source.reason ? `${source.reason}.` : 'Your choice.'}
          {' '}The source is the regulator output, inductor or connector that feeds this net.</div>
      </Step>

      <Step n={3} title="Which parts draw current, and how much?">
        <div style={help}>
          Use the maximum supply current from each datasheet (0.5, or 500m for 500 mA). For a regulator input:
          output voltage × output current ÷ (input voltage × efficiency). Untick a part to leave it out; every part left out makes the result look better than the real board.
        </div>
        <div role="table" aria-label="Loads" style={{ border: '1px solid var(--line)', borderRadius: 3 }}>
          {loads.map((l) => {
            const text = d.current[l.ref] ?? '', bad = !!d.on[l.ref] && text.trim() !== '' && parseCurrent(text) === null
            return (
              <div key={l.ref} role="row" style={{ display: 'flex', alignItems: 'center', gap: 6, minHeight: 28, padding: '0 8px', borderBottom: '1px solid var(--line-soft)', opacity: d.on[l.ref] ? 1 : 0.6 }}>
                <input type="checkbox" aria-label={`${l.ref} draws current`} checked={!!d.on[l.ref]} onChange={(e) => edit({ on: { ...d.on, [l.ref]: e.target.checked } })} style={{ margin: 0 }} />
                <span title={label(l)} style={{ ...oneLine, flex: '0 0 190px', color: 'var(--text)' }}>{label(l)}</span>
                <span title={l.reason} style={{ ...oneLine, flex: '1 1 0', minWidth: 0, color: 'var(--muted)', fontSize: 11 }}>{l.reason}</span>
                <input aria-label={`${l.ref} current A`} aria-invalid={bad || undefined} value={text} disabled={!d.on[l.ref]} placeholder={d.on[l.ref] ? 'enter' : 'left out'} spellCheck={false}
                  style={{ ...input, width: 80, flex: '0 0 80px', ...(bad ? { borderColor: 'var(--fail)' } : {}) }} onChange={(e) => edit({ current: { ...d.current, [l.ref]: e.target.value } })} />
                <span style={{ color: 'var(--muted)' }}>A</span>
              </div>
            )
          })}
        </div>
        {empty.length > 0 && empty.length < on.length && (
          <button type="button" className="btn" style={{ alignSelf: 'flex-start', height: 22 }}
            onClick={() => edit({ on: { ...d.on, ...Object.fromEntries(empty.map((l) => [l.ref, false])) } })}>
            {`Leave out the ${empty.length} part${empty.length === 1 ? '' : 's'} without a current`}</button>
        )}
        {noReturn.length > 0 && (
          <div style={warn}>{`${noReturn.join(', ')} ${noReturn.length === 1 ? 'has' : 'have'} no pad on ${s.ref_net}, so the drop in the ground return cannot be solved and the rail stays "Not signed off". The drop on the supply copper is still computed.`}</div>
        )}
        {total > 0 && <div style={help}>{`Total ${eng(total, 'A')}. The load step for the impedance target starts at half of it, ${eng(total / 2, 'A')}; you can change it in Analysis setup.`}</div>}
      </Step>

      <Step n={4} title="At which chip should impedance be checked?">
        <select className="sel" aria-label="Impedance port" value={port} disabled={!on.length} style={{ width: 340, maxWidth: '100%' }} onChange={(e) => edit({ port: e.target.value })}>
          {on.map((l) => <option key={l.ref} value={l.ref}>{label(l)}</option>)}
        </select>
        <div style={help}>This is the port: the supply impedance is computed as this part sees it. Choose the chip with the fastest or largest current changes, not the connector or regulator that supplies it.</div>
        {portLoad && !portLoad.on_ref_net && s.ref_net !== null && <div style={warn}>{`${portLoad.ref} has no pad on ${s.ref_net}: its ground connection has to be estimated. Choose a part that has one if you can.`}</div>}
      </Step>
    </div>
  )
}
