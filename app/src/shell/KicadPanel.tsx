import { useEffect, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { LogLine } from '../engine/types'
import { Tag } from '../board/overlays/Tag'
import { eng } from '../format'
import { dcTags, isStale, pdnTags, railStatus, type Status } from '../nets/status'
import { ZPlot } from '../plots/ZPlot'
import { signoffPdn } from '../store/fullwave'
import { useApp, useAppStore } from '../store/context'
import { worstF } from '../store/store'
import { isCurrent } from '../link/kicadItems'
import { Caps } from './KicadCaps'
import { Changes, Fixes } from './KicadFixes'
import { FindingRows, MapPicker } from './KicadMap'
import { KicadSetup } from './KicadSetup'
import { TracePage } from './KicadTrace'
import { TreeResultPage, TreeSetupPage } from './KicadTree'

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
    dc: a.dc, geometry: a.geometry, classes: a.classes, note: a.kicadMap.note, whole: a.kicadWhole, tree: a.project?.tree, engine: a.engine.status,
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
  const stale = (!!r && isStale(dc)) || (!!p && isStale(pdn))
  const tags = [...new Set([...(r ? dcTags(dc) : []), ...(p ? pdnTags(pdn) : [])])]
  // what the budget is held against: with the ground return counted, each load's total
  const drop = r?.load_total_v ? { v: Math.max(...Object.values(r.load_total_v)), total: true } : { v: r?.max_drop_v ?? 0, total: false }
  const peakF = p ? worstF(p) : 0

  const [tab, setTab] = useState<'setup' | 'result' | 'signal'>('setup')
  const signal = tab === 'signal'
  // a click in KiCad calculates a trace only while its page is open
  useEffect(() => { st().setTraceOn(signal); return () => st().setTraceOn(false) }, [signal])
  const [blocked, setBlocked] = useState<string | null>(null)
  const missing = !rail ? null : !(rail.voltage > 0) ? 'Enter the voltage.' : !rail.sinks.length ? 'Add a load and its current.' : null
  const whole = s.whole
  const [treeBlocked, setTreeBlocked] = useState<string | null>(null)
  const why = whole ? treeBlocked : blocked ?? missing
  const ready = whole ? !!s.tree : usable
  const go = !busy && linked && !why
  // rails that return through the same copper lift each other's ground: one solved alone does not see it
  const others = r && !r.tree ? set.filter(({ r: x, i }) => i !== s.active && x.sinks.length > 0 && (x.ref_net ?? 'GND') === (rail?.ref_net ?? 'GND')) : []
  const run = () => { setTab('result'); void st().runInKicad() }
  // a run started from the power tree's window ends here too
  useEffect(() => { if (s.running && !st().traceRun.busy) setTab('result') }, [s.running])
  const tabButton = (id: 'setup' | 'result' | 'signal', text: string, badge?: ReactNode) => (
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
        <>
        <div role="tablist" aria-label="Checks" style={{ display: 'flex', padding: '0 14px', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)' }}>
          {tabButton('setup', 'Setup')}
          {tabButton('signal', 'Signal')}
        </div>
        <div role="tabpanel" id="kicad-page" aria-labelledby={`kicad-tab-${signal ? 'signal' : 'setup'}`} style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
        {signal ? <TracePage busy={busy} linked={linked} /> : <section aria-label="Rail" style={{ ...body, padding: 14 }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Set up the first supply</div>
          <div style={{ ...help, marginBottom: 10 }}>CopperEM found the supplies on your board. Enter the load currents: the board file does not hold them.</div>
          <button type="button" className="btn" disabled={busy} style={{ ...primary, height: 30 }} onClick={() => st().setRailSetupOpen(true)}>Set up rails</button>
        </section>}
        </div>
        </>
      ) : (
        <>
          <div style={{ padding: '10px 14px 0', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)' }}>
            <div hidden={signal} style={{ display: signal ? 'none' : 'flex', gap: 8 }}>
              <select className="sel" aria-label="Rail to check" value={whole ? 'all' : usable ? s.active : ''} disabled={busy} style={{ flex: '1 1 0', minWidth: 0, height: 26 }}
                onChange={(e) => { const all = e.target.value === 'all'; st().setKicadWhole(all); if (!all) st().setActiveRail(Number(e.target.value)) }}>
                <option value="all">All rails on one ground</option>
                {!usable && !whole && <option value="" disabled>Choose a rail</option>}
                {set.map(({ r: x, i }) => <option key={x.net} value={i}>{`${short(x.net)} · ${eng(x.voltage, 'V')}`}</option>)}
              </select>
              <button type="button" className="btn" disabled={busy} title="Add another supply of this board" onClick={() => st().setRailSetupOpen(true)}>Add rail…</button>
            </div>
            <div role="tablist" aria-label="Checks" style={{ display: 'flex', marginTop: signal ? 0 : 6 }}>
              {tabButton('setup', 'Setup')}
              {tabButton('result', 'Result', !whole && verdict && <span aria-hidden="true" style={{ display: 'inline-block', width: 7, height: 7, marginLeft: 7, borderRadius: 4, background: stale ? 'var(--warn)' : colour(verdict.status) }} />)}
              {tabButton('signal', 'Signal')}
            </div>
          </div>
          <div role="tabpanel" id="kicad-page" aria-labelledby={`kicad-tab-${tab}`} style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
            {signal && <TracePage busy={busy} linked={linked} />}
            {/* kept mounted: a value typed wrongly stays, and keeps blocking Run, behind the Result page */}
            {whole && <div hidden={tab !== 'setup'}><TreeSetupPage busy={busy} onBlocked={setTreeBlocked} /></div>}
            {whole && tab === 'result' && <TreeResultPage busy={busy} linked={linked} />}
            {usable && !whole && <div hidden={tab !== 'setup'}><KicadSetup key={`${s.active}|${rail!.net}`} busy={busy} onBlocked={setBlocked} /></div>}
            {!whole && tab === 'result' && (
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

                {others.length > 0 && (
                  <section aria-label="Shared ground" style={{ ...body, ...help, color: 'var(--warn)' }}>
                    {`${others.length} more rail${others.length === 1 ? ' returns' : 's return'} through ${rail?.ref_net ?? 'GND'}. ${others.length === 1 ? 'Its' : 'Their'} current is not in this result, so the real ground drop can be higher.`}
                    <div style={{ marginTop: 6 }}><button type="button" className="btn" onClick={() => { st().setKicadWhole(true); setTab('setup') }}>Check all rails together</button></div>
                  </section>
                )}
                {r && <MapPicker busy={busy} linked={linked} stale={stale} />}
                {s.note && <div role="alert" style={{ ...body, color: 'var(--warn)' }}>{s.note}</div>}

                {r && rail && <Changes of={rail.net} stale={stale} />}
                <FindingRows findings={findings} linked={linked} />
                {findings.some(isCurrent) && <Fixes busy={busy} linked={linked} />}

                {p && (
                  <section aria-label="Impedance">
                    <div className="ph">Impedance over frequency</div>
                    <div style={{ height: 260, display: 'flex', flexDirection: 'column', position: 'relative' }}><ZPlot result={p} tags={pdnTags(pdn)} /></div>
                  </section>
                )}
                {p && <Caps busy={busy} linked={linked} />}
              </>
            )}
          </div>
          {!signal && <footer style={{ padding: '10px 14px 12px', borderTop: '1px solid var(--line)', background: 'var(--panel-head)' }}>
            {s.problem && !busy && <div role="alert" style={{ ...help, color: 'var(--fail-text)', marginBottom: 8 }}>{s.problem}</div>}
            {why && ready && <div role="status" aria-label="Before you can run" style={{ ...help, color: 'var(--warn)', marginBottom: 8 }}>{why}</div>}
            <button type="button" className="btn" disabled={!go || !ready} style={{ ...(go && ready ? primary : {}), width: '100%', height: 32, fontWeight: 600 }} onClick={run}>
              {busy ? (s.phase === 'pdn' ? 'Solving impedance…' : s.phase === 'dc' ? 'Solving voltage drop…' : 'Reading the board…') : 'Run on this layout'}
            </button>
          </footer>}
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
