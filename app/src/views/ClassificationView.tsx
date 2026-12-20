import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Pending, Tag } from '../board/overlays/Tag'
import type { ClassifiedNet, NetClass, Rail } from '../engine/types'
import { eng } from '../format'
import { buildRules, sourceCounts } from '../nets/rules'
import { compactTags, dcTags, netStatus, pdnTags, pdnUnconfirmed, worstStatus, type Status, type StatusResult } from '../nets/status'
import type { Bus } from '../nets/buses'
import { useApp, useAppStore } from '../store/context'
import { signoffPdn } from '../store/fullwave'
import type { DcState, PdnState } from '../store/store'
import { CLASS_COLOURS, CLASS_LABELS } from '../theme/classes'
import { useWindowedRows } from '../ui/useWindowedRows'

const ROW_H = 24
const OVERSCAN = 10
const CLASS_ORDER: NetClass[] = ['power', 'switching', 'high_speed', 'rf', 'analog', 'low_speed']
// R34: the Status and action columns are fixed at the right edge, so the verdict and the row actions are always on screen.
// The Spec and Worst columns are sized from the rendered content (measured, see `useColumns`): the Worst column never
// shrinks below its provenance, so the numbers beside them ellipsise first, then the net name. R37: when every tag in full
// does not fit the list, the tags collapse into one compact pill (`STALE +2`, tooltip and aria-label list them all).
const CELL_PAD = 20
const NET_MIN = 70
const CLASS_PX = 122
const SPEC_MIN = 50
const TEXT_MIN = 24 // a number keeps at least this much (an ellipsis and a digit or two) before its tags
const STATUS_PX = 108
const STATUS_LABEL_PX = 124 // `Pass · 12 warnings` (R65) is 103 px in Inter 600 11.5 px; the column widens only while one shows
const ACTIONS_PX = 140
const specMin = (spec: Measured) => Math.min(SPEC_MIN, Math.ceil(spec.natural))
const columns = (spec: Measured, worst: Measured, statusPx = STATUS_PX) =>
  `minmax(${NET_MIN}px,1fr) ${CLASS_PX}px minmax(${specMin(spec)}px,${Math.ceil(spec.natural)}px) minmax(${Math.ceil(worst.min)}px,${Math.ceil(worst.natural)}px) ${statusPx}px ${ACTIONS_PX}px`
const NO_CLASS = '#4A5059'
const STATUS_STYLE: Record<Status, { color: string; weight: number }> = {
  Fail: { color: '#FF8F87', weight: 600 },
  'Not signed off': { color: '#E3B341', weight: 600 },
  'Review class': { color: '#E3B341', weight: 600 },
  'Not run': { color: '#8A929C', weight: 400 },
  'Confirm IBIS': { color: '#E3B341', weight: 600 },
  Planned: { color: '#8A929C', weight: 400 },
  Pass: { color: '#7EC88A', weight: 600 },
}
const CELL: React.CSSProperties = { minWidth: 0, padding: '0 10px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)', textAlign: 'left',
  padding: '0 10px', height: 24, boxSizing: 'border-box', borderBottom: '1px solid var(--line)', background: '#1D2025', whiteSpace: 'nowrap',
}
const DASH = <span style={{ color: '#6A717B' }}>—</span>

type Row =
  | { kind: 'bus'; bus: Bus; open: boolean }
  | { kind: 'net'; net: string; member: boolean }

interface Computed { cls: NetClass | 'mixed'; status: StatusResult; confirmed: boolean; unconfirmedNets: string[] }

const matches = (name: string, q: string) => name.toLowerCase().includes(q)
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** Worst |Z| over the band up to f_max, with its ratio to the target. */
function worstZ(pdn: PdnState): { z: number; ratio: number } | null {
  const r = pdn.result
  if (!r) return null
  let z = 0
  r.f.forEach((f, i) => { if (f <= r.f_max && r.z[i] > z) z = r.z[i] })
  return z > 0 ? { z, ratio: r.z_target > 0 ? z / r.z_target : NaN } : null
}

