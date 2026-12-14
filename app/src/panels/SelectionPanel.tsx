import { useMemo } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { dcTags } from '../nets/status'
import { useApp } from '../store/context'
import { eng } from '../format'
import { CLASS_COLOURS, CLASS_LABELS } from '../theme/classes'
import type { LayerGeometry, Rail } from '../engine/types'
import type { DcResult } from '../store/store'
import { KV, Provenance, Section, muted, useDcView, useRail } from './common'

const MAX_ITEMS = 40
const VIA_MATCH_MM = 1e-3 // R29: a DC via entry belongs to a board via when the positions agree within 1 µm

const polyArea = (r: [number, number][]) => {
  let a = 0
  for (let i = 0; i < r.length; i++) { const [x0, y0] = r[i], [x1, y1] = r[(i + 1) % r.length]; a += x0 * y1 - x1 * y0 }
  return Math.abs(a) / 2
}

interface Ctx {
  geometry: Record<string, LayerGeometry>
  layers: string[]
  rail: Rail | undefined
  result: DcResult | undefined
  stale: boolean
  live: boolean
  unvalidated: boolean
}

function Prov({ ctx }: { ctx: Ctx }) {
  return ctx.result ? <Provenance converged={ctx.result.converged} stale={ctx.stale} unvalidated={ctx.unvalidated} live={ctx.live} /> : null
}

function Title({ colour, name, right }: { colour?: string; name: string; right?: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 20, whiteSpace: 'nowrap' }}>
      {colour && <span style={{ width: 3, height: 12, flex: '0 0 3px', background: colour }} />}
      <span style={{ color: 'var(--text)', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis' }}>{name}</span>
      {right && <span style={{ marginLeft: 'auto', color: 'var(--muted)', fontSize: 11 }}>{right}</span>}
    </div>
  )
}

function Block({ children }: { children: React.ReactNode }) {
  return <div style={{ padding: '6px 12px', borderBottom: '1px solid var(--line-soft)', display: 'flex', flexDirection: 'column', gap: 1 }}>{children}</div>
}

function NetBlock({ net, ctx }: { net: string; ctx: Ctx }) {
  const cls = useApp((s) => s.classes.find((c) => c.net === net)?.cls)
  const layers = ctx.layers.filter((l) => ctx.geometry[l]?.nets[net])
  const isRail = net === ctx.rail?.net
  return (
    <Block>
      <Title colour={cls ? CLASS_COLOURS[cls] : undefined} name={net} right={cls ? CLASS_LABELS[cls] : undefined} />
      <KV label="Layers">{layers.join(', ') || '—'}</KV>
      {isRail && ctx.result
        ? <KV label="Worst drop" solved>{eng(ctx.result.max_drop_v, 'V')}<Prov ctx={ctx} /></KV>
        : <KV label="Worst drop"><span style={muted}>{isRail ? 'not solved' : 'not the solved rail'}</span></KV>}
    </Block>
  )
}

function PartBlock({ ref_, ctx }: { ref_: string; ctx: Ctx }) {
  const fp = useApp((s) => s.project?.board.footprints.find((f) => f.ref === ref_))
  const { pads, nets } = useMemo(() => {
    const nums = new Set<string>(), ns = new Set<string>()
    for (const l of ctx.layers) for (const p of ctx.geometry[l]?.pads ?? []) if (p.ref === ref_) { nums.add(p.number); if (p.net) ns.add(p.net) }
    return { pads: nums.size, nets: [...ns].sort() }
  }, [ctx.geometry, ctx.layers, ref_])
  const sink = ctx.rail?.sinks.find((s) => s.ref === ref_)
  const drop = ctx.result?.load_drops[ref_]
  return (
    <Block>
      <Title name={fp?.value ? `${ref_} · ${fp.value}` : ref_} />
      <KV label="Layer">{fp?.layer ?? '—'}</KV>
      <KV label="Pads">{String(pads)}</KV>
      <KV label="Nets">{nets.join(', ') || '—'}</KV>
      {sink && <KV label="Load current">{eng(sink.current_a, 'A')}</KV>}
      {sink && (drop !== undefined
        ? <KV label="Worst drop" solved>{eng(drop, 'V')}<Prov ctx={ctx} /></KV>
        : <KV label="Worst drop"><span style={muted}>not solved</span></KV>)}
    </Block>
  )
}

function ZoneBlock({ id, ctx }: { id: string; ctx: Ctx }) {
  const k = id.lastIndexOf('#')
  const layer = id.slice(0, k)
  const z = ctx.geometry[layer]?.zones[Number(id.slice(k + 1))]
  if (!z) return null
  const area = z.rings.reduce((s, r) => s + polyArea(r), 0) // fractured fills: one ring per filled polygon
  return (
    <Block>
      <Title name={`Zone ${z.net}`} />
      <KV label="Net">{z.net}</KV>
      <KV label="Layer">{layer}</KV>
      <KV label="Area">{`${Number(area.toPrecision(4))} mm²`}</KV>
    </Block>
  )
}

