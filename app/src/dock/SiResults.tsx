import { Fragment, useMemo, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import type { SiCheck } from '../engine/types'
import { liveTag } from '../nets/status'
import { SI_STATUS } from '../panels/SiPanel'
import { useApp, useAppStore } from '../store/context'

const ORDER: SiCheck['status'][] = ['fail', 'held', 'warn', 'pass']
const COLS: [string, number | undefined, boolean?][] = [
  ['Status', 104], ['Signal', undefined], ['Target or group', 176], ['Impedance Ω', 150, true], ['Outside mm', 92, true], ['Delay ps', 76, true], ['Length mm', 86, true],
  ['Skew', 96, true], ['Why', undefined],
]
const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)', textAlign: 'left',
  padding: '5px 10px', borderBottom: '1px solid var(--line)', background: '#1D2025', position: 'sticky', top: 0, zIndex: 1, whiteSpace: 'nowrap',
}
const TD: React.CSSProperties = { padding: '4px 10px', borderBottom: '1px solid var(--line-soft)', color: '#D4D8DE', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
const NUM: React.CSSProperties = { ...TD, textAlign: 'right', fontFamily: 'var(--font-mono)' }
const n = (v: number | null, d: number) => (v === null ? '—' : v.toFixed(d))

const names = (nets: string[]) => nets.join(' / ')

/** Every impedance target member and matching group with its verdict, worst first. A click shows the signal on the board. */
export function SiResults() {
  const store = useAppStore()
  const { run, spec, selected } = useApp(useShallow((s) => ({ run: s.siRun, spec: s.siRun.forSpec, selected: s.selection.nets })))
  const [only, setOnly] = useState<SiCheck['status'] | 'all'>('all')
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const r = run.result
  const checks = useMemo(() => (r ? [...r.checks].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status)) : []), [r])
  const limits = useMemo(() => new Map([
    ...(spec?.targets ?? []).map((t) => [`impedance|${t.label}`, `${t.ohm} Ω ±${t.tol_pct} %`] as const),
    ...(spec?.groups ?? []).map((g) => [`match|${g.name}`, `max ${g.limit} ${g.unit}`] as const),
  ]), [spec])
  const skews = useMemo(() => new Map((spec?.targets ?? []).map((t) => [t.label, t.skew_ps])), [spec])
  if (!r) return <div style={{ padding: '10px 12px', color: 'var(--muted)' }}>No signal integrity results yet · set up the signals, then press Run.</div>
  const tag = liveTag(run)

  const show = (nets: string[], at?: [number, number], layer?: string, net?: string) => {
    const st = store.getState()
    nets.forEach((x, i) => { if (i === 0) st.select('net', x); else if (!store.getState().selection.nets.includes(x)) st.select('net', x, { add: true }) })
    if (at && layer) {
      st.setView({ activeLayer: layer, ...(st.view.visible[layer] === false ? { visible: { ...st.view.visible, [layer]: true } } : {}) })
      st.pickSi(net ?? nets[0], { x: at[0], y: at[1], layer })
      st.requestZoom({ kind: 'center', x: at[0], y: at[1], widthMm: 8 })
    } else { st.pickSi(nets[0]); st.requestZoom({ kind: 'selection' }) }
  }
  const toggle = (k: string) => setOpen((s) => { const x = new Set(s); if (!x.delete(k)) x.add(k); return x })
  const count = (s: SiCheck['status']) => checks.filter((c) => c.status === s).length

  return (
    <>
      <div role="group" aria-label="Show checks" style={{ flex: '0 0 26px', display: 'flex', alignItems: 'center', gap: 4, padding: '0 10px', borderBottom: '1px solid var(--line-soft)' }}>
        {(['all', ...ORDER] as const).map((s) => (
          <button key={s} type="button" className="seg" aria-pressed={only === s} disabled={s !== 'all' && !count(s)} onClick={() => setOnly(s)}>
            {s === 'all' ? `All ${checks.length}` : `${SI_STATUS[s].text} ${count(s)}`}</button>
        ))}
        {tag && <Tag text={tag} />}
      </div>
      <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto' }}>
        <table aria-label="Signal integrity checks" style={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0, tableLayout: 'fixed' }}>
          <colgroup>{COLS.map(([h, w]) => <col key={h} style={w ? { width: w } : undefined} />)}</colgroup>
          <thead><tr>{COLS.map(([h, , right]) => <th key={h} scope="col" style={{ ...TH, ...(right ? { textAlign: 'right' } : {}) }}>{h}</th>)}</tr></thead>
          <tbody>
            {checks.filter((c) => only === 'all' || c.status === only).map((c) => {
              const key = `${c.kind}|${c.label}|${c.nets[0]}`, match = c.kind === 'match', expanded = open.has(key), skew = skews.get(c.label)
              const why = [...c.held, ...c.warnings].join('; ')
              const out = c.out[0]
              return (
                <Fragment key={key}>
                  <tr className="nrow" onClick={() => show(c.nets, out?.at_mm, out?.layer, out?.net)}
                    style={{ cursor: 'pointer', ...(selected.includes(c.nets[0]) && !match ? { background: '#223246' } : {}) }}>
                    <td style={{ ...TD, color: SI_STATUS[c.status].colour, fontWeight: 600 }}>{SI_STATUS[c.status].text}</td>
                    <td style={TD} title={names(c.nets)} className="mono">
                      {match ? (
                        <button type="button" aria-expanded={expanded} onClick={(e) => { e.stopPropagation(); toggle(key) }}
                          style={{ border: 0, padding: 0, background: 'transparent', color: 'var(--accent)', font: 'inherit', cursor: 'pointer' }}>{`${expanded ? '▾' : '▸'} ${c.rows.length} signals`}</button>
                      ) : names(c.nets)}
                    </td>
                    <td style={TD} title={`${c.label} · ${limits.get(`${c.kind}|${c.label}`) ?? ''}`}>{c.label}<span style={{ color: 'var(--muted)' }}>{` · ${limits.get(`${c.kind}|${c.label}`) ?? ''}`}</span></td>
                    <td style={NUM} title="Mean over the length, and the lowest and highest value">
                      {c.z_min === null ? '—' : <>{n(c.z_mean, 1)}<span style={{ color: 'var(--muted)' }}>{` ${n(c.z_min, 0)} to ${n(c.z_max, 0)}`}</span></>}</td>
                    <td style={NUM}>{match ? '' : n(c.out.reduce((a, s) => a + s.length_mm, 0), 2)}</td>
                    <td style={NUM}>{match ? '' : n(c.delay_ps, 1)}</td>
                    <td style={NUM}>{match ? '' : n(c.length_mm, 2)}</td>
                    <td style={NUM}>{match ? (c.spread === null ? '—' : `${c.spread.toFixed(c.unit === 'mm' ? 3 : 2)} ${c.unit}`)
                      : c.skew_ps === null ? '' : `${c.skew_ps.toFixed(2)} ps${skew !== undefined ? ` / ${skew}` : ''}`}</td>
                    <td style={{ ...TD, color: 'var(--text-2)' }} title={why}>{why}</td>
                  </tr>
                  {expanded && c.rows.map((x) => (
                    <tr key={names(x.nets)} className="nrow" style={{ cursor: 'pointer', background: '#181B1F' }} onClick={() => show(x.nets)}>
                      <td style={TD} />
                      <td style={{ ...TD, paddingLeft: 24 }} className="mono" title={names(x.nets)}>{names(x.nets)}</td>
                      <td style={{ ...TD, color: 'var(--muted)' }} className="mono">{x.start && x.end ? `${x.start} → ${x.end}` : 'not reached'}</td>
                      <td style={TD} /><td style={TD} />
                      <td style={NUM}>{n(x.delay_ps, 1)}</td><td style={NUM}>{n(x.length_mm, 3)}</td>
                      <td style={NUM}>{x.off === null ? '—' : `${x.off >= 0 ? '+' : '−'}${Math.abs(x.off).toFixed(c.unit === 'mm' ? 3 : 2)} ${c.unit}`}</td>
                      <td style={TD} />
                    </tr>
                  ))}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}