function specText(rail: Rail | undefined, pdn: PdnState): string {
  if (!rail) return ''
  const budget = rail.budget_pct !== undefined ? (rail.voltage * rail.budget_pct) / 100 : undefined
  return [budget !== undefined ? `±${eng(budget, 'V')}` : null, pdn.result ? `Z ≤ ${eng(pdn.result.z_target, 'Ω')}` : null].filter(Boolean).join(' · ')
}

/**
 * The rail's worst results: `IR …` and `Z … (n×)` (n times the target in the Spec cell beside it; the tooltip says so), the
 * tags both share (shown once, first) and each one's own.
 */
interface Worst { ir?: string; z?: string; title: string; shared: string[]; dcOnly: string[]; pdnOnly: string[]; pending: boolean; all: string[] }
const PENDING = 'pending confirmation'

function worstOf(dc: DcState, pdn: PdnState): Worst | null {
  const d = dc.result, z = worstZ(pdn), p = pdn.result
  if (!d && !z) return null
  const dcT = dcTags(dc), pdnT = z ? pdnTags(pdn) : []
  const shared = d && z ? dcT.filter((t) => pdnT.includes(t)) : []
  const dcOnly = dcT.filter((t) => !shared.includes(t)), pdnOnly = pdnT.filter((t) => !shared.includes(t))
  const pending = !!(z && p && pdnUnconfirmed(p))
  return {
    ir: d ? `IR ${eng(d.max_drop_v, 'V')}` : undefined,
    z: z ? `Z ${eng(z.z, 'Ω')} (${Number(z.ratio.toPrecision(2))}×)` : undefined,
    title: [d && `max IR drop ${eng(d.max_drop_v, 'V')}`, z && p && `worst |Z| up to f_max ${eng(z.z, 'Ω')} = ${Number(z.ratio.toPrecision(2))}× the ${eng(p.z_target, 'Ω')} target`].filter(Boolean).join('; '),
    shared, dcOnly, pdnOnly, pending, all: [...shared, ...dcOnly, ...pdnOnly, ...(pending ? [PENDING] : [])],
  }
}

