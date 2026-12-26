import type { ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { LogLine } from '../engine/types'
import { eng } from '../format'
import { mapLayers } from '../link/kicadItems'
import { dcTags, isStale, pdnTags, railStatus, type Status } from '../nets/status'
import { ZPlot } from '../plots/ZPlot'
import { signoffPdn } from '../store/fullwave'
import { useApp, useAppStore } from '../store/context'
import { PLANE_Z, worstF } from '../store/store'

const body = { padding: '10px 12px', borderBottom: '1px solid var(--line)', whiteSpace: 'normal' } as const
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
  const stale = isStale(dc) || isStale(pdn)

  return (
    <main aria-label="Power check for KiCad" style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--panel)' }}>
      <header style={{ ...body, display: 'flex', alignItems: 'center', gap: 8, background: 'var(--panel-head)' }}>
        <span role="status" aria-label="KiCad link" data-field="kicad" title={s.link.error} style={{ flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: linked ? 'var(--text)' : 'var(--warn)' }}>
          {linkText(s.link.state, s.link.board?.name)}
        </span>
        <button type="button" className="btn" onClick={() => st().setKicadPanel(false)}>Full window</button>
      </header>
      <div style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
        {s.engine === 'stopped' && <div role="alert" style={{ ...body, color: 'var(--fail-text)' }}>The solver stopped. <button type="button" className="btn" onClick={onRestart}>Restart</button></div>}
        {!s.project ? (
          <div style={{ ...body, ...help }}>
            {s.opening ? 'Reading the board…' : linked && s.link.board?.path === null ? 'Save the board in KiCad once, then press the CopperEM button again.'
              : linked && !s.link.board ? 'Open a board in KiCad, then press the CopperEM button again.' : s.link.error ?? s.problem ?? 'Waiting for KiCad…'}
          </div>
        ) : (
          <>
            <section aria-label="Rail" style={body}>
              {set.length > 0 && (
                <div style={{ display: 'flex', gap: 8, marginBottom: 6 }}>
                  <select className="sel" aria-label="Rail to check" value={usable ? s.active : ''} disabled={busy} style={{ flex: '1 1 0', minWidth: 0 }} onChange={(e) => st().setActiveRail(Number(e.target.value))}>
                    {!usable && <option value="" disabled>Choose a rail</option>}
                    {set.map(({ r: x, i }) => <option key={x.net} value={i}>{`${short(x.net)} · ${eng(x.voltage, 'V')}`}</option>)}
                  </select>
                  <button type="button" className="btn" disabled={busy} onClick={() => st().setRailSetupOpen(true)}>Rails…</button>
                </div>
              )}
              {usable && rail
                ? <div style={help}>{`${rail.source.ref} feeds ${rail.sinks.map((k) => `${k.ref} (${eng(k.current_a, 'A')})`).join(', ')}. Copper at ${rail.temp_c ?? 20} °C.`}</div>
                : set.length === 0 && (
                  <>
                    <div style={{ ...help, marginBottom: 8 }}>CopperEM found the supplies on your board. Enter the load currents: the board file does not hold them.</div>
                    <button type="button" className="btn" disabled={busy} style={primary} onClick={() => st().setRailSetupOpen(true)}>Set up rails</button>
                  </>
                )}
              {usable && rail && (
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 6, color: 'var(--muted)' }}>
                  Allowed ripple
                  <input key={`${s.active}:${rail.ripple_pct}`} aria-label="Allowed ripple" defaultValue={rail.ripple_pct ?? 3} disabled={busy} style={{ width: 52, height: 22, padding: '0 6px', font: '11.5px var(--font-mono)' }}
                    onBlur={(e) => {
                      const v = Number(e.target.value)
                      if (Number.isFinite(v) && v > 0 && v <= 100) { if (v !== (rail.ripple_pct ?? 3)) st().updateRail(s.active, { ripple_pct: v }) } else e.target.value = String(rail.ripple_pct ?? 3)
                    }} />
                  %
                </label>
              )}
              {usable && (
                <button type="button" className="btn" disabled={busy || !linked} style={{ ...(busy || !linked ? {} : primary), width: '100%', height: 30, marginTop: 10 }} onClick={() => { void st().runInKicad() }}>
                  {busy ? (s.phase === 'pdn' ? 'Solving impedance…' : s.phase === 'dc' ? 'Solving voltage drop…' : 'Reading the board…') : 'Run on this layout'}
                </button>
              )}
            </section>

            {verdict && (
              <section aria-label="Result" style={body}>
                <div style={{ fontSize: 18, fontWeight: 700, color: stale ? 'var(--warn)' : colour(verdict.status) }}>{stale ? 'Out of date' : verdict.label ?? verdict.status}</div>
                {stale ? <div style={help}>The board or the rail changed since this run. Run again.</div> : verdict.reason && <div style={help}>{verdict.reason}</div>}
                {r && <Row label="Largest drop">{`${eng(r.max_drop_v, 'V')} of ${eng(r.budget_v, 'V')} allowed`}</Row>}
                {r && <Row label="State">{dcTags(dc).join(' · ')}</Row>}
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
                    display: 'block', width: '100%', padding: '7px 12px', border: 0, borderBottom: '1px solid var(--line-soft)', background: 'transparent', textAlign: 'left', whiteSpace: 'normal', cursor: f.items.length ? 'pointer' : 'default',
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
            {s.problem && <div role="alert" style={{ ...body, color: 'var(--fail-text)' }}>{s.problem}</div>}
          </>
        )}
      </div>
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

function Row({ label, children }: { label: string; children: ReactNode }) {
  return children ? <div style={{ display: 'flex', gap: 8, marginTop: 4 }}><span style={{ flex: '0 0 84px', color: 'var(--muted)' }}>{label}</span><span className="mono">{children}</span></div> : null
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
