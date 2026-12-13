import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { Box } from '../board/camera'
import { hitIndexFor } from '../board/hit'
import { unionBox } from '../board/view'
import type { NetClass } from '../engine/types'
import type { Bus } from '../nets/buses'
import { useApp, useAppStore } from '../store/context'
import { CLASS_COLOURS, CLASS_LABELS } from '../theme/classes'
import { Popover, type PopItem } from './Popover'

const ROW_H = 22
const OVERSCAN = 10
const CLASS_ORDER: NetClass[] = ['power', 'switching', 'high_speed', 'rf', 'analog', 'low_speed']
const NO_CLASS = '#4A5059'

type Row =
  | { kind: 'bus'; bus: Bus; open: boolean }
  | { kind: 'net'; net: string; member: boolean }
type Target = { kind: 'bus' | 'net'; name: string }
type Menu = { x: number; y: number; target: Target }

const matches = (name: string, q: string) => name.toLowerCase().includes(q)

/** NETS & BUSES section: filter box and a windowed tree of buses and loose nets. */
export function NetTree() {
  const store = useAppStore()
  const { board, geometry, classes, buses, selection } = useApp(useShallow((s) => ({
    board: s.project?.board, geometry: s.geometry, classes: s.classes, buses: s.buses, selection: s.selection,
  })))
  const [filter, setFilter] = useState('')
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [menu, setMenu] = useState<Menu | null>(null)
  const [override, setOverride] = useState<Menu | null>(null)
  const [scrollTop, setScrollTop] = useState(0)
  const [height, setHeight] = useState(0)
  const listRef = useRef<HTMLDivElement>(null)

  const nets = board?.nets
  const layers = board?.layers
  const loaded = Object.keys(geometry).length > 0
  const index = useMemo(() => (board && loaded ? hitIndexFor(geometry, board.footprints) : null), [geometry, board, loaded])
  const clsOf = useMemo(() => new Map(classes.map((c) => [c.net, c.cls])), [classes])
  const busOf = useMemo(() => new Set(buses.flatMap((b) => b.nets)), [buses])
  const selected = useMemo(() => new Set(selection.nets), [selection.nets])

  /** Net -> 1-based stackup position of its first copper layer (vias are on every layer and do not count). */
  const firstLayer = useMemo(() => {
    const m = new Map<string, number>()
    layers?.forEach((l, i) => {
      const g = geometry[l]
      if (!g) return
      const see = (n: string) => { if (!m.has(n)) m.set(n, i + 1) }
      for (const [n, rings] of Object.entries(g.nets)) if (rings.length) see(n)
      for (const t of g.tracks) see(t.net)
      for (const p of g.pads) if (p.net) see(p.net)
      for (const z of g.zones) see(z.net)
      for (const a of g.arcs) see(a.net)
    })
    return m
  }, [layers, geometry])

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const out: Row[] = []
    for (const bus of buses) {
      if (!q) {
        const open = expanded.has(bus.name)
        out.push({ kind: 'bus', bus, open })
        if (open) for (const n of bus.nets) out.push({ kind: 'net', net: n, member: true })
        continue
      }
      const hits = bus.nets.filter((n) => matches(n, q))
      if (hits.length > 0) {
        out.push({ kind: 'bus', bus, open: true })
        for (const n of hits) out.push({ kind: 'net', net: n, member: true })
      } else if (matches(bus.name, q)) {
        const open = expanded.has(bus.name)
        out.push({ kind: 'bus', bus, open })
        if (open) for (const n of bus.nets) out.push({ kind: 'net', net: n, member: true })
      }
    }
    for (const n of nets ?? []) if (!busOf.has(n) && (!q || matches(n, q))) out.push({ kind: 'net', net: n, member: false })
    return out
  }, [buses, nets, busOf, filter, expanded])

  // The visible height of the list, kept by a ResizeObserver (rows outside it are not in the DOM).
  useLayoutEffect(() => {
    const el = listRef.current
    if (!el) return
    setHeight(el.clientHeight)
    const ro = new ResizeObserver((entries) => setHeight(entries[entries.length - 1].contentRect.height))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const first = Math.max(0, Math.floor(scrollTop / ROW_H) - OVERSCAN)
  const last = Math.min(rows.length, Math.ceil((scrollTop + height) / ROW_H) + OVERSCAN)

  const netBox = useCallback((t: Target): Box | null => {
    if (!index) return null
    if (t.kind === 'net') return index.netBox(t.name)
    const bus = store.getState().buses.find((b) => b.name === t.name)
    return (bus?.nets ?? []).reduce<Box | null>((b, n) => unionBox(b, index.netBox(n)), null)
  }, [index, store])

  const zoomTo = (t: Target) => {
    const box = netBox(t)
    if (box) store.getState().requestZoom({ kind: 'box', box })
  }
  const membersOf = (t: Target): string[] => (t.kind === 'net' ? [t.name] : store.getState().buses.find((b) => b.name === t.name)?.nets ?? [])
  const highlight = (t: Target) => {
    const st = store.getState()
    for (const n of membersOf(t)) if (!st.selection.nets.includes(n)) st.select('net', n, { add: true })
  }
  const toggleHighlight = (t: Target) => {
    const st = store.getState()
    const on = membersOf(t).every((n) => st.selection.nets.includes(n))
    for (const n of membersOf(t)) if (st.selection.nets.includes(n) === on) st.select('net', n, { add: true })
  }
  const choose = (t: Target, add: boolean) => {
    const st = store.getState()
    if (t.kind === 'bus') st.selectBus(t.name, { add })
    else st.select('net', t.name, { add })
  }
  const toggleOpen = (name: string) => setExpanded((s) => { const n = new Set(s); if (!n.delete(name)) n.add(name); return n })

  const closeMenu = useCallback(() => setMenu(null), [])
  const closeOverride = useCallback(() => setOverride(null), [])
  const menuItems = (m: Menu): PopItem[] => [
    { label: 'Highlight', onSelect: () => highlight(m.target) },
    { label: 'Isolate', onSelect: () => { const st = store.getState(); highlight(m.target); st.setIsolate(true) } },
    { label: 'Zoom to', disabled: !netBox(m.target), onSelect: () => zoomTo(m.target) },
    { label: 'Override class…', disabled: m.target.kind !== 'net', onSelect: () => setOverride(m) },
  ]

  useEffect(() => { if (listRef.current && scrollTop > rows.length * ROW_H) listRef.current.scrollTop = 0 }, [rows.length, scrollTop])

  const selCount = selection.nets.length
  const renderRow = (r: Row, i: number) => {
    const bus = r.kind === 'bus'
    const name = bus ? r.bus.name : r.net
    const members = bus ? r.bus.nets : [r.net]
    const target: Target = { kind: bus ? 'bus' : 'net', name }
    const count = members.filter((n) => selected.has(n)).length
    const all = count === members.length && count > 0
    const cls = clsOf.get(members[0])
    const hint = bus ? `${members.length} nets` : [firstLayer.has(r.net) ? `L${firstLayer.get(r.net)}` : null, cls ? CLASS_LABELS[cls] : null].filter(Boolean).join(' · ')
    return (
      <div key={`${bus ? 'b' : 'n'}:${name}`} data-row={name} data-selected={all || undefined}
        onClick={(e) => choose(target, e.shiftKey)} onDoubleClick={() => zoomTo(target)}
        onContextMenu={(e) => { e.preventDefault(); setOverride(null); setMenu({ x: e.clientX, y: e.clientY, target }) }}
        style={{
          position: 'absolute', top: i * ROW_H, left: 0, right: 0, height: ROW_H, display: 'flex', alignItems: 'center', gap: 2,
          paddingLeft: r.kind === 'net' && r.member ? 26 : 4, paddingRight: 8, boxSizing: 'border-box', cursor: 'pointer', overflow: 'hidden',
          background: all ? '#24313F' : 'transparent', color: count ? '#FFFFFF' : r.kind === 'net' && r.member ? '#B8BEC7' : '#C5CAD1',
        }}>
        {bus ? (
          <button aria-label={`${r.open ? 'Collapse' : 'Expand'} ${name}`} onClick={(e) => { e.stopPropagation(); toggleOpen(name) }}
            style={{ width: 18, height: 18, flex: '0 0 18px', border: 0, padding: 0, background: 'transparent', color: 'var(--muted)', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
              <path d={r.open ? 'M2 3.5 L5 6.5 L8 3.5' : 'M3.5 2 L6.5 5 L3.5 8'} fill="none" stroke="currentColor" strokeWidth="1.6" />
            </svg>
          </button>
        ) : <span style={{ width: 18, flex: '0 0 18px' }} />}
        <button role="checkbox" aria-checked={all ? true : count ? 'mixed' : false} aria-label={`Highlight ${name}`}
          onClick={(e) => { e.stopPropagation(); toggleHighlight(target) }} onDoubleClick={(e) => e.stopPropagation()}
          style={{
            width: 11, height: 11, flex: '0 0 11px', padding: 0, margin: '0 5px 0 2px', borderRadius: 2, cursor: 'pointer',
            border: `1px solid ${count ? 'var(--accent)' : '#4A5059'}`, background: all ? 'var(--accent)' : count ? '#2F5A85' : 'transparent',
          }} />
        <span style={{ width: 3, height: 12, flex: '0 0 3px', marginRight: 4, background: cls ? CLASS_COLOURS[cls] : NO_CLASS }} />
        <span className="mono" style={{ fontSize: 11.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</span>
        <span style={{ marginLeft: 'auto', paddingLeft: 8, flex: '0 0 auto', color: '#7C848F', fontSize: 11, whiteSpace: 'nowrap' }}>{hint}</span>
      </div>
    )
  }

  const overrideItems = (m: Menu): PopItem[] => CLASS_ORDER.map((c) => ({
    label: CLASS_LABELS[c], swatch: CLASS_COLOURS[c], checked: clsOf.get(m.target.name) === c,
    onSelect: () => { void store.getState().overrideClass(m.target.name, c).catch(() => {}) },
  }))

  return (
    <section aria-label="Nets and buses" style={{ flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="ph" style={{ borderTop: '1px solid var(--line)' }}>
        Nets &amp; buses
        <span style={{ marginLeft: 'auto', textTransform: 'none', letterSpacing: 0, fontWeight: 500, color: 'var(--muted)' }}>{selCount ? `${selCount} selected` : ''}</span>
      </div>
      <div style={{ flex: '0 0 auto', display: 'flex', gap: 6, padding: '8px 10px 6px' }}>
        <input type="search" placeholder="Filter, e.g. DDR or USB" aria-label="Filter nets and buses" value={filter}
          onChange={(e) => { setFilter(e.target.value); setScrollTop(0); if (listRef.current) listRef.current.scrollTop = 0 }}
          style={{ flex: '1 1 auto', minWidth: 0, height: 26, padding: '0 8px', boxSizing: 'border-box', border: '1px solid #343941', borderRadius: 3, background: '#141619', color: '#D4D8DE', font: '12px var(--font-ui)' }} />
        <button className="btn" onClick={() => { setFilter(''); store.getState().clearSelection() }}>Clear</button>
      </div>
      <div ref={listRef} data-net-list className="nets-scroll" onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
        style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto', overflowX: 'hidden', position: 'relative' }}>
        <div style={{ position: 'relative', height: rows.length * ROW_H }}>
          {rows.slice(first, last).map((r, k) => renderRow(r, first + k))}
        </div>
      </div>
      {menu && <Popover x={menu.x} y={menu.y} label="Net" items={menuItems(menu)} onClose={closeMenu} />}
      {override && <Popover x={override.x} y={override.y} label="Override class" items={overrideItems(override)} onClose={closeOverride} />}
    </section>
  )
}
