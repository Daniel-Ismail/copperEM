import { useMemo, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Pending, Tag } from '../board/overlays/Tag'
import type { Finding } from '../engine/types'
import { eng } from '../format'
import { dcTags, liveTag, pdnTags, pdnUnconfirmed } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import { signoffPdn } from '../store/fullwave'
import { findingPlace, signoffPort } from './findingPlace'
import { siFindings } from '../store/si'
import { RefillButton } from './RefillButton'
import type { AppState } from '../store/store'

const SEV_ORDER: Finding['severity'][] = ['fail', 'warn', 'info']
const PILL: Record<Finding['severity'], { text: string; bg: string; fg: string }> = {
  fail: { text: 'FAIL', bg: 'var(--fail)', fg: '#1A0A08' },
  warn: { text: 'WARN', bg: 'var(--warn)', fg: '#1A1306' },
  info: { text: 'INFO', bg: '#3A5F85', fg: '#EAF4FF' },
}
const VALUE_COLOUR: Record<Finding['severity'], string> = { fail: 'var(--fail-text)', warn: 'var(--warn)', info: '#D4D8DE' }
// Fixed columns hold numbers, tags and the action; the Finding column takes the rest (R34: sized for 1600 x 900).
const COLS: [string, number | undefined][] = [['Sev', 58], ['Rule', 100], ['Finding', undefined], ['Location', 112], ['Value', 132], ['Limit', 84], ['', 132]]
const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)', textAlign: 'left',
  padding: '6px 10px', borderBottom: '1px solid var(--line)', background: '#1D2025', position: 'sticky', top: 0, zIndex: 1, whiteSpace: 'nowrap',
}
const TD: React.CSSProperties = { padding: '7px 10px', borderBottom: '1px solid var(--line-soft)', verticalAlign: 'top', color: '#D4D8DE', whiteSpace: 'normal' }

interface Row { f: Finding; tags: string[]; pending: boolean }

function rowsOf(dc: AppState['dc'], pdn: AppState['pdn']): Row[] {
  const out: Row[] = []
  const d = dc.result, p = pdn.result
  if (d) {
    const tags = dcTags(dc)
    for (const f of d.findings) out.push({ f, tags, pending: false })
  }
  if (p) {
    const tags = pdnTags(pdn)
    const pending = pdnUnconfirmed(p)
    // a MODEL-UNCONFIRMED finding is itself about the confirmation
    for (const f of p.findings) out.push({ f, tags, pending: pending && f.rule !== 'MODEL-UNCONFIRMED' })
  }
  return out.sort((a, b) => SEV_ORDER.indexOf(a.f.severity) - SEV_ORDER.indexOf(b.f.severity)) // stable: DC before PDN
}

/** Where a finding sits: its layer and position, else its frequency. */
function location(f: Finding): string | null {
  if (f.at_mm) {
    const xy = `(${f.at_mm[0].toFixed(1)}, ${f.at_mm[1].toFixed(1)})`
    return f.layer ? `${f.layer} · ${xy}` : xy
  }
  return f.f_hz !== null ? eng(f.f_hz, 'Hz') : null
}

export function findingCount(s: Pick<AppState, 'dc' | 'pdn' | 'fullwave' | 'tab' | 'siRun'>): number {
  if (s.tab === 'si') return siFindings(s).length
  return (s.dc.result?.findings.length ?? 0) + (signoffPdn(s).result?.findings.length ?? 0)
}

