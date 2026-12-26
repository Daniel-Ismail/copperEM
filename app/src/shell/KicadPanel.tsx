import { useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { LogLine } from '../engine/types'
import { Tag } from '../board/overlays/Tag'
import { eng } from '../format'
import { mapLayers } from '../link/kicadItems'
import { dcTags, isStale, pdnTags, railStatus, type Status } from '../nets/status'
import { ZPlot } from '../plots/ZPlot'
import { signoffPdn } from '../store/fullwave'
import { useApp, useAppStore } from '../store/context'
import { PLANE_Z, worstF } from '../store/store'
import { KicadSetup } from './KicadSetup'

const body = { padding: '10px 14px', borderBottom: '1px solid var(--line)', whiteSpace: 'normal' } as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px' } as const
const primary = { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } as const
const colour = (s: Status) => (s === 'Fail' ? 'var(--fail-text)' : s === 'Pass' ? 'var(--ok)' : 'var(--warn)')
const short = (net: string) => net.split('/').pop() || net

/**
 * The small window KiCad's button opens beside the layout: the rail, Run, the verdict, which layer's voltage-drop map is on
 * the layout, the findings and |Z|. The same store and the same rules as the workbench (`Full window` shows it).
 */
export function KicadPanel({ onRestart }: { onRestart: () => void }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({
    link: a.link, project: a.project, rails: a.project?.rails, active: a.activeRail, cursorF: a.cursorF, running: a.running, phase: a.phase, opening: a.opening,
    dc: a.dc, geometry: a.geometry, classes: a.classes, map: a.kicadMap, engine: a.engine.status,
    problem: lastProblem(a.log),
  })))
  const pdn = useApp(signoffPdn)
  const st = () => store.getState()
  const set = (s.rails ?? []).map((r, i) => ({ r, i })).filter(({ r }) => r.net && r.source.ref)
  const rail = s.rails?.[s.active]
  const usable = set.some(({ i }) => i === s.active)
  const linked = s.link.state === 'linked'
  const busy = s.running !== null || s.opening
  const dc = s.dc.forGeometry === s.geometry ? s.dc : { stale: false }
  const r = dc.result, p = pdn.forGeometry === s.geometry ? pdn.result : undefined
  const verdict = r || p ? railStatus(s.classes.find((c) => c.net === rail?.net), dc, p ? pdn : { stale: false }) : null
  const findings = [...(r?.findings ?? []), ...(p?.findings ?? [])].filter((f) => f.severity !== 'info')
  const layers = r ? mapLayers(r) : []
  const stale = (!!r && isStale(dc)) || (!!p && isStale(pdn))
  const tags = [...new Set([...(r ? dcTags(dc) : []), ...(p ? pdnTags(pdn) : [])])]
  // what the budget is held against: with the ground return counted, each load's total
  const drop = r?.load_total_v ? { v: Math.max(...Object.values(r.load_total_v)), total: true } : { v: r?.max_drop_v ?? 0, total: false }
  const peakF = p ? worstF(p) : 0

  const [tab, setTab] = useState<'setup' | 'result'>('setup')
  const [blocked, setBlocked] = useState<string | null>(null)
  const missing = !rail ? null : !(rail.voltage > 0) ? 'Enter the voltage.' : !rail.sinks.length ? 'Add a load and its current.' : null
  const why = blocked ?? missing
  const go = !busy && linked && !why
  const run = () => { setTab('result'); void st().runInKicad() }
  const tabButton = (id: 'setup' | 'result', text: string, badge?: ReactNode) => (
    <button type="button" role="tab" id={`kicad-tab-${id}`} aria-controls="kicad-page" aria-selected={tab === id} onClick={() => setTab(id)} style={{
      flex: '1 1 0', height: 32, border: 0, borderBottom: `2px solid ${tab === id ? 'var(--accent)' : 'transparent'}`, background: 'transparent', cursor: 'pointer',
      color: tab === id ? 'var(--text)' : 'var(--muted)', fontWeight: 600,
    }}>{text}{badge}</button>
  )

  return (
    <main aria-label="Power check for KiCad" style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--panel)' }}>
      <header style={{ ...body, display: 'flex', alignItems: 'center', gap: 8, background: 'var(--panel-head)' }}>
        <span aria-hidden="true" style={{ flex: '0 0 7px', height: 7, borderRadius: 4, background: linked ? 'var(--ok)' : 'var(--warn)' }} />
        <span role="status" aria-label="KiCad link" data-field="kicad" title={s.link.error} style={{ flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: linked ? 'var(--text)' : 'var(--warn)' }}>
          {linkText(s.link.state, s.link.board?.name)}
        </span>
        <button type="button" className="btn" onClick={() => st().setKicadPanel(false)}>Full window</button>
      </header>
      {s.engine === 'stopped' && <div role="alert" style={{ ...body, color: 'var(--fail-text)' }}>The solver stopped. <button type="button" className="btn" onClick={onRestart}>Restart</button></div>}
      {!s.project ? (
        <div style={{ ...body, ...help }}>
          {s.opening ? 'Reading the board…' : linked && s.link.board?.path === null ? 'Save the board in KiCad once, then press the CopperEM button again.'
            : linked && !s.link.board ? 'Open a board in KiCad, then press the CopperEM button again.' : s.link.error ?? s.problem ?? 'Waiting for KiCad…'}
        </div>
      ) : !set.length ? (
        <section aria-label="Rail" style={{ ...body, padding: 14 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Set up the first supply</div>
          <div style={{ ...help, marginBottom: 10 }}>CopperEM found the supplies on your board. Enter the load currents: the board file does not hold them.</div>
          <button type="button" className="btn" disabled={busy} style={{ ...primary, height: 30 }} onClick={() => st().setRailSetupOpen(true)}>Set up rails</button>
        </section>
      ) : (
        <>
          <div style={{ padding: '10px 14px 0', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)' }}>
            <div style={{ display: 'flex', gap: 8 }}>
              <select className="sel" aria-label="Rail to check" value={usable ? s.active : ''} disabled={busy} style={{ flex: '1 1 0', minWidth: 0, height: 26 }} onChange={(e) => st().setActiveRail(Number(e.target.value))}>
                {!usable && <option value="" disabled>Choose a rail</option>}
                {set.map(({ r: x, i }) => <option key={x.net} value={i}>{`${short(x.net)} · ${eng(x.voltage, 'V')}`}</option>)}
              </select>
              <button type="button" className="btn" disabled={busy} title="Add another supply of this board" onClick={() => st().setRailSetupOpen(true)}>Add rail…</button>
            </div>
            <div role="tablist" aria-label="Power check" style={{ display: 'flex', marginTop: 6 }}>
              {tabButton('setup', 'Setup')}
              {tabButton('result', 'Result', verdict && <span aria-hidden="true" style={{ display: 'inline-block', width: 7, height: 7, marginLeft: 7, borderRadius: 4, background: stale ? 'var(--warn)' : colour(verdict.status) }} />)}
            </div>
          </div>
          <div role="tabpanel" id="kicad-page" aria-labelledby={`kicad-tab-${tab}`} style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
            {/* kept mounted: a value typed wrongly stays, and keeps blocking Run, behind the Result page */}
            {usable && <div hidden={tab !== 'setup'}><KicadSetup key={`${s.active}|${rail!.net}`} busy={busy} onBlocked={setBlocked} /></div>}
            {tab === 'result' && (
              <>
                {!verdict && <div style={{ ...body, ...help, border: 0 }}>{busy ? 'The result appears here.' : 'Not run yet. Press Run: the result appears here and its map on the layout.'}</div>}
                {verdict && (
                  <section aria-label="Result" style={{ ...body, borderLeft: `3px solid ${stale ? 'var(--warn)' : colour(verdict.status)}` }}>
                    <div style={{ display: 'flex', alignItems: 'center' }}>
                      <span style={{ fontSize: 18, fontWeight: 700, color: stale ? 'var(--warn)' : colour(verdict.status) }}>{stale ? 'Out of date' : verdict.label ?? verdict.status}</span>
                      <span style={{ marginLeft: 'auto' }}>{tags.map((t) => <Tag key={t} text={t} />)}</span>
                    </div>
                    {stale ? <div style={help}>The board or the setup changed since this run. Run again.</div> : verdict.reason && <div style={help}>{verdict.reason}</div>}
                    {r?.budget_mode === 'rail+return' && !r.load_total_v && !verdict.reason?.includes('GND return not solved') && (
                      <div style={{ ...help, color: 'var(--warn)' }}>{`The ground return is not in this drop: ${r.return_error ?? 'it was not solved'}.`}</div>
                    )}
                    <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
                      {r && <Meter title={drop.total ? 'Voltage drop with ground' : 'Voltage drop, supply only'} value={drop.v} limit={r.budget_v} unit="V" stale={stale} />}
                      {p && <Meter title={`Impedance at ${eng(peakF, 'Hz')}`} value={p.z[p.f.indexOf(peakF)]} limit={p.z_target} unit="Ω" stale={stale} />}
                    </div>
                  </section>
                )}

                {r && (
                  <section aria-label="Map on the layout" style={body}>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <select className="sel" aria-label="Layer of the map" value={s.map.layer ?? ''} disabled={busy || !linked || stale} style={{ flex: '1 1 0', minWidth: 0 }} onChange={(e) => { void st().showKicadMap(e.target.value) }}>
                        {s.map.layer === null && <option value="" disabled>Show the map of…</option>}
                        {layers.map((l) => <option key={l} value={l}>{`Voltage drop on ${l}`}</option>)}
                        {p && <option value={PLANE_Z}>{`Plane impedance at ${eng(s.cursorF ?? worstF(p), 'Hz')}`}</option>}
                      </select>
                      <button type="button" className="btn" disabled={busy || !linked} onClick={() => { void st().clearKicadMap() }}>Clear</button>
                    </div>
                    {s.map.layer !== null && s.map.top !== undefined && <Scale top={eng(s.map.top, s.map.layer === PLANE_Z ? 'Ω' : 'V')} />}
                    {s.map.layer !== null && <div style={help}>The copper layers are hidden while the map is shown. {`Clear brings them back. ${s.map.layer === PLANE_Z ? 'The ring marks the port. Move the cursor on the curve below to choose the frequency.' : 'Rings mark the findings.'}`}</div>}
                  </section>
                )}
                {s.map.note && <div role="alert" style={{ ...body, color: 'var(--warn)' }}>{s.map.note}</div>}

                {findings.length > 0 && (
                  <section aria-label="Findings">
                    <div className="ph">Findings</div>
                    {findings.map((f) => (
                      <button key={f.id} type="button" disabled={!linked || !f.items.length} title={f.fix} onClick={() => { void st().selectInKicad(f.items) }} style={{
                        display: 'block', width: '100%', padding: '7px 14px', border: 0, borderBottom: '1px solid var(--line-soft)', background: 'transparent', textAlign: 'left', whiteSpace: 'normal', cursor: f.items.length ? 'pointer' : 'default',
                      }}>
                        <div style={{ color: f.severity === 'fail' ? 'var(--fail-text)' : 'var(--warn)' }}>{f.title}</div>
                        <div style={help}>{f.fix}</div>
                      </button>
                    ))}
                  </section>
                )}

                {p && (
                  <section aria-label="Impedance">
                    <div className="ph">Impedance over frequency</div>
                    <div style={{ height: 260, display: 'flex', flexDirection: 'column', position: 'relative' }}><ZPlot result={p} tags={pdnTags(pdn)} /></div>
                  </section>
                )}
              </>
            )}
          </div>
          <footer style={{ padding: '10px 14px 12px', borderTop: '1px solid var(--line)', background: 'var(--panel-head)' }}>
            {s.problem && !busy && <div role="alert" style={{ ...help, color: 'var(--fail-text)', marginBottom: 8 }}>{s.problem}</div>}
            {why && usable && <div role="status" aria-label="Before you can run" style={{ ...help, color: 'var(--warn)', marginBottom: 8 }}>{why}</div>}
            <button type="button" className="btn" disabled={!go || !usable} style={{ ...(go && usable ? primary : {}), width: '100%', height: 32, fontWeight: 600 }} onClick={run}>
              {busy ? (s.phase === 'pdn' ? 'Solving impedance…' : s.phase === 'dc' ? 'Solving voltage drop…' : 'Reading the board…') : 'Run on this layout'}
            </button>
          </footer>
        </>
      )}
    </main>
  )
}

/** The last error since the last solve began: an older one is not about what is shown. */
function lastProblem(log: readonly LogLine[]): string | undefined {
  for (let i = log.length - 1; i >= 0; i--) {
    if (log[i].level === 'error') return log[i].text
    if (log[i].text.startsWith('Solving live board')) return undefined
  }
  return undefined
}

function linkText(state: string, board: string | undefined): string {
  if (state === 'linked') return `KiCad: ${board || 'unsaved board'}`
  if (state === 'other-board') return 'KiCad shows another board: press the CopperEM button there'
  if (state === 'connecting') return 'Connecting to KiCad…'
  if (state === 'unsupported') return 'KiCad 10 or later is needed'
  return state === 'lost' ? 'KiCad is not answering' : 'Not linked: press the CopperEM button in KiCad'
}

/** A solved value against its limit. The bar is full at the limit. */
function Meter({ title, value, limit, unit, stale }: { title: string; value: number; limit: number; unit: string; stale: boolean }) {
  const over = value > limit, c = stale ? 'var(--muted)' : over ? 'var(--fail-text)' : 'var(--ok)'
  return (
    <div role="group" aria-label={title} style={{ flex: '1 1 0', minWidth: 0, padding: '7px 10px 9px', border: '1px solid var(--line)', borderRadius: 3, background: 'var(--bg)' }}>
      <div style={{ color: 'var(--muted)', fontSize: 10.5, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</div>
      <div className="mono" style={{ fontSize: 15, lineHeight: '22px', color: stale ? 'var(--muted)' : 'var(--text)' }}>{eng(value, unit)}</div>
      <div style={{ height: 3, margin: '3px 0 5px', borderRadius: 2, background: 'var(--line)' }}><div style={{ height: 3, borderRadius: 2, width: `${Math.min(100, (100 * value) / limit)}%`, background: c }} /></div>
      <div className="mono" style={{ color: c, fontSize: 10.5, whiteSpace: 'nowrap' }}>{`${over ? 'over' : 'within'} ${eng(limit, unit)}`}</div>
    </div>
  )
}

/** The map's colour scale: Turbo, as the link draws it. */
function Scale({ top }: { top: string }) {
  return (
    <div role="img" aria-label={`Colour scale from 0 to ${top}`} style={{ margin: '8px 0 4px' }}>
      <div style={{ height: 8, borderRadius: 2, background: 'linear-gradient(90deg, #23171b, #4076f5, #26d0cd, #5ffc73, #d1e834, #ff9b21, #d83706, #900c00)' }} />
      <div className="mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, color: 'var(--muted)' }}><span>0</span><span>{top}</span></div>
    </div>
  )
}
