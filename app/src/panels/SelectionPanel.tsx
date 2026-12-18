import { useMemo } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { dcTags } from '../nets/status'
import { useApp } from '../store/context'
import { eng } from '../format'
import { CLASS_COLOURS, CLASS_LABELS } from '../theme/classes'
import type { GndCombined, Scene3D } from '../engine/decode'
import type { LayerGeometry, Rail } from '../engine/types'
import { maxJ } from '../view3d/jgrid'
import { combinedReturnVias } from '../view3d/labels'
import { VIA_MATCH_MM, type DcResult, type Pick3d } from '../store/store'
import { Tag } from '../board/overlays/Tag'
import { KV, Provenance, ReturnProvenance, Section, muted, useDcView, useRail } from './common'

const MAX_ITEMS = 40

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
  // the load's own GND rise when the return was solved, and the engine's total when the budget includes it
  const rise = ctx.result?.return?.load_rise_v[ref_]
  const total = ctx.result?.load_total_v?.[ref_]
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
      {sink && rise !== undefined && <KV label="GND rise" solved>{eng(rise, 'V')}<ReturnProvenance ret={ctx.result!.return!} stale={ctx.stale} /></KV>}
      {sink && total !== undefined && <KV label="Total" solved>{eng(total, 'V')}<Prov ctx={ctx} /></KV>}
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

/** One via segment (layer pair, current against its limit): the 2D via block and the 3D one draw it alike. */
function SegmentRow({ from, to, current, limit, connected }: { from: string; to: string; current: number | null; limit: number | null; connected: boolean }) {
  const solved = current !== null && connected
  const pct = solved && limit !== null && limit > 0 ? Math.abs(current!) / limit : null
  const over = limit !== null && current !== null && connected && Math.abs(current) > limit
  return (
    <div role="row" data-seg="" data-over-limit={String(over)} className="mono" style={{
      display: 'flex', alignItems: 'baseline', gap: 8, minHeight: 18, whiteSpace: 'nowrap', fontSize: 11.5, color: over ? 'var(--fail-text)' : '#D4D8DE',
    }}>
      <span style={{ color: over ? 'var(--fail-text)' : 'var(--text-2)' }}>{`${from} → ${to}`}</span>
      {current === null
        ? <span style={{ marginLeft: 'auto', color: 'var(--muted)' }}>not solved</span>
        : !connected
          ? <span style={{ marginLeft: 'auto', color: 'var(--muted)' }}>not connected</span>
          : <span style={{ marginLeft: 'auto', fontWeight: over ? 600 : 400 }}>{eng(Math.abs(current), 'A')}</span>}
      <span style={{ color: over ? 'var(--fail-text)' : 'var(--muted)' }}>{limit === null ? 'limit n/a' : `limit ${eng(limit, 'A')}`}</span>
      {pct !== null && <span style={{ fontWeight: over ? 600 : 400 }}>{`${Math.round(pct * 100)} %`}</span>}
      {over && <span style={{ fontWeight: 600 }}>OVER</span>}
    </div>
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
          {segs.filter((s) => s.name === n).map((s, i) => (
            <SegmentRow key={i} from={s.from_layer} to={s.to_layer} current={s.current_a} limit={s.limit_a} connected={!!s.connected} />
          ))}
        </div>
      ))}
    </Block>
  )
}

// ---- 3D view selections (spec §4): what the 3D tab draws for a via, decap or sheet, from its scene --------------------

/** The scene and results a 3D selection is shown from; this module stays free of three.js (the 3D tab loads lazily). */
interface Ctx3d {
  scene: Scene3D
  rail: string
  /** the scene is coloured by a DC job */
  solved: boolean
  stale: boolean
  converged: boolean
  unvalidated: boolean
  /** the return solve's own state, for return vias and sheets (null: no return in the job) */
  ret: Pick<DcResult, 'converged' | 'warnings'> | null
  returnAll: boolean
  /** return mode "all rails": the combined return as the view draws it (`null` while there is none) */
  combined: GndCombined | null
}

function Group3d({ name, children }: { name: string; children: React.ReactNode }) {
  return <div role="group" aria-label={`3D ${name}`}><Block>{children}</Block></div>
}