/** The Findings dock tab: every DC and PDN finding (on the Signal integrity tab, that result's) with why, fix and provenance; a click shows it on the board, whatever its kind. */
export function Findings() {
  const store = useAppStore()
  const { dc, pdn } = useApp(useShallow((s) => ({ dc: s.dc, pdn: signoffPdn(s) }))) // a full-wave check applied signs off
  const { board, geometry } = useApp(useShallow((s) => ({ board: s.project?.board, geometry: s.geometry })))
  const linked = useApp((s) => s.link.state === 'linked')
  const { si, run } = useApp(useShallow((s) => ({ si: s.tab === 'si', run: s.siRun })))
  const rows = useMemo(() => (si ? (run.result?.findings ?? []).map((f): Row => ({ f, tags: [liveTag(run)].filter(Boolean) as string[], pending: false }))
    .sort((a, b) => SEV_ORDER.indexOf(a.f.severity) - SEV_ORDER.indexOf(b.f.severity)) : rowsOf(dc, pdn)), [dc, pdn, si, run])
  const places = useMemo(() => {
    const port = signoffPort(pdn.forRail)
    return new Map(rows.map(({ f }) => [f.id, findingPlace(f, board, geometry, port)]))
  }, [rows, board, geometry, pdn.forRail])
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())

  /** Selects the finding's net and parts on the board, rings its point and frames it with the board around it. */
  const showOnBoard = (f: Finding) => {
    const at = places.get(f.id)
    if (!at) return
    const { view, setView, requestZoom, pickSi } = store.getState()
    // parts are best seen on their own side, but a heatmap on screen stays
    const active = at.layer ?? (view.overlay === 'none' ? at.sides[0] : undefined)
    const hidden = [...(at.layer ? [at.layer] : []), ...at.sides].filter((l) => view.visible[l] === false)
    setView({
      ...(active ? { activeLayer: active } : {}),
      ...(hidden.length ? { visible: { ...view.visible, ...Object.fromEntries(hidden.map((l) => [l, true])) } } : {}),
    })
    store.setState((s) => ({ selection: { nets: at.nets, parts: at.parts, zones: [], vias: [], isolate: s.selection.isolate, mark: at.mark } }))
    // on the Signal integrity tab the trace is picked too, as a click on it does
    if (si && f.net && f.at_mm) pickSi(f.net, { x: f.at_mm[0], y: f.at_mm[1], layer: f.layer ?? undefined })
    requestZoom(at.box ? { kind: 'box', box: at.box } : { kind: 'selection' })
  }
  const showOnPlot = (f: Finding) => {
    if (f.f_hz === null) return
    store.getState().setTab('pdn')
    store.getState().setCursorF(f.f_hz)
  }
  const toggle = (id: string) => setOpen((s) => { const n = new Set(s); if (!n.delete(id)) n.add(id); return n })

  if (!rows.length) {
    const text = si ? (run.result ? 'No findings for the result on screen.' : 'No findings yet · run signal integrity to compute them.') : dc.result || pdn.result ? 'No findings for the results on screen.' : 'No findings yet · run DC or PDN to compute them.'
    return <div style={{ padding: '10px 12px', color: 'var(--muted)' }}>{text}</div>
  }
  return (
    <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto' }}>
      <table aria-label="Findings" style={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0, tableLayout: 'fixed' }}>
        <colgroup>{COLS.map(([h, w], i) => <col key={i} style={w ? { width: w } : undefined} data-col={h} />)}</colgroup>
        <thead><tr>{COLS.map(([h], i) => <th key={i} scope="col" style={TH}>{h}</th>)}</tr></thead>
        <tbody>
          {rows.map(({ f, tags, pending }) => {
            const onBoard = !!places.get(f.id)
            const expanded = open.has(f.id)
            const pill = PILL[f.severity]
            return (
              <tr key={f.id} data-finding={f.id} className="nrow" onClick={onBoard ? () => showOnBoard(f) : undefined}
                style={{ cursor: onBoard ? 'pointer' : 'default' }}>
                <td style={TD}>
                  <span style={{ font: '600 10.5px var(--font-ui)', color: pill.fg, background: pill.bg, padding: '1px 6px', borderRadius: 2 }}>{pill.text}</span>
                </td>
                <td style={TD}>
                  <div className="mono" style={{ color: '#9AA2AD' }}>{f.id}</div>
                  <div style={{ color: 'var(--muted)', fontSize: 10.5, marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={f.rule}>{f.rule}</div>
                </td>
                <td style={TD}>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }}>
                    <span style={{ color: '#EEF1F4', fontWeight: 500 }}>{f.title}</span>
                    <span title={expanded ? undefined : f.why} style={{
                      color: '#9AA2AD', lineHeight: 1.45,
                      ...(expanded ? {} : { display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }),
                    }}>{f.why}</span>
                    <div>
                      <button type="button" aria-expanded={expanded} onClick={(e) => { e.stopPropagation(); toggle(f.id) }}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 4, border: 0, padding: 0, background: 'transparent', color: 'var(--accent)', font: '500 11px var(--font-ui)', cursor: 'pointer' }}>
                        <svg width="9" height="9" viewBox="0 0 10 10" aria-hidden="true">
                          <path d={expanded ? 'M2 3.5 L5 6.5 L8 3.5' : 'M3.5 2 L6.5 5 L3.5 8'} fill="none" stroke="currentColor" strokeWidth="1.6" />
                        </svg>
                        Fix
                      </button>
                    </div>
                    {f.rule === 'SI-PLANE' && f.net && f.layer && f.at_mm && <AcceptBreak net={f.net} layer={f.layer} at={f.at_mm} />}
                    {f.rule === 'ZONE-FILL' && <div><RefillButton /></div>}
                    {expanded && <div style={{ color: '#D4D8DE', lineHeight: 1.45, borderLeft: '2px solid #2F4A66', paddingLeft: 8, cursor: 'text', userSelect: 'text' }}
                      onClick={(e) => e.stopPropagation()}>{f.fix}</div>}
                  </div>
                </td>
                <td className="mono" style={TD}>{location(f) ?? <span style={{ color: '#6A717B' }}>—</span>}</td>
                <td style={TD}>
                  <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', rowGap: 3 }}>
                    <span className="mono" style={{ color: VALUE_COLOUR[f.severity], marginRight: tags.length || pending ? 0 : undefined, flexShrink: 0, maxWidth: '100%' }}>{f.value}</span>
                    {tags.map((t) => <Tag key={t} text={t} />)}
                    {pending && <Pending />}
                  </div>
                </td>
                <td className="mono" style={TD}>{f.limit}</td>
                <td style={{ ...TD, paddingTop: 4 }}>
                  <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
                  {onBoard && (
                    <button type="button" className="btn" aria-label={`Show ${f.id} on the board`} style={{ height: 22, padding: '0 8px' }}
                      onClick={(e) => { e.stopPropagation(); showOnBoard(f) }}>Show on board</button>
                  )}
                  {f.f_hz !== null && (
                    <button type="button" className="btn" aria-label={`Show ${f.id} on the Z(f) plot`} style={{ height: 22, padding: '0 8px' }}
                      onClick={(e) => { e.stopPropagation(); showOnPlot(f) }}>Z(f) plot</button>
                  )}
                  {f.items.length > 0 && (
                    <button type="button" className="btn" disabled={!linked} aria-label={`Select ${f.id} in KiCad`} style={{ height: 22, padding: '0 8px' }}
                      title={linked ? 'Select these items in KiCad and frame them' : 'Needs the KiCad link'}
                      onClick={(e) => { e.stopPropagation(); void store.getState().selectInKicad(f.items) }}>Select in KiCad</button>
                  )}
                  </div>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** Accepts a broken plane with a reason, which the project and the report keep. */
function AcceptBreak({ net, layer, at }: { net: string; layer: string; at: [number, number] }) {
  const store = useAppStore()
  const running = useApp((s) => s.running !== null)
  const [reason, setReason] = useState<string | null>(null)
  const save = () => { if (reason?.trim()) void store.getState().acceptBreak(net, layer, at, reason) }
  if (reason === null) {
    return <div><button type="button" className="btn" style={{ height: 22, padding: '0 8px' }} disabled={running}
      onClick={(e) => { e.stopPropagation(); setReason('') }}>Accept with a reason…</button></div>
  }
  return (
    <div style={{ display: 'flex', gap: 6 }} onClick={(e) => e.stopPropagation()}>
      <input autoFocus aria-label={`Reason to accept the broken plane under ${net}`} value={reason} placeholder="Why is this gap harmless?" style={{ flex: '1 1 0', minWidth: 0, height: 22, padding: '0 6px' }}
        onChange={(e) => setReason(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') save(); if (e.key === 'Escape') setReason(null) }} />
      <button type="button" className="btn" style={{ height: 22, padding: '0 8px' }} disabled={running || !reason.trim()} onClick={save}>Accept</button>
      <button type="button" className="btn" style={{ height: 22, padding: '0 8px' }} onClick={() => setReason(null)}>Cancel</button>
    </div>
  )
}
