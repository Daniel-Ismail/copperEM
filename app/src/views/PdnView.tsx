import { useEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { COLORMAPS, formatTick, scaleValues } from '../board/colormaps'
import { Pending as PendingTag, Tag } from '../board/overlays/Tag'
import type { DecapGroup, Finding, PdnResult } from '../engine/types'
import { eng } from '../format'
import { Section, useRail } from '../panels/common'
import { fmtEng, nearestIndex } from '../plots/axes'
import { ZPlot, bankColour } from '../plots/ZPlot'
import { compactTags, pdnTags, pdnUnconfirmed } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import type { PlaneMap } from '../store/store'

const PLANE_H = 128
const DASH = <span style={{ color: '#6A717B' }}>—</span>

/** The provenance pills of every solved |Z| on this tab (R32): STALE when the result is stale, UNVALIDATED on an unvalidated warning. */
function useProvenance(): string[] {
  return useApp(useShallow((s) => pdnTags(s.pdn)))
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

function DecapTable({ r }: { r: PdnResult }) {
  const names = Object.keys(r.z_elem)
  const vrmPending = r.unconfirmed.includes('VRM model')
  const source = (confirmed: boolean, text: string) => (
    <span style={{ color: confirmed ? 'var(--ok)' : 'var(--warn)' }}>{text} · {confirmed ? 'confirmed' : 'pending confirmation'}</span>
  )
  const cells = (g: DecapGroup) => [
    String(g.n), eng(g.c, 'F'), eng(g.esr, 'Ω'), eng(g.esl, 'H'), `${Math.round(g.derate * 100)} %`,
  ]
  return (
    <table aria-label="Decap banks" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
      <colgroup><col /><col style={{ width: 52 }} /><col style={{ width: 96 }} /><col style={{ width: 90 }} /><col style={{ width: 90 }} /><col style={{ width: 70 }} /><col style={{ width: '28%' }} /></colgroup>
      <thead><tr>{['Decap bank', 'Qty', 'C', 'ESR', 'ESL', 'Derate', 'Model source'].map((h) => <th key={h} style={TH} scope="col">{h}</th>)}</tr></thead>
      <tbody>
        {names.includes('VRM') && (
          <tr>
            <td style={TD}><Swatch c={bankColour(names, 'VRM')} />VRM output</td>
            <td className="mono" style={TD}>1</td><td className="mono" style={TD}>{DASH}</td><td className="mono" style={TD}>{DASH}</td>
            <td className="mono" style={TD}>{DASH}</td><td className="mono" style={TD}>{DASH}</td>
            <td style={TD}>{source(!vrmPending, 'VRM model')}</td>
          </tr>
        )}
        {r.decaps.map((g) => (
          <tr key={g.name}>
            <td style={TD} title={g.refs.join(', ')}><Swatch c={bankColour(names, g.name)} />{g.name}</td>
            {cells(g).map((c, i) => <td key={i} className="mono" style={TD}>{c}</td>)}
            <td style={TD} title={g.unconfirmed_fields.length ? `unconfirmed: ${g.unconfirmed_fields.join(', ')}` : undefined}>{source(g.confirmed, g.source)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
const Swatch = ({ c }: { c: string }) => <span style={{ display: 'inline-block', width: 3, height: 12, background: c, marginRight: 8, verticalAlign: -2 }} />

function TableStrip({ r, tags }: { r: PdnResult; tags: string[] }) {
  const [tab, setTab] = useState<'markers' | 'banks'>('markers')
  const tabs = [['markers', 'Markers'], ['banks', 'Decap banks']] as const
  return (
    <div style={{ flex: '0 0 210px', height: 210, minHeight: 0, display: 'flex', flexDirection: 'column', borderTop: '1px solid var(--line)', background: 'var(--panel)' }}>
      <div role="tablist" style={{ display: 'flex', flex: '0 0 28px', borderBottom: '1px solid var(--line)' }}>
        {tabs.map(([id, label]) => (
          <button key={id} role="tab" className="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            style={{ height: 28, ...(tab === id ? { background: '#16181C', color: 'var(--text)' } : {}) }}>{label}</button>
        ))}
      </div>
      <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto' }}>{tab === 'markers' ? <MarkersTable r={r} tags={tags} /> : <DecapTable r={r} />}</div>
    </div>
  )
}

// ---- right column ------------------------------------------------------------------------------------------------

function CursorCard({ r, idx, tags }: { r: PdnResult; idx: number | undefined; tags: string[] }) {
  let body
  if (idx === undefined) {
    body = <><div className="mono" style={{ font: '500 20px var(--font-mono)', color: 'var(--text)' }}>Hover the plot</div><Sub>Left / Right steps one sample.</Sub></>
  } else {
    const f = r.f[idx], z = r.z[idx], d = z - r.z_target, inBand = f <= r.f_max
    body = (
      <>
        <div style={{ color: 'var(--muted)' }}>{fmtEng(f, 'Hz')}</div>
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

function paintPlane(c: HTMLCanvasElement, pm: PlaneMap, colormap: Uint8Array) {
  c.width = pm.nx; c.height = pm.ny
  const ctx = c.getContext('2d')
  if (!ctx) return
  const { t } = scaleValues(pm.z, 'linear')
  const img = ctx.createImageData(pm.nx, pm.ny)
  for (let i = 0; i < t.length; i++) {
    const o = i * 4
    if (Number.isNaN(t[i])) { img.data[o] = 15; img.data[o + 1] = 17; img.data[o + 2] = 20; img.data[o + 3] = 255; continue }
    const k = Math.round(t[i] * 255) * 4
    img.data[o] = colormap[k]; img.data[o + 1] = colormap[k + 1]; img.data[o + 2] = colormap[k + 2]; img.data[o + 3] = 255
  }
  ctx.putImageData(img, 0, 0)
}

function PlaneMapCard({ tags }: { tags: string[] }) {
  const { pm, error, cursorF } = useApp(useShallow((s) => ({ pm: s.planemap, error: s.planemapError, cursorF: s.cursorF })))
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => { if (pm && canvas.current) paintPlane(canvas.current, pm, COLORMAPS.turbo) }, [pm])
  const range = useMemo(() => (pm ? scaleValues(pm.z, 'linear') : undefined), [pm])
  const placeholder = error ?? (cursorF === undefined ? 'Hover the plot to map the plane at that frequency.' : 'Computing the plane map…')
  const w = pm ? pm.nx * pm.h_mm : 0, hh = pm ? pm.ny * pm.h_mm : 0
  return (
    <Section title="Plane map at cursor">
      <div style={{ padding: '10px 12px' }}>
        <div data-testid="planemap-box" style={{ position: 'relative', height: PLANE_H, background: '#0F1114', border: '1px solid var(--line)', boxSizing: 'border-box' }}>
          {pm ? (
            <>
              <canvas ref={canvas} aria-label="Plane map" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'contain', imageRendering: 'auto' }} />
              <svg viewBox={`0 0 ${pm.nx} ${pm.ny}`} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }} role="img" aria-label="Plane outline and port">
                <rect x={0} y={0} width={pm.nx} height={pm.ny} fill="none" stroke="#C9CFD8" strokeOpacity={.8} strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
                <g data-port transform={`translate(${((pm.port_mm[0] - pm.x0_mm) / w) * pm.nx} ${((pm.port_mm[1] - pm.y0_mm) / hh) * pm.ny})`}>
                  <circle r={Math.max(1.6, pm.nx / 40)} fill="#0B0C0E" stroke="#FFFFFF" strokeWidth={1.4} vectorEffect="non-scaling-stroke" />
                </g>
              </svg>
            </>
          ) : (
            <div style={{
              position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '0 12px', textAlign: 'center',
              color: error ? 'var(--warn)' : 'var(--muted)', fontSize: 11, lineHeight: 1.4, overflow: 'hidden',
            }}>{placeholder}</div>
          )}
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 6, fontSize: 10.5, color: 'var(--muted)', marginTop: 4, whiteSpace: 'nowrap' }} className="mono">
          <span data-testid="planemap-lo" style={{ flexShrink: 0 }}>{range ? fmtEng(range.lo, 'Ω') : 'low'}{range && <CompactTags tags={tags} />}</span>
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>per 1 A at the port</span>
          <span data-testid="planemap-hi" style={{ flexShrink: 0 }}>{range ? fmtEng(range.hi, 'Ω') : 'high'}{range && <CompactTags tags={tags} />}</span>
        </div>
        <div style={{ margin: '6px 0 0', color: '#9AA2AD', lineHeight: 1.5, whiteSpace: 'nowrap', overflow: 'hidden' }}>
          <div>rectangular approximation{pm && <span className="mono"> · {fmtEng(pm.f_hz, 'Hz')}</span>}</div>
          {pm && <div className="mono">Z port {fmtEng(pm.z_port_ohm, 'Ω')}<Tags tags={tags} /></div>}
        </div>
      </div>
    </Section>
  )
}

function ShareCard({ r, idx }: { r: PdnResult; idx: number | undefined }) {
  const names = Object.keys(r.z_elem)
  const rows = idx === undefined ? [] : Object.entries(r.share).map(([name, v]) => ({ name, v: v[idx] })).filter((x) => Number.isFinite(x.v)).sort((a, b) => b.v - a.v)
  const max = Math.max(...rows.map((x) => x.v), 1e-12)
  return (
    <Section title="Share of current at cursor">
      <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 7 }}>
        <div style={{ color: 'var(--muted)', fontSize: 10.5, lineHeight: 1.4, whiteSpace: 'normal' }}>|I element| / |I port|; above 100 % near anti-resonance, where current circulates between elements</div>
        {idx === undefined && <span style={{ color: 'var(--muted)' }}>Hover the plot.</span>}
        {rows.map(({ name, v }) => (
          <div key={name} data-testid="share-row" data-name={name} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, whiteSpace: 'nowrap' }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{name}</span>
              <span className="mono" style={{ color: 'var(--text-2)' }}>{(v * 100).toFixed(v >= 0.995 ? 0 : 1)} %</span>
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

/** The PDN right column (mockup): cursor, plane map at the cursor, share of current, target derivation. Needs a result. */
export function PdnSide({ embedded }: { embedded?: boolean }) {
  const { result, cursorF } = useApp(useShallow((s) => ({ result: s.pdn.result, cursorF: s.cursorF })))
  const tags = useProvenance()
  if (!result) return null
  const idx = cursorF === undefined ? undefined : nearestIndex(result.f, cursorF)
  return (
    <aside aria-label="PDN panel" className="nosb" style={{
      ...(embedded ? { flex: '0 0 300px' } : { height: '100%' }), minHeight: 0, overflowY: 'auto', overflowX: 'hidden',
      background: 'var(--panel)', borderLeft: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <CursorCard r={result} idx={idx} tags={tags} />
      <PlaneMapCard tags={tags} />
      <ShareCard r={result} idx={idx} />
      <DerivationCard r={result} tags={tags} />
    </aside>
  )
}

/**
 * The PDN impedance tab: Z(f) plot linked to the plane map, markers and decap tables, and (with `side`, the default) its
 * own right column. The app puts <PdnSide> into the shell's right column instead (side={false}).
 */
export function PdnView({ side = true }: { side?: boolean }) {
  const result = useApp((s) => s.pdn.result)
  const tags = useProvenance()
  if (!result) return <SetupState />
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', background: 'var(--bg)', whiteSpace: 'nowrap' }}>
      <div style={{ flex: '1 1 0', minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        <ZPlot result={result} tags={tags} />
        <TableStrip r={result} tags={tags} />
      </div>
      {side && <PdnSide embedded />}
    </div>
  )
}