/** The provenance of a 3D number: the rail's for the rail net, the return solve's own for its reference net. */
function Prov3d({ c, net }: { c: Ctx3d; net: string }) {
  if (!c.solved) return null
  if (net !== c.rail && c.ret) return <ReturnProvenance ret={c.ret} stale={c.stale} />
  return <Provenance converged={c.converged} stale={c.stale} unvalidated={c.unvalidated} />
}

function Via3dBlock({ p, c }: { p: Extract<Pick3d, { kind: 'via' }>; c: Ctx3d }) {
  const own = c.scene.vias.find((v) => v.name === p.name && v.net === p.net)
  if (!own) return null
  // a return via in "all rails" mode: the combined via currents, as the view draws them (or this rail's own, said so)
  const all = c.returnAll && own.net !== c.rail ? combinedReturnVias([own], c.rail, c.combined) : null
  const via = all ? all.vias[0] : own
  return (
    <Group3d name={via.name}>
      <div style={{ display: 'flex', alignItems: 'center', minHeight: 20, whiteSpace: 'nowrap' }}>
        <span style={{ color: 'var(--text)', fontWeight: 500 }}>{via.name}</span>
        <Prov3d c={c} net={via.net} />
        <span style={{ marginLeft: 'auto', color: 'var(--muted)', fontSize: 11 }}>{`drill ${Number(via.drill_mm.toPrecision(3))} mm`}</span>
      </div>
      <KV label="Net">{`${via.net} (${via.net === c.rail ? 'rail' : 'return'})`}</KV>
      {via.segments.map((s, i) => <SegmentRow key={i} from={s.from} to={s.to} current={s.current_a} limit={s.limit_a} connected={s.connected !== false} />)}
      {all && <div style={{ ...muted, fontSize: 11 }}>{all.source === 'all' ? 'all rails combined (information only)' : "this rail's own return (the view shows all rails)"}</div>}
    </Group3d>
  )
}

function Decap3dBlock({ p, c }: { p: Extract<Pick3d, { kind: 'decap' }>; c: Ctx3d }) {
  const pdn = useApp((s) => (s.pdn.forRail?.net === c.rail ? s.pdn : undefined))
  const d = c.scene.decaps.find((x) => x.ref === p.ref)
  if (!d) return null
  const m = d.mount
  const group = pdn?.result?.decaps.find((g) => g.refs.includes(p.ref))
  // `esl_body` is null with the switch off, or when a total `esl_h` override wins: the PDN's ESL is then the total (the
  // body, and any mounting L it includes), and the computed mount L below is not part of it
  const body = group ? group.esl_body : null
  const total = group && group.esl_body === null ? group.esl : null
  // a total override exists in the rail's project overrides; with the switch on, a null body can only come from one
  const overridden = !!pdn?.forRail?.decap?.some((o) => o.name === group?.name && 'esl_h' in o) || !!pdn?.forRail?.computed_mount_l
  const ph = (h: number | null) => (h === null ? '—' : eng(h, 'H'))
  return (
    <Group3d name={d.ref}>
      <Title name={d.ref} right={m.group} />
      {total !== null
        ? (
          <>
            <KV label="ESL (PDN, total)" solved>{eng(total, 'H')}{pdn?.stale && <Tag text="STALE" />}</KV>
            <div style={{ color: 'var(--text-2)', fontSize: 11 }}>{overridden ? 'user total override' : 'includes flat 300 pH mount'}</div>
          </>
        )
        : (
          <KV label="Body ESL" solved={body !== null}>
            {body !== null ? <>{eng(body, 'H')}{pdn?.stale && <Tag text="STALE" />}</> : <span style={muted}>run PDN</span>}
          </KV>
        )}
      <KV label="Mount L">
        {m.mount_h !== null
          ? <>{eng(m.mount_h, 'H')}{total !== null && <span style={{ ...muted, marginLeft: 6 }}>computed (not used in PDN)</span>}</>
          : <span style={{ color: 'var(--warn)' }}>n/a · flat default</span>}
      </KV>
      {m.mount_h !== null && <KV label="Surface">{ph(m.surface_h)}</KV>}
      {m.mount_h !== null && <KV label="Via">{ph(m.via_h)}</KV>}
      {m.dominant && <KV label="Dominant">{m.dominant}</KV>}
      {m.formula && <div title={m.formula} style={{ color: 'var(--text-2)', fontSize: 11, whiteSpace: 'normal' }}>{m.formula}</div>}
      {m.error && <div title={m.error} style={{ color: 'var(--warn)', fontSize: 11, whiteSpace: 'normal' }}>{m.error}</div>}
      <KV label="In PDN">{m.used_in_pdn ? `yes${m.mean_of_group ? ' · group mean' : ''}` : 'no'}</KV>
    </Group3d>
  )
}

