import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { COLORMAPS, scaleValues } from '../board/colormaps'
import { lutGradient } from '../board/overlays/Legend'
import { Pending as PendingTag, Tag } from '../board/overlays/Tag'
import { decodeF32 } from '../engine/decode'
import type { DecapGroup, Finding, PdnPort, PdnResult } from '../engine/types'
import { eng, engParts } from '../format'
import { Section, useRail } from '../panels/common'
import { fmtEng, nearestIndex } from '../plots/axes'
import { useShownPort } from '../plots/port'
import { ZPlot, bankColour } from '../plots/ZPlot'
import { compactTags, pdnTags, pdnUnconfirmed } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import { withDecapOverride } from '../nets/decap'
import type { PlaneMap } from '../store/store'
import { signoffPdn } from '../store/fullwave'
import { DecapEffectiveness } from './pdn/DecapEffectiveness'
import { FullwavePanel } from './pdn/FullwavePanel'
import { RunQuality } from './pdn/RunQuality'

const PLANE_H = 128
const DASH = <span style={{ color: '#6A717B' }}>—</span>

/** The provenance pills of every solved |Z| on this tab (R32): STALE when the result is stale, UNVALIDATED on an unvalidated warning. */
function useProvenance(): string[] {
  return useApp(useShallow((s) => pdnTags(signoffPdn(s))))
}
const Pending = () => <PendingTag marginLeft={8} />
const Tags = ({ tags }: { tags: string[] }) => <>{tags.map((t) => <Tag key={t} text={t} />)}</>
/** One pill for all tags where room is short (`STALE +1`); the full list is its tooltip and accessible name. */
const CompactTags = ({ tags }: { tags: string[] }) => (tags.length ? <Tag text={compactTags(tags)} title={tags.join(', ')} /> : null)

/** Marker interpretation: the engine finding of the matching rule at the marker's frequency, else a fixed text. */
const FIXED = { M1: 'worst point of the first band over target', M2: '|Z| at f_max', M3: 'first plane cavity mode' } as const
const MARKER_RULE = { M1: 'PDN-TARGET', M2: 'PDN-FMAX', M3: 'PDN-CAVITY' } as const
export function interpretation(id: 'M1' | 'M2' | 'M3', f: number, findings: Finding[]): string {
  const m = findings.find((x) => x.rule === MARKER_RULE[id] && x.f_hz !== null && Math.abs(x.f_hz - f) <= 1e-6 * f)
  return m ? m.why : FIXED[id]
}

const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)', textAlign: 'left',
  padding: '0 10px', height: 24, boxSizing: 'border-box', borderBottom: '1px solid var(--line)', background: '#1D2025',
  whiteSpace: 'nowrap', position: 'sticky', top: 0, zIndex: 1,
}
const TD: React.CSSProperties = {
  padding: '0 10px', height: 26, boxSizing: 'border-box', borderBottom: '1px solid var(--line-soft)', color: '#D4D8DE',
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 0,
}