function ViaBlock({ id, ctx }: { id: string; ctx: Ctx }) {
  const via = useMemo(() => {
    for (const l of ctx.layers) { const v = ctx.geometry[l]?.vias; if (v?.length) return v[Number(id)] }
    return undefined
  }, [ctx.geometry, ctx.layers, id])
  if (!via) return null
  const segs = (ctx.result?.vias ?? []).filter((d) => Math.abs(d.at_mm[0] - via.at[0]) < VIA_MATCH_MM && Math.abs(d.at_mm[1] - via.at[1]) < VIA_MATCH_MM)
  const names = [...new Set(segs.map((s) => s.name))]
  return (
    <Block>
      {names.length === 0 && <Title name={`via ${id}`} right={`Ø${Number(via.d.toPrecision(3))} / ${Number(via.drill.toPrecision(3))} mm`} />}
      {names.length === 0 && <KV label="Layers">{`${via.layers[0]} → ${via.layers[1]}`}</KV>}
      {names.length === 0 && <KV label="Current"><span style={muted}>{ctx.result ? 'not on the solved net' : 'not solved'}</span></KV>}
      {names.map((n) => (
        <div key={n} data-solved="" style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', minHeight: 20, whiteSpace: 'nowrap' }}>
            <span style={{ color: 'var(--text)', fontWeight: 500 }}>{n}</span>
            <Prov ctx={ctx} />
            <span style={{ marginLeft: 'auto', color: 'var(--muted)', fontSize: 11 }}>{`Ø${Number(via.d.toPrecision(3))} / ${Number(via.drill.toPrecision(3))} mm`}</span>
          </div>
          {segs.filter((s) => s.name === n).map((s, i) => {
            const over = s.limit_a !== null && Math.abs(s.current_a) > s.limit_a
            return (
              <div key={i} data-seg="" data-over-limit={String(over)} className="mono" style={{
                display: 'flex', alignItems: 'baseline', gap: 8, minHeight: 18, whiteSpace: 'nowrap', fontSize: 11.5,
                color: over ? 'var(--fail-text)' : '#D4D8DE',
              }}>
                <span style={{ color: over ? 'var(--fail-text)' : 'var(--text-2)' }}>{`${s.from_layer} → ${s.to_layer}`}</span>
                {s.connected
                  ? <span style={{ marginLeft: 'auto', fontWeight: over ? 600 : 400 }}>{eng(Math.abs(s.current_a), 'A')}</span>
                  : <span style={{ marginLeft: 'auto', color: 'var(--muted)' }}>not connected</span>}
                <span style={{ color: over ? 'var(--fail-text)' : 'var(--muted)' }}>{s.limit_a === null ? 'limit n/a' : `limit ${eng(s.limit_a, 'A')}`}</span>
                {over && <span style={{ fontWeight: 600 }}>OVER</span>}
              </div>
            )
          })}
        </div>
      ))}
    </Block>
  )
}

/** SELECTION: details of every selected net, part, zone and via, with solved numbers next to their convergence state. */
export function SelectionPanel() {
  const sel = useApp(useShallow((s) => s.selection))
  const geometry = useApp((s) => s.geometry)
  const layers = useApp(useShallow((s) => s.project?.board.layers ?? []))
  const rail = useRail()
  const { result, stale, live } = useDcView()
  const ctx: Ctx = { geometry, layers, rail, result, stale, live, unvalidated: dcTags({ stale, result }).includes('UNVALIDATED') }
  const total = sel.nets.length + sel.parts.length + sel.zones.length + sel.vias.length
  const more = (n: number) => (n > MAX_ITEMS ? <div style={{ ...muted, padding: '4px 12px' }}>{`+ ${n - MAX_ITEMS} more`}</div> : null)
  return (
    <Section title="Selection" right={total ? `${total} selected` : undefined}>
      {total === 0 && <div style={{ padding: '8px 12px', color: 'var(--muted)' }}>Nothing selected</div>}
      {sel.parts.slice(0, MAX_ITEMS).map((p) => <PartBlock key={`p${p}`} ref_={p} ctx={ctx} />)}
      {sel.vias.slice(0, MAX_ITEMS).map((v) => <ViaBlock key={`v${v}`} id={v} ctx={ctx} />)}
      {sel.zones.slice(0, MAX_ITEMS).map((z) => <ZoneBlock key={`z${z}`} id={z} ctx={ctx} />)}
      {sel.nets.slice(0, MAX_ITEMS).map((n) => <NetBlock key={`n${n}`} net={n} ctx={ctx} />)}
      {more(sel.nets.length)}
    </Section>
  )
}