function Sheet3dBlock({ p, c }: { p: Extract<Pick3d, { kind: 'sheet' }>; c: Ctx3d }) {
  const net = c.scene.layers.find((l) => l.name === p.layer)?.nets[p.net]
  if (!net) return null
  const max = net.j ? maxJ(net.j) : null
  const role = p.net === c.rail ? 'rail' : 'return'
  return (
    <Group3d name={`${p.layer} ${p.net}`}>
      <Title name={`${p.layer} · ${p.net}`} />
      <KV label="Layer">{p.layer}</KV>
      <KV label="Net">{`${p.net} (${role})`}</KV>
      {max !== null && c.solved
        ? <KV label="Max |J|" solved>{`${Number(max.toPrecision(3))} A/mm`}<Prov3d c={c} net={p.net} /></KV>
        : <KV label="Max |J|"><span style={muted}>not solved</span></KV>}
      {role === 'return' && c.returnAll && <div style={{ ...muted, fontSize: 11 }}>this rail's own return (the view shows all rails)</div>}
    </Group3d>
  )
}

function Pick3dBlock({ p }: { p: Pick3d }) {
  const v = useApp(useShallow((s) => ({ scene: s.view3d.scene, rail: s.view3d.forRail?.net ?? s.view3d.rail ?? s.project?.rails[s.activeRail]?.net ?? '', forJob: s.view3d.forJob, stale: s.view3d.stale, returnMode: s.view3d.returnMode, combined: s.view3d.combined })))
  if (!v.scene) return null
  const st = v.forJob ? v.scene.dc_status : null
  const c: Ctx3d = {
    scene: v.scene, rail: v.rail, solved: !!st, stale: v.stale, converged: st?.converged ?? true,
    unvalidated: st ? dcTags({ stale: false, result: st }).includes('UNVALIDATED') : false, ret: st?.return ?? null,
    returnAll: v.returnMode === 'all', combined: v.returnMode === 'all' ? v.combined ?? null : null,
  }
  if (p.kind === 'via') return <Via3dBlock p={p} c={c} />
  if (p.kind === 'decap') return <Decap3dBlock p={p} c={c} />
  return <Sheet3dBlock p={p} c={c} />
}

/** SELECTION: details of every selected net, part, zone and via, with solved numbers next to their convergence state. */
export function SelectionPanel() {
  const sel = useApp(useShallow((s) => s.selection))
  const geometry = useApp((s) => s.geometry)
  const layers = useApp(useShallow((s) => s.project?.board.layers ?? []))
  const rail = useRail()
  const { result, stale, live } = useDcView()
  const ctx: Ctx = { geometry, layers, rail, result, stale, live, unvalidated: dcTags({ stale, result }).includes('UNVALIDATED') }
  // a via picked in 3D shows its scene segments (rail or return) in place of the board via's DC entries
  const vias = sel.pick3d?.kind === 'via' ? [] : sel.vias
  const total = sel.nets.length + sel.parts.length + sel.zones.length + sel.vias.length
  const more = (n: number) => (n > MAX_ITEMS ? <div style={{ ...muted, padding: '4px 12px' }}>{`+ ${n - MAX_ITEMS} more`}</div> : null)
  return (
    <Section title="Selection" right={total ? `${total} selected` : undefined}>
      {total === 0 && <div style={{ padding: '8px 12px', color: 'var(--muted)' }}>Nothing selected</div>}
      {sel.pick3d && <Pick3dBlock p={sel.pick3d} />}
      {sel.parts.slice(0, MAX_ITEMS).map((p) => <PartBlock key={`p${p}`} ref_={p} ctx={ctx} />)}
      {vias.slice(0, MAX_ITEMS).map((v) => <ViaBlock key={`v${v}`} id={v} ctx={ctx} />)}
      {sel.zones.slice(0, MAX_ITEMS).map((z) => <ZoneBlock key={`z${z}`} id={z} ctx={ctx} />)}
      {sel.nets.slice(0, MAX_ITEMS).map((n) => <NetBlock key={`n${n}`} net={n} ctx={ctx} />)}
      {more(sel.nets.length)}
    </Section>
  )
}