function MarkersTable({ r, tags }: { r: PdnResult; tags: string[] }) {
  const pending = pdnUnconfirmed(r)
  const rows = (['M1', 'M2', 'M3'] as const).map((id) => {
    const m = r.markers[id]
    const none = id === 'M1' ? 'not reached' : 'no plane'
    return { id, m, text: m ? interpretation(id, m[0], r.findings) : `${FIXED[id]}: ${none}` }
  })
  return (
    // auto layout: the Frequency column is at least 320 px and grows to its tags (UNVALIDATED from a board note on the
    // rail next to pending confirmation never overflows); Interpretation takes the rest and ellipsises
    <table aria-label="Markers" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'auto' }}>
      <colgroup><col style={{ width: 64 }} /><col style={{ width: 320 }} /><col style={{ width: '100%' }} /></colgroup>
      <thead><tr><th style={TH} scope="col">Marker</th><th style={TH} scope="col">Frequency</th><th style={TH} scope="col">Interpretation</th></tr></thead>
      <tbody>
        {rows.map(({ id, m, text }) => (
          <tr key={id}>
            <td className="mono" style={TD}>{id}</td>
            <td className="mono" style={{ ...TD, maxWidth: 'none', overflow: 'visible' }}>
              {m ? <>{fmtEng(m[0], 'Hz')}<span style={{ color: 'var(--muted)', marginLeft: 10 }}>{fmtEng(m[1], 'Ω')}</span><Tags tags={tags} />{pending && <Pending />}</> : DASH}
            </td>
            <td style={{ ...TD, color: 'var(--text-2)' }} title={text}>{text}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** `300–320 pH` (one unit when both share it), or the one value when all agree. */
function hRange(vs: readonly number[]): string {
  const lo = Math.min(...vs), hi = Math.max(...vs)
  const a = eng(lo, 'H'), b = eng(hi, 'H')
  if (a === b) return a
  const pa = engParts(lo, 'H'), pb = engParts(hi, 'H')
  return pa.unit === pb.unit ? `${pa.num}–${b}` : `${a}–${b}`
}

/**
 * The Mount L cell of a decap group (R7): the computed mounting L the PDN uses (`computed`), parts on the flat default
 * with their reasons (`fallback`), or `not used` when a total ESL override wins; the tooltip has the parts and the
 * validation state.
 */
function mountCell(g: DecapGroup, r: PdnResult, totalOverride: boolean, switchOn: boolean): { text: string; title: string } {
  const recs = (r.mounts ?? []).filter((m) => m.group === g.name)
  const valid = r.mount_validated && !r.mount_validated[0] ? [`computed mounting L unconfirmed: its validation cases fail: ${r.mount_validated[1]}`] : []
  const parts = recs.map((m) => (m.error ? `${m.ref}: ${m.error} (flat 0.3 nH)` : `${m.ref} ${eng(m.mount_h!, 'H')}${m.mean_of_group ? ' (group mean used)' : ''}`))
  if (totalOverride) {
    return { text: recs.length ? 'not used' : '—', title: ['a total ESL override wins: the computed mount is not used', ...parts.map((x) => `computed: ${x}`)].join('\n') }
  }
  if (!switchOn || g.esl_body === null || !g.mounts.length) {
    return { text: '—', title: switchOn ? 'no mounting L for this bank (not on the board)' : 'Use computed mounting L is off: the ESL includes the flat 0.3 nH mount' }
  }
  const fell = recs.filter((m) => m.error !== null)
  const all = fell.length > 0 && fell.length === recs.length
  // the range is of the computed mounts only: a fallback's flat 0.3 nH is counted, not ranged in
  const computed = recs.length ? recs.flatMap((m) => (m.error === null && m.mount_h !== null ? [m.mount_h] : [])) : g.mounts
  const text = all || !computed.length ? `${eng(0.3e-9, 'H')} fallback`
    : `${hRange(computed)}${fell.length ? ` · ${fell.length} fallback` : ' computed'}`
  return { text, title: [...parts, ...valid].join('\n') }
}

/** The Body ESL cell (R7): the group's body ESL of one part, entered and confirmed here as a user `esl_body_h` override. */
function BodyEslCell({ g, style }: { g: DecapGroup; style: React.CSSProperties }) {
  const store = useAppStore()
  const { rail, activeRail } = useApp(useShallow((s) => ({ rail: s.project?.rails[s.activeRail], activeRail: s.activeRail })))
  const given = rail?.decap?.find((o) => o.name === g.name)?.esl_body_h
  const shown = typeof given === 'number' ? given : g.esl_body
  const committed = shown === null ? '' : String(Number((shown * 1e12).toPrecision(3)))
  const [draft, setDraft] = useState<string | null>(null)
  const text = draft ?? committed
  const v = Number(text.trim())
  const bad = text.trim() === '' || !Number.isFinite(v) || v <= 0
  const write = (h: number) => {
    if (!rail) return
    store.getState().updateRail(activeRail, { decap: withDecapOverride(rail.decap, g.name, { esl_body_h: h }) }) // stale: the user re-runs
  }
  const commit = () => {
    if (draft === null || bad) return
    if (draft.trim() !== committed) write(v * 1e-12)
    setDraft(null)
  }
  const pending = g.unconfirmed_fields.includes('esl_body')
  return (
    <td className="mono" data-pending={String(pending)} style={{ ...style, overflow: 'visible' }}
      title={pending ? 'body ESL pending confirmation (package-table default): type the datasheet value or confirm it' : 'body ESL confirmed'}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
        <input aria-label={`Body ESL pH of ${g.name}`} aria-invalid={draft !== null && bad ? true : undefined} value={text} spellCheck={false}
          style={{
            width: 40, height: 18, padding: '0 3px', boxSizing: 'border-box', background: '#141619', border: '1px solid',
            borderColor: draft !== null && bad ? 'var(--fail)' : '#343941', borderRadius: 3, color: pending ? 'var(--warn)' : 'var(--text)', font: '11px var(--font-mono)',
          }}
          onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit() }} />
        <span style={{ color: 'var(--muted)' }}>pH</span>
        {pending && g.esl_body !== null && (
          <button type="button" className="ib" aria-label={`Confirm body ESL of ${g.name}`} title="Confirm this body ESL (writes it as a user value)"
            style={{ width: 16, height: 16, fontSize: 11 }} onClick={() => write(typeof given === 'number' ? given : g.esl_body!)}>✓</button>
        )}
      </span>
    </td>
  )
}

function DecapTable({ r }: { r: PdnResult }) {
  const names = Object.keys(r.z_elem)
  const vrmPending = r.unconfirmed.includes('VRM model')
  const forRail = useApp((s) => s.pdn.forRail)
  const switchOn = !!forRail?.computed_mount_l
  const source = (confirmed: boolean, text: string) => (
    <span style={{ color: confirmed ? 'var(--ok)' : 'var(--warn)' }}>{text} · {confirmed ? 'confirmed' : 'pending confirmation'}</span>
  )
  // each value cell carries its field's confirmation (data-pending), so a pending field reads as such on its own
  const cell = (g: DecapGroup, field: string, content: React.ReactNode, title?: string, key?: string) => {
    const pending = g.unconfirmed_fields.includes(field)
    return (
      <td key={key ?? field} className="mono" data-pending={String(pending)} style={{ ...TD, ...(pending ? { color: 'var(--warn)' } : {}) }}
        title={[title, pending ? `${field}: pending confirmation` : undefined].filter(Boolean).join('\n') || undefined}>{content}</td>
    )
  }
  return (
    <table aria-label="Decap banks" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
      <colgroup>
        <col /><col style={{ width: 44 }} /><col style={{ width: 84 }} /><col style={{ width: 80 }} /><col style={{ width: 104 }} />
        <col style={{ width: 104 }} /><col style={{ width: 132 }} /><col style={{ width: 60 }} /><col style={{ width: '22%' }} />
      </colgroup>
      <thead><tr>{['Decap bank', 'Qty', 'C', 'ESR', 'ESL', 'Body ESL', 'Mount L', 'Derate', 'Model source'].map((h) => <th key={h} style={TH} scope="col">{h}</th>)}</tr></thead>
      <tbody>
        {names.includes('VRM') && (
          <tr>
            <td style={TD}><Swatch c={bankColour(names, 'VRM')} />VRM output</td>
            <td className="mono" style={TD}>1</td>
            {[0, 1, 2, 3, 4, 5].map((k) => <td key={k} className="mono" style={TD}>{DASH}</td>)}
            <td style={TD}>{source(!vrmPending, 'VRM model')}</td>
          </tr>
        )}
        {r.decaps.map((g) => {
          // a total ESL override (`esl_h`) wins over body + mount, with the switch on or off
          const totalOverride = !!forRail?.decap?.some((o) => o.name === g.name && 'esl_h' in o)
          const m = mountCell(g, r, totalOverride, switchOn)
          return (
            <tr key={g.name}>
              <td style={TD} title={g.refs.join(', ')}><Swatch c={bankColour(names, g.name)} />{g.name}</td>
              <td className="mono" style={TD}>{String(g.n)}</td>
              {cell(g, 'c', eng(g.c, 'F'))}
              {cell(g, 'esr', eng(g.esr, 'Ω'))}
              {cell(g, 'esl', totalOverride ? <>{eng(g.esl, 'H')}<span style={{ color: 'var(--muted)' }}> override</span></> : eng(g.esl, 'H'),
                totalOverride ? 'total ESL given by the project: it wins over body ESL + mounting L' : g.esl_body !== null ? 'effective ESL per part: body ESL + mounting L, parts in parallel' : undefined)}
              {g.esl_body !== null
                ? <BodyEslCell g={g} style={TD} />
                : <td className="mono" data-pending="false" style={TD} title={totalOverride ? 'a total ESL override wins' : m.title}>—</td>}
              {cell(g, 'mount', m.text, m.title)}
              {cell(g, 'derate', `${Math.round(g.derate * 100)} %`)}
              <td style={TD} title={g.unconfirmed_fields.length ? `unconfirmed: ${g.unconfirmed_fields.join(', ')}` : undefined}>{source(g.confirmed, g.source)}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
const Swatch = ({ c }: { c: string }) => <span style={{ display: 'inline-block', width: 3, height: 12, background: c, marginRight: 8, verticalAlign: -2 }} />

function TableStrip({ r, tags }: { r: PdnResult; tags: string[] }) {
  const [tab, setTab] = useState<'markers' | 'banks' | 'effectiveness' | 'fullwave'>('markers')
  const tabs = [['markers', 'Markers'], ['banks', 'Decap banks'], ['effectiveness', 'Decap effectiveness'], ['fullwave', 'Full-wave check']] as const
  return (
    <div style={{ flex: '0 0 210px', height: 210, minHeight: 0, display: 'flex', flexDirection: 'column', borderTop: '1px solid var(--line)', background: 'var(--panel)' }}>
      <div role="tablist" style={{ display: 'flex', flex: '0 0 28px', borderBottom: '1px solid var(--line)' }}>
        {tabs.map(([id, label]) => (
          <button key={id} role="tab" className="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            style={{ height: 28, ...(tab === id ? { background: '#16181C', color: 'var(--text)' } : {}) }}>{label}</button>
        ))}
      </div>
      {/* the effectiveness tab keeps its caption fixed and scrolls its own table; the full-wave check scrolls each of its panes */}
      <div style={{ flex: '1 1 auto', minHeight: 0, overflow: tab === 'effectiveness' || tab === 'fullwave' ? 'hidden' : 'auto' }}>
        {tab === 'markers' ? <MarkersTable r={r} tags={tags} /> : tab === 'banks' ? <DecapTable r={r} />
          : tab === 'effectiveness' ? <DecapEffectiveness r={r} /> : <FullwavePanel r={r} />}
      </div>
    </div>
  )
}

// ---- right column ------------------------------------------------------------------------------------------------

function CursorCard({ r, idx, tags }: { r: PdnResult; idx: number | undefined; tags: string[] }) {
  const port = useShownPort(r)
  let body
  if (idx === undefined) {
    body = <><div className="mono" style={{ font: '500 20px var(--font-mono)', color: 'var(--text)' }}>Hover the plot</div><Sub>Left / Right steps one sample.</Sub></>
  } else {
    const f = r.f[idx], z = port.z[idx], d = z - r.z_target, inBand = f <= r.f_max
    body = (
      <>
        <div style={{ color: 'var(--muted)' }}>{fmtEng(f, 'Hz')}<span className="mono" style={{ marginLeft: 8 }}>{`|Z| at ${port.ref}`}</span></div>
        {/* wraps: a tag that does not fit beside |Z| goes to the next line rather than past the panel's edge */}
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', whiteSpace: 'nowrap' }}>
          <span className="mono" style={{ font: '500 20px var(--font-mono)', color: inBand && d > 0 ? 'var(--fail-text)' : 'var(--text)' }}>{fmtEng(z, 'Ω')}</span>
          <Tags tags={tags} />{pdnUnconfirmed(r) && <Pending />}
        </div>
        <Sub>{inBand ? `${fmtEng(Math.abs(d), 'Ω')} ${d > 0 ? 'over' : 'under'} target` : `above f_max ${fmtEng(r.f_max, 'Hz')}`}</Sub>
      </>
    )
  }
  return <Section title="Cursor" first><div style={{ padding: '10px 12px', minHeight: 70 }}>{body}</div></Section>
}
const Sub = ({ children }: { children: React.ReactNode }) => (
  <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-2)', marginTop: 3, whiteSpace: 'nowrap' }}>{children}</div>
)

function paintPlane(c: HTMLCanvasElement, m: { nx: number; ny: number; z: Float32Array }, colormap: Uint8Array) {
  c.width = m.nx; c.height = m.ny
  const ctx = c.getContext('2d')
  if (!ctx) return
  const { t } = scaleValues(m.z, 'linear')
  const img = ctx.createImageData(m.nx, m.ny)
  for (let i = 0; i < t.length; i++) {
    const o = i * 4
    if (Number.isNaN(t[i])) { img.data[o] = 15; img.data[o + 1] = 17; img.data[o + 2] = 20; img.data[o + 3] = 255; continue }
    const k = Math.round(t[i] * 255) * 4
    img.data[o] = colormap[k]; img.data[o + 1] = colormap[k + 1]; img.data[o + 2] = colormap[k + 2]; img.data[o + 3] = 255
  }
  ctx.putImageData(img, 0, 0)
}

/** One cavity's plane map: `cavity` `""` is the legacy model's single (rectangular) map, which names no ports. */
interface CavityMap {
  cavity: string; x0_mm: number; y0_mm: number; h_mm: number; nx: number; ny: number; z: Float32Array
  port_mm: [number, number]; z_port_ohm: number; ports_mm: { name: string; at_mm: [number, number] }[]
}
/** The maps of a `pdn.planemap` answer, one per cavity (decoded here); an engine without `maps` gives its one map. */
function cavityMaps(pm: PlaneMap): CavityMap[] {
  if (!pm.maps?.length) return [{ cavity: '', x0_mm: pm.x0_mm, y0_mm: pm.y0_mm, h_mm: pm.h_mm, nx: pm.nx, ny: pm.ny, z: pm.z, port_mm: pm.port_mm, z_port_ohm: pm.z_port_ohm, ports_mm: [] }]
  return pm.maps.map((m) => ({ ...m, z: decodeF32(m.z_ohm, m.nx * m.ny) }))
}

const MARK_PX = 3.6
const TURBO_BAR = lutGradient(COLORMAPS.turbo).replace('to top', 'to right')
/** Draw order of the port markers: loads on top. */
const MARK_ORDER: Record<string, number> = { decap: 0, unknown: 1, vrm: 2, load: 3 }

/**
 * A port on the plane map, by its kind in the result's ports (looked up by name): a decap a hollow circle, a load a
 * filled square (the sign-off load ringed), the VRM a triangle. `s` is the marker's half size in map cells.
 */
function PortMark({ name, kind, x, y, s, signoff }: { name: string; kind: PdnPort['kind'] | 'unknown'; x: number; y: number; s: number; signoff: boolean }) {
  const st = { vectorEffect: 'non-scaling-stroke' as const }
  let shape
  if (kind === 'decap') {
    shape = <><circle r={s} fill="none" stroke="#0B0C0E" strokeWidth={3.2} {...st} /><circle r={s} fill="none" stroke="#FFFFFF" strokeWidth={1.4} {...st} /></>
  } else if (kind === 'load') {
    shape = (
      <>
        <rect x={-s} y={-s} width={2 * s} height={2 * s} fill="#FFFFFF" stroke="#0B0C0E" strokeWidth={1.2} {...st} />
        {signoff && <rect x={-1.7 * s} y={-1.7 * s} width={3.4 * s} height={3.4 * s} fill="none" stroke="#FFFFFF" strokeWidth={1.2} {...st} />}
      </>
    )
  } else if (kind === 'vrm') {
    shape = <polygon points={`0,${-1.25 * s} ${1.15 * s},${0.85 * s} ${-1.15 * s},${0.85 * s}`} fill="#FFFFFF" stroke="#0B0C0E" strokeWidth={1.2} {...st} />
  } else {
    shape = <circle r={s * 0.5} fill="#FFFFFF" stroke="#0B0C0E" strokeWidth={1} {...st} />
  }
  return <g data-port={name} data-kind={kind} transform={`translate(${x} ${y})`}><title>{`${name} · ${kind}${signoff ? ' · sign-off' : ''}`}</title>{shape}</g>
}

function PlaneMapCard({ r, tags }: { r: PdnResult; tags: string[] }) {
  const { pm, error, cursorF } = useApp(useShallow((s) => ({ pm: s.planemap, error: s.planemapError, cursorF: s.cursorF })))
  const signoff = useShownPort(r).signoffRef
  const canvas = useRef<HTMLCanvasElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const [boxW, setBoxW] = useState(0)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setBoxW(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const maps = useMemo(() => (pm ? cavityMaps(pm) : []), [pm])
  const [cavity, setCavity] = useState<string | null>(null)
  const m = maps.find((x) => x.cavity === cavity) ?? maps[0]
  useEffect(() => { if (m && canvas.current) paintPlane(canvas.current, m, COLORMAPS.turbo) }, [m])
  // the colour scale spans the cells only: Z at the pads adds the via and pad branches, so it can exceed every cell and is not on the scale
  const range = useMemo(() => (m ? scaleValues(m.z, 'linear') : undefined), [m])
  const kinds = useMemo(() => new Map((r.ports ?? []).map((p) => [p.name, p.kind])), [r.ports])
  const placeholder = error ?? (cursorF === undefined ? 'Hover the plot to map the plane at that frequency.' : 'Computing the plane map…')
  const plane = !!m && m.cavity !== ''
  const at = (p: [number, number]): [number, number] => (m ? [(p[0] - m.x0_mm) / m.h_mm, (p[1] - m.y0_mm) / m.h_mm] : [0, 0])
  const cellPx = m ? Math.min((boxW || PLANE_H) / m.nx, PLANE_H / m.ny) : 1
  const s = MARK_PX / Math.max(cellPx, 1e-6)
  // the single-marker fallback is the legacy map's (cavity ''): a plane-model cavity draws its own ports, or none
  const marks = !m ? [] : m.cavity !== '' || m.ports_mm.length
    ? m.ports_mm.map((p) => ({ name: p.name, kind: kinds.get(p.name) ?? 'unknown' as const, at: at(p.at_mm) }))
      .sort((a, b) => MARK_ORDER[a.kind] - MARK_ORDER[b.kind])
    : [{ name: signoff, kind: 'load' as const, at: at(m.port_mm) }]
  return (
    <Section title="Plane map at cursor" right={<span title="|V| between the plates per 1 A into the sign-off port">|V| per 1 A</span>}>
      <div style={{ padding: '10px 12px' }}>
        <div ref={box} data-testid="planemap-box" style={{ position: 'relative', height: PLANE_H, background: '#0F1114', border: '1px solid var(--line)', boxSizing: 'border-box' }}>
          {m ? (
            <>
              <canvas ref={canvas} aria-label="Plane map" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'contain', imageRendering: 'auto' }} />
              <svg viewBox={`0 0 ${m.nx} ${m.ny}`} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', overflow: 'visible' }} role="img" aria-label="Plane outline and ports">
                <rect x={0} y={0} width={m.nx} height={m.ny} fill="none" stroke="#C9CFD8" strokeOpacity={.8} strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
                {marks.map((p) => <PortMark key={p.name} name={p.name} kind={p.kind} x={p.at[0]} y={p.at[1]} s={s} signoff={p.name === signoff} />)}
              </svg>
            </>
          ) : (
            <div style={{
              position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '0 12px', textAlign: 'center',
              color: error ? 'var(--warn)' : 'var(--muted)', fontSize: 11, lineHeight: 1.4, overflow: 'hidden',
            }}>{placeholder}</div>
          )}
        </div>
        {/* the colour bar (linear, turbo) with the two ends of its scale under it; the unit is in the section header */}
        <div aria-hidden="true" style={{ height: 5, marginTop: 4, borderRadius: 1, background: TURBO_BAR, opacity: m ? 1 : .35 }} />
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6, fontSize: 10.5, color: 'var(--muted)', marginTop: 3, whiteSpace: 'nowrap' }} className="mono">
          <span data-testid="planemap-lo" style={{ flexShrink: 0 }}>{range ? fmtEng(range.lo, 'Ω') : 'low'}{range && <CompactTags tags={tags} />}</span>
          <span data-testid="planemap-hi" style={{ flexShrink: 0 }}>{range ? fmtEng(range.hi, 'Ω') : 'high'}{range && <CompactTags tags={tags} />}</span>
        </div>
        <div style={{ margin: '6px 0 0', color: '#9AA2AD', lineHeight: 1.5, whiteSpace: 'nowrap', overflow: 'hidden', display: 'flex', flexDirection: 'column', gap: 2 }}>
          {plane && marks.length === 0 && <div>no port in this cavity</div>}
          {plane ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>Cavity</span>
              <select aria-label="Cavity" className="sel mono" value={m.cavity} style={{ height: 20, fontSize: 11, minWidth: 0 }}
                title="The plate pair whose voltage is mapped" onChange={(e) => setCavity(e.target.value)}>
                {maps.map((x) => <option key={x.cavity} value={x.cavity}>{x.cavity}</option>)}
              </select>
              <span className="mono" style={{ flexShrink: 0 }}>· {fmtEng(pm!.f_hz, 'Hz')}</span>
            </div>
          ) : (
            <div>rectangular approximation{pm && <span className="mono"> · {fmtEng(pm.f_hz, 'Hz')}</span>}</div>
          )}
          {m && (
            <div className="mono" data-nowrap style={{ display: 'flex', alignItems: 'baseline', whiteSpace: 'nowrap' }}
              title={plane ? '|Z| at the sign-off port\'s pads. Includes the via and pad branches, so it is not on the colour scale' : undefined}>
              <span>{plane ? `Z at the pads ${fmtEng(m.z_port_ohm, 'Ω')}` : `Z port ${fmtEng(m.z_port_ohm, 'Ω')}`}</span><CompactTags tags={tags} />
            </div>
          )}
        </div>
      </div>
    </Section>
  )
}

function ShareCard({ r, idx }: { r: PdnResult; idx: number | undefined }) {
  const signoff = useShownPort(r).signoffRef
  const names = Object.keys(r.z_elem)
  const rows = idx === undefined ? [] : Object.entries(r.share).map(([name, v]) => ({ name, v: v[idx] })).filter((x) => Number.isFinite(x.v)).sort((a, b) => b.v - a.v)
  const max = Math.max(...rows.map((x) => x.v), 1e-12)
  return (
    <Section title="Share of current at cursor" right={<span title="Current per A of load: |I part| per 1 A at the sign-off port">A/A at {signoff}</span>}>
      <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 7 }}>
        <div data-nowrap style={{ color: 'var(--muted)', fontSize: 10.5, lineHeight: 1.4, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
          title="Current per A of load: |I part| per 1 A at the sign-off port; can sum past 1 when parts ring against each other">
          <div>|I part| per 1 A at the load, {signoff}</div>
          <div>can sum past 1 when parts ring against each other</div>
        </div>
        {idx === undefined && <span style={{ color: 'var(--muted)' }}>Hover the plot.</span>}
        {rows.map(({ name, v }) => (
          <div key={name} data-testid="share-row" data-name={name} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, whiteSpace: 'nowrap' }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{name}</span>
              <span className="mono" style={{ color: 'var(--text-2)' }}>{v >= 10 ? v.toFixed(1) : v.toFixed(2)} A/A</span>
            </div>
            <div style={{ height: 5, background: '#24282E' }}><div style={{ height: 5, width: `${(v / max) * 100}%`, background: bankColour(names, name) }} /></div>
          </div>
        ))}
      </div>
    </Section>
  )
}

function DerivationCard({ r, tags }: { r: PdnResult; tags: string[] }) {
  // The rail as it was solved (I11): an edit after the run must not mix the new V with the old result's Z target.
  const current = useRail()
  const solved = useApp((s) => s.pdn.forRail)
  const rail = solved ?? current
  const v = rail?.voltage ?? 0, pct = rail?.ripple_pct ?? 0
  const row = (k: string, val: string, note?: string) => (
    <div style={{ display: 'flex', gap: 12, minHeight: 20, alignItems: 'baseline', whiteSpace: 'nowrap' }}>
      <span style={{ color: 'var(--muted)', flex: '0 0 96px' }}>{k}</span>
      <span className="mono" style={{ color: '#D4D8DE', flexShrink: 0 }}>{val}<CompactTags tags={tags} /></span>
      {note && <span className="mono" style={{ color: 'var(--muted)', fontSize: 10.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{note}</span>}
    </div>
  )
  return (
    <Section title="Target derivation">
      <div style={{ padding: '8px 12px' }}>
        {row('Rail', `${v.toFixed(3)} V`)}
        {row('Ripple budget', `${Number(pct.toPrecision(3))} % = ${eng(v * pct / 100, 'V')}`)}
        {row('Load step', eng(rail?.load_step_a ?? 0, 'A'))}
        {row('Z target', fmtEng(r.z_target, 'Ω'), 'V · ripple / ΔI')}
        {row('Valid to', fmtEng(r.f_max, 'Hz'), '(rail f_max)')}
      </div>
    </Section>
  )
}

// ---- view --------------------------------------------------------------------------------------------------------

function SetupState() {
  const { running, error, stale } = useApp(useShallow((s) => ({ running: s.running, error: s.pdn.error, stale: s.pdn.stale })))
  const store = useAppStore()
  const rail = useRail()
  void stale
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg)' }}>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, maxWidth: 420, textAlign: 'center' }}>
        <div style={{ color: 'var(--text)', fontSize: 13, fontWeight: 600 }}>No PDN impedance result</div>
        <div style={{ color: 'var(--muted)', lineHeight: 1.5 }}>
          {rail?.net ? `Z(f) of ${rail.net} at ${rail.port?.ref ?? 'the port'}: ${rail.voltage} V, ${rail.ripple_pct ?? '—'} % ripple, ${rail.load_step_a ?? '—'} A load step, to ${fmtEng(rail.fmax_hz ?? 0, 'Hz')}.` : 'Open a project with a rail to run the PDN analysis.'}
        </div>
        {error && <div style={{ color: 'var(--fail-text)', lineHeight: 1.4 }}>{error}</div>}
        <button type="button" className="btn" disabled={!!running || !rail?.net} onClick={() => void store.getState().runPdn()}>Run PDN</button>
      </div>
    </div>
  )
}

/** The PDN right column (mockup): cursor, plane map at the cursor, share of current, target derivation, run quality. Needs a result. */
export function PdnSide({ embedded }: { embedded?: boolean }) {
  const { result, cursorF } = useApp(useShallow((s) => ({ result: signoffPdn(s).result, cursorF: s.cursorF })))
  const tags = useProvenance()
  if (!result) return null
  const idx = cursorF === undefined ? undefined : nearestIndex(result.f, cursorF)
  return (
    <aside aria-label="PDN panel" className="nosb" style={{
      ...(embedded ? { flex: '0 0 300px' } : { height: '100%' }), minHeight: 0, overflowY: 'auto', overflowX: 'hidden',
      background: 'var(--panel)', borderLeft: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <CursorCard r={result} idx={idx} tags={tags} />
      <PlaneMapCard r={result} tags={tags} />
      <ShareCard r={result} idx={idx} />
      <DerivationCard r={result} tags={tags} />
      <RunQuality r={result} />
    </aside>
  )
}

/**
 * The one-time note of a project whose rails had no `plane_model` (they now run on the plane model): until Dismiss, which
 * records it in the project (`[view3d] plane_note_shown`).
 */
function PlaneModelNote() {
  const store = useAppStore()
  const rails = useApp((s) => s.planeModelDefaulted)
  if (!rails.length) return null
  return (
    <div role="note" aria-label="Plane model note" data-nowrap style={{
      flex: '0 0 26px', height: 26, boxSizing: 'border-box', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px 0 8px',
      background: 'var(--panel-head)', borderBottom: '1px solid var(--line)', borderLeft: '2px solid var(--accent)', color: '#D4D8DE',
      whiteSpace: 'nowrap', overflow: 'hidden',
    }}>
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>PDN numbers now come from the plane model; the legacy curve is shown for comparison</span>
      <span className="mono" style={{ color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{rails.join(', ')}</span>
      <div style={{ flex: '1 1 auto' }} />
      <button type="button" className="btn" style={{ height: 20, padding: '0 8px', flex: '0 0 auto' }} onClick={() => store.getState().markPlaneNoteShown()}>Dismiss</button>
    </div>
  )
}

/**
 * The PDN impedance tab: Z(f) plot linked to the plane map, markers and decap tables, and (with `side`, the default) its
 * own right column. The app puts <PdnSide> into the shell's right column instead (side={false}).
 */
export function PdnView({ side = true }: { side?: boolean }) {
  // the result that signs off: a full-wave check applied to it while current (its curve, markers and findings), else the 2D
  const result = useApp((s) => signoffPdn(s).result)
  const tags = useProvenance()
  if (!result) return <SetupState />
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', background: 'var(--bg)', whiteSpace: 'nowrap' }}>
      <div style={{ flex: '1 1 0', minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        <PlaneModelNote />
        <ZPlot result={result} tags={tags} />
        <TableStrip r={result} tags={tags} />
      </div>
      {side && <PdnSide embedded />}
    </div>
  )
}