const SHRINK: React.CSSProperties = { flex: '0 1 auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }
const KEEP: React.CSSProperties = { flex: '0 0 auto' }

/**
 * The Worst result cell. `compact` collapses every tag into one pill (R37). `tagsOnly` renders just the provenance (for
 * measuring the least width the cell needs).
 */
function WorstCell({ w, compact = false, tagsOnly = false }: { w: Worst | null; compact?: boolean; tagsOnly?: boolean }) {
  if (!w) return DASH
  const text = (s: string, ml: number) => (tagsOnly ? <span style={{ ...KEEP, width: ml }} /> : <span style={{ ...SHRINK, marginLeft: ml }}>{s}</span>)
  const pill = compact && w.all.length > 0
  const tags = (list: string[]) => (pill ? null : list.map((t) => <Tag key={t} text={t} />))
  return (
    <span className="mono" title={w.title} style={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
      {pill && <Tag text={compactTags(w.all)} title={w.all.join(', ')} ariaLabel={w.all.join(', ')} />}
      {tags(w.shared)}
      {w.ir && text(w.ir, w.shared.length || pill ? 6 : 0)}
      {tags(w.dcOnly)}
      {w.ir && w.z && <span style={{ ...KEEP, color: 'var(--muted)', whiteSpace: 'pre' }}> · </span>}
      {w.z && text(w.z, !w.ir && (w.shared.length || pill) ? 6 : 0)}
      {tags(w.pdnOnly)}
      {w.pending && !pill && <Pending />}
    </span>
  )
}

interface Measured { min: number; natural: number }

/**
 * Widths of the Spec and Worst cells as rendered (no font metrics assumed): `natural` shows everything, `min` is what the
 * provenance needs plus a stub for each number. Measured off-screen in the real fonts; jsdom has no layout, so it measures 0.
 * The full tags are used only when the list is known to be wide enough for every column's minimum; otherwise (and when the
 * list width is unknown) the Worst cell uses the compact pill.
 */
function useColumns(spec: string, worst: Worst | null, statusPx = STATUS_PX) {
  const probeRef = useRef<HTMLDivElement>(null), specRef = useRef<HTMLSpanElement>(null)
  const fullRef = useRef<HTMLDivElement>(null), fullTagsRef = useRef<HTMLDivElement>(null)
  const compactRef = useRef<HTMLDivElement>(null), compactTagsRef = useRef<HTMLDivElement>(null)
  const zero = { min: 0, natural: 0 }
  const [m, setM] = useState<{ spec: Measured; full: Measured; compact: Measured; listW: number }>({ spec: zero, full: zero, compact: zero, listW: 0 })
  useLayoutEffect(() => {
    const list = probeRef.current?.parentElement
    const measure = () => {
      const w = (r: React.RefObject<HTMLElement | null>) => r.current?.offsetWidth ?? 0
      const stubs = worst ? ([worst.ir, worst.z].filter(Boolean).length) * TEXT_MIN : 0
      const column = (full: React.RefObject<HTMLElement | null>, tags: React.RefObject<HTMLElement | null>): Measured =>
        ({ min: worst ? Math.max(110, CELL_PAD + w(tags) + stubs) : 110, natural: worst ? Math.max(110, CELL_PAD + w(full) + 2) : 110 })
      const next = {
        spec: { min: 0, natural: Math.max(specRef.current ? w(specRef) + CELL_PAD + 2 : 0, spec ? 90 : 0) },
        full: column(fullRef, fullTagsRef), compact: column(compactRef, compactTagsRef), listW: list?.clientWidth ?? 0,
      }
      setM((o) => (JSON.stringify(o) === JSON.stringify(next) ? o : next))
    }
    measure()
    void document.fonts?.ready.then(measure)
    if (!list || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(list)
    return () => ro.disconnect()
  }, [spec, worst])
  const fixed = NET_MIN + CLASS_PX + specMin(m.spec) + statusPx + ACTIONS_PX
  const compact = !(m.listW > 0 && m.listW - fixed >= m.full.min)
  const probe = (
    <div ref={probeRef} aria-hidden style={{ position: 'absolute', visibility: 'hidden', pointerEvents: 'none', height: 0, overflow: 'hidden', whiteSpace: 'nowrap' }}>
      <span ref={specRef} className="mono" style={{ display: 'inline-block' }}>{spec}</span>
      <div ref={fullRef} style={{ display: 'inline-block' }}><WorstCell w={worst} /></div>
      <div ref={fullTagsRef} style={{ display: 'inline-block' }}><WorstCell w={worst} tagsOnly /></div>
      <div ref={compactRef} style={{ display: 'inline-block' }}><WorstCell w={worst} compact /></div>
      <div ref={compactTagsRef} style={{ display: 'inline-block' }}><WorstCell w={worst} compact tagsOnly /></div>
    </div>
  )
  return { spec: m.spec, worst: compact ? m.compact : m.full, compact, probe }
}

/** The Net classification tab: summary and sources strip, a windowed net table and the rules table below it. */
export function ClassificationView() {
  const store = useAppStore()
  const { classes, classifying, buses, rails, activeRail, dc, pdn } = useApp(useShallow((s) => ({
    classes: s.classes, classifying: s.classifying, buses: s.buses, rails: s.project?.rails, activeRail: s.activeRail, dc: s.dc, pdn: signoffPdn(s),
  })))
  const [filter, setFilter] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const rail = rails?.[activeRail]
  const spec = specText(rail, pdn)
  const worst = useMemo(() => worstOf(dc, pdn), [dc, pdn])

  const byNet = useMemo(() => new Map(classes.map((c) => [c.net, c])), [classes])
  const statusOf = useMemo(() => {
    const m = new Map<string, StatusResult>()
    for (const c of classes) m.set(c.net, netStatus(c.net, c, rail, dc, pdn))
    return m
  }, [classes, rail, dc, pdn])
  const statusPx = useMemo(() => ([...statusOf.values()].some((x) => x.label) ? STATUS_LABEL_PX : STATUS_PX), [statusOf])
  const cols = useColumns(spec, worst, statusPx)
  const { probe } = cols
  const COLUMNS = columns(cols.spec, cols.worst, statusPx)
  const busOf = useMemo(() => new Set(buses.flatMap((b) => b.nets)), [buses])

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const out: Row[] = []
    const members = (bus: Bus, open: boolean, only?: string[]) => {
      out.push({ kind: 'bus', bus, open })
      if (open) for (const n of only ?? bus.nets) out.push({ kind: 'net', net: n, member: true })
    }
    for (const bus of buses) {
      if (!q) { members(bus, expanded.has(bus.name)); continue }
      const hits = bus.nets.filter((n) => matches(n, q))
      if (hits.length > 0) members(bus, true, hits)
      else if (matches(bus.name, q)) members(bus, expanded.has(bus.name))
    }
    for (const c of classes) if (!busOf.has(c.net) && (!q || matches(c.net, q))) out.push({ kind: 'net', net: c.net, member: false })
    return out
  }, [buses, classes, busOf, filter, expanded])
  /** Every net the current filter shows, including members of collapsed buses. */
  const shownNets = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const out: string[] = []
    for (const bus of buses) {
      if (!q) { out.push(...bus.nets); continue }
      const hits = bus.nets.filter((n) => matches(n, q))
      if (hits.length > 0) out.push(...hits)
      else if (matches(bus.name, q)) out.push(...bus.nets)
    }
    for (const c of classes) if (!busOf.has(c.net) && (!q || matches(c.net, q))) out.push(c.net)
    return out
  }, [buses, classes, busOf, filter])

  const { listRef, onScroll, scrollToTop, first, last, totalHeight } = useWindowedRows(rows.length, ROW_H, OVERSCAN)
  const rules = useMemo(() => buildRules(classes), [classes])
  const sources = useMemo(() => sourceCounts(classes), [classes])
  const pending = useMemo(() => classes.reduce((n, c) => n + (c.confirmed ? 0 : 1), 0), [classes])
  const shownPending = useMemo(() => shownNets.filter((n) => byNet.get(n)?.confirmed === false), [shownNets, byNet])

  const compute = (members: string[]): Computed => {
    const cs = members.map((n) => byNet.get(n)).filter((c): c is ClassifiedNet => !!c)
    const shared = cs.length > 0 && cs.every((c) => c.cls === cs[0].cls) ? cs[0].cls : 'mixed'
    const statuses = members.map((n) => statusOf.get(n)).filter((s): s is StatusResult => !!s)
    const status = statuses.length === 1 ? statuses[0] : { status: worstStatus(statuses.map((s) => s.status)) }
    const unconfirmedNets = cs.filter((c) => !c.confirmed).map((c) => c.net)
    return { cls: shared, status, confirmed: unconfirmedNets.length === 0, unconfirmedNets }
  }

  const toggleOpen = (name: string) => setExpanded((s) => { const n = new Set(s); if (!n.delete(name)) n.add(name); return n })
  const highlight = (kind: 'bus' | 'net', name: string) => {
    const st = store.getState()
    if (kind === 'bus') st.selectBus(name, { add: false })
    else st.select('net', name, { add: false })
    st.setTab('board')
  }
  const run = async (f: () => Promise<void>) => {
    setError(null)
    try { await f() } catch (e) { setError(e instanceof Error ? e.message : String(e)) } // the store has already logged it
  }
  const setClass = (members: string[], cls: NetClass) =>
    run(() => store.getState().overrideClasses(Object.fromEntries(members.map((n) => [n, cls]))))
  const confirm = (nets: string[]) => run(() => store.getState().confirmClasses(nets))

  const renderRow = (r: Row, i: number) => {
    const bus = r.kind === 'bus'
    const name = bus ? r.bus.name : r.net
    const members = bus ? r.bus.nets : [r.net]
    const c = compute(members)
    const isRail = !bus && rail?.net === name
    const st = STATUS_STYLE[c.status.status]
    return (
      <div key={`${bus ? 'b' : 'n'}:${name}`} data-row={name} className="nrow" style={{
        position: 'absolute', top: i * ROW_H, left: 0, right: 0, height: ROW_H, display: 'grid', gridTemplateColumns: COLUMNS, alignItems: 'center',
        borderBottom: '1px solid #24282E', boxSizing: 'border-box', whiteSpace: 'nowrap',
      }}>
        <div style={{ ...CELL, display: 'flex', alignItems: 'center', paddingLeft: r.kind === 'net' && r.member ? 30 : 6 }}>
          {bus ? (
            <button aria-label={`${r.open ? 'Collapse' : 'Expand'} ${name}`} aria-expanded={r.open} onClick={() => toggleOpen(name)}
              style={{ width: 18, height: 18, flex: '0 0 18px', border: 0, padding: 0, background: 'transparent', color: 'var(--muted)', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                <path d={r.open ? 'M2 3.5 L5 6.5 L8 3.5' : 'M3.5 2 L6.5 5 L3.5 8'} fill="none" stroke="currentColor" strokeWidth="1.6" />
              </svg>
            </button>
          ) : <span style={{ width: 18, flex: '0 0 18px' }} />}
          <span className="mono" title={name} style={{ color: r.kind === 'net' && r.member ? '#B8BEC7' : '#EEF1F4', overflow: 'hidden', textOverflow: 'ellipsis', marginLeft: 2, flex: '0 1 auto' }}>{name}</span>
          {bus && (
            // The member count shows whole or not at all: when the name leaves no room it wraps onto a hidden second line
            // (the empty first item gives it something to wrap after), so neither the name nor the number is cut.
            <span style={{ flex: '1 1 0', minWidth: 0, height: 16, display: 'flex', flexWrap: 'wrap', overflow: 'hidden' }}>
              <span style={{ width: 0 }} />
              <span style={{ color: 'var(--muted)', marginLeft: 8, lineHeight: '16px' }}>{members.length} nets</span>
            </span>
          )}
        </div>
        <div style={{ ...CELL, display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ width: 3, height: 12, flex: '0 0 3px', background: c.cls === 'mixed' ? NO_CLASS : CLASS_COLOURS[c.cls] }} />
          <select className="sel" disabled={classifying} aria-label={`Class of ${name}`} value={c.cls} style={{ height: 20, flex: '1 1 auto', minWidth: 0, paddingLeft: 2 }}
            onChange={(e) => { if (e.target.value !== 'mixed') void setClass(members, e.target.value as NetClass) }}>
            {c.cls === 'mixed' && <option value="mixed" disabled>Mixed</option>}
            {CLASS_ORDER.map((k) => <option key={k} value={k}>{CLASS_LABELS[k]}</option>)}
          </select>
        </div>
        <div style={CELL}>{isRail && spec ? <span className="mono">{spec}</span> : DASH}</div>
        <div style={CELL}>{isRail ? <WorstCell w={worst} compact={cols.compact} /> : DASH}</div>
        <div data-testid="status" title={c.status.reason} style={{ ...CELL, color: st.color, fontWeight: st.weight }}>{c.status.label ?? c.status.status}</div>
        <div style={{ ...CELL, display: 'flex', alignItems: 'center', gap: 4, justifyContent: 'flex-end' }}>
          {!c.confirmed && (
            <button className="btn" disabled={classifying} style={{ height: 20, padding: '0 6px' }} aria-label={`Confirm ${name}`} onClick={() => void confirm(c.unconfirmedNets)}>Confirm</button>
          )}
          <button className="btn" style={{ height: 20, padding: '0 6px' }} aria-label={`Highlight ${name}`} onClick={() => highlight(bus ? 'bus' : 'net', name)}>Highlight</button>
        </div>
      </div>
    )
  }

  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div data-nowrap style={{ flex: '0 0 58px', height: 58, boxSizing: 'border-box', background: 'var(--panel-head)', borderBottom: '1px solid var(--line-soft)', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, height: 29, padding: '0 10px' }}>
          <span style={{ color: '#EEF1F4', fontWeight: 600 }}>{count(rows.length, 'net and bus', 'nets and buses')}</span>
          <span style={{ color: 'var(--muted)' }}>auto-classified from net names and KiCad pin types</span>
          <div style={{ flex: '1 1 auto' }} />
          {error && <span role="alert" style={{ color: '#FF8F87' }}>Classify failed: {error}</span>}
          <span style={{ color: pending > 0 ? 'var(--warn)' : 'var(--muted)' }}>{pending} need confirmation</span>
          <button className="btn" style={{ height: 20, padding: '0 6px' }} disabled={classifying || shownPending.length === 0}
            onClick={() => void confirm(shownPending)}>Confirm all shown</button>
          <input type="search" placeholder="Filter nets and buses" aria-label="Filter nets and buses" value={filter}
            onChange={(e) => { setFilter(e.target.value); scrollToTop() }}
            style={{ flex: '0 0 220px', height: 22, padding: '0 8px', boxSizing: 'border-box', border: '1px solid #343941', borderRadius: 3, background: '#141619', color: '#D4D8DE', font: '12px var(--font-ui)' }} />
        </div>
        <div role="group" aria-label="Classification sources" style={{ display: 'flex', alignItems: 'center', gap: 18, height: 28, padding: '0 10px', borderTop: '1px solid var(--line-soft)' }}>
          <span style={{ color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: '.06em', fontSize: 10.5, fontWeight: 600 }}>Classification sources</span>
          {([['Net names', String(sources.names)], ['KiCad pins', String(sources.pins)], ['IBIS', 'M2'], ['Datasheets', 'M2']] as const).map(([k, v]) => (
            <span key={k} style={{ display: 'inline-flex', gap: 6 }}>
              <span style={{ color: 'var(--muted)' }}>{k}</span>
              <span className="mono" style={{ color: v === 'M2' ? 'var(--muted)' : '#D4D8DE' }}>{v}</span>
            </span>
          ))}
        </div>
      </div>

      <div ref={listRef} data-net-list onScroll={onScroll} style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto', overflowX: 'hidden', position: 'relative' }}>
        <div role="row" style={{ position: 'sticky', top: 0, zIndex: 1, display: 'grid', gridTemplateColumns: COLUMNS }}>
          {['Net / bus', 'Class', 'Spec', 'Worst result', 'Status', ''].map((h, k) => <div key={k} role="columnheader" style={TH}>{h}</div>)}
        </div>
        {probe}
        <div style={{ position: 'relative', height: totalHeight }}>
          {rows.slice(first, last).map((r, k) => renderRow(r, first + k))}
        </div>
      </div>

      <div style={{ flex: '0 0 190px', display: 'flex', flexDirection: 'column', minHeight: 0, borderTop: '1px solid var(--line)', background: 'var(--panel)' }}>
        <div className="ph" style={{ cursor: 'default' }}>Rules</div>
        <div style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto', overflowX: 'hidden' }}>
          <table aria-label="Classification rules" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
            <thead>
              <tr>{[['Rule', '6%'], ['Description', '48%'], ['Class', '18%'], ['Matches', '12%'], ['Source', '16%']].map(([h, w]) => (
                <th key={h} scope="col" style={{ ...TH, width: w, position: 'sticky', top: 0 }}>{h}</th>
              ))}</tr>
            </thead>
            <tbody>
              {rules.map((r) => (
                <tr key={`${r.rule}|${r.cls}|${r.source}`} className="nrow">
                  <td className="mono" style={{ ...CELL, height: ROW_H, borderBottom: '1px solid #24282E' }}>{r.rule}</td>
                  <td className="mono" style={{ ...CELL, borderBottom: '1px solid #24282E' }}>{r.description}</td>
                  <td style={{ ...CELL, borderBottom: '1px solid #24282E' }}>{CLASS_LABELS[r.cls]}</td>
                  <td className="mono" style={{ ...CELL, borderBottom: '1px solid #24282E' }}>{r.matches}</td>
                  <td style={{ ...CELL, borderBottom: '1px solid #24282E', color: '#9AA2AD' }}>{r.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
