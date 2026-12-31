import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import type { SiCheck, SiEnd, SiPiece, SiResult, SiSection } from '../engine/types'
import { liveTag } from '../nets/status'
import { useApp } from '../store/context'
import { COUPLED, P, pieceZ, shownPick, targetsByNet } from '../store/si'
import { layerColor } from '../theme/layers'
import { KV, muted, Section } from './common'

export const SI_STATUS: Record<SiCheck['status'], { text: string; colour: string }> = {
  pass: { text: 'Pass', colour: 'var(--ok)' }, warn: { text: 'Pass, warning', colour: 'var(--warn)' },
  fail: { text: 'Fail', colour: 'var(--fail-text)' }, held: { text: 'Not signed off', colour: 'var(--warn)' },
}
const um = (v: number) => `${v >= 100 ? v.toFixed(0) : v.toFixed(1)} µm`
const body = { padding: '6px 12px 10px', display: 'flex', flexDirection: 'column', gap: 2 } as const
const note = { ...muted, fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const

/** The right column of the Signal integrity tab: the selected signal, the cut through the board under it, and every layer's delay. */
export function SiPanel() {
  const { run, pick, nets, geometry } = useApp(useShallow((s) => ({ run: s.siRun, pick: s.siPick, nets: s.selection.nets, geometry: s.geometry })))
  const r = run.result && run.forGeometry === geometry ? run.result : undefined
  const at = shownPick(r, pick, nets)
  const net = at?.net ?? nets.find((n) => r?.nets.some((x) => x.net === n))
  const piece = at ? r!.nets.find((n) => n.net === at.net)?.pieces[at.piece] : undefined
  const tag = liveTag(run)
  const right = r && tag ? <Tag text={tag} /> : undefined
  return (
    <aside aria-label="Right panel" className="nosb" style={{
      height: '100%', minHeight: 0, overflowY: 'auto', overflowX: 'hidden', background: 'var(--panel)', borderLeft: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <Section title="Signal" first right={right}>
        {r && net ? <Signal r={r} net={net} /> : (
          <div style={{ ...body, ...note }}>{r ? (nets.length ? 'This net is not part of the signal integrity set-up.' : 'Click a trace, or a row of the table below, to see its values.') : 'Set up the signals to check, then press Run.'}</div>
        )}
      </Section>
      <Section title="Cross-section" right={right}>
        {r && piece && piece[P.section] >= 0
          ? <Cut r={r} piece={piece} target={targetsByNet(run.forSpec).get(at!.net)} />
          : <div style={{ ...body, ...note }}>{r && net ? 'No cross-section was needed here: the trace lies in a pad.' : 'The cut through the board under the trace you click.'}</div>}
      </Section>
      {r && Object.keys(r.layer_delay_ps_mm).length > 0 && (
        <Section title="Delay per layer" right={right}>
          <div style={body}>
            <table aria-label="Delay per layer" style={{ borderCollapse: 'collapse', width: '100%' }}>
              <tbody>
                {Object.entries(r.layer_delay_ps_mm).map(([l, d]) => (
                  <tr key={l}>
                    <td style={{ padding: '2px 0' }}><span aria-hidden="true" style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, marginRight: 7, background: layerColor(l) }} />{l}</td>
                    <td className="mono" style={{ textAlign: 'right', color: '#D4D8DE' }}>{`${d.toFixed(3)} ps/mm`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div style={{ ...note, marginTop: 4 }}>The mean of your traces on each layer, for the delay per length in KiCad’s tuning profiles.</div>
          </div>
        </Section>
      )}
    </aside>
  )
}

function Signal({ r, net }: { r: SiResult; net: string }) {
  const spec = useApp((s) => s.siRun.forSpec)
  const checks = r.checks.filter((c) => c.nets.includes(net))
  const z = checks.find((c) => c.kind === 'impedance'), path = r.paths.find((p) => p.nets.includes(net))
  const t = targetsByNet(spec).get(net)
  // of a pair the paths of both halves are listed: this net's are those that run on it
  const ends = path?.ends.filter((e) => path.nets.length === 1 || e.steps.some((s) => s.net === net)) ?? []
  return (
    <div style={body}>
      <div className="mono" title={net} style={{ color: '#EEF1F4', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis' }}>{net}</div>
      {checks.map((c) => (
        <div key={`${c.kind}|${c.label}`} style={{ whiteSpace: 'normal', lineHeight: '15px' }}>
          <span style={{ color: SI_STATUS[c.status].colour, fontWeight: 600 }}>{SI_STATUS[c.status].text}</span>
          <span style={muted}>{` · ${c.label}`}</span>
          {[...c.held, ...c.warnings].map((h) => <div key={h} style={note}>{h}</div>)}
        </div>
      ))}
      {t && <KV label="Target">{`${t.ohm} Ω ${t.kind === 'diff' ? 'diff ' : ''}±${t.tol_pct} %`}</KV>}
      {z && z.z_min !== null && <KV label="Impedance" solved>{`${z.z_min.toFixed(1)} to ${z.z_max!.toFixed(1)} Ω`}</KV>}
      {z && z.skew_ps !== null && <KV label="Pair skew" solved>{`${z.skew_ps.toFixed(2)} ps${t?.skew_ps !== undefined ? ` (max ${t.skew_ps})` : ''}`}</KV>}
      {ends.map((e) => <End key={`${e.start}|${e.end}`} e={e} />)}
      {path?.unreached.map((u) => <div key={u.pin} style={{ ...note, color: 'var(--warn)' }}>{`${u.pin} was not reached: ${u.why}`}</div>)}
    </div>
  )
}

function End({ e }: { e: SiEnd }) {
  return (
    <div style={{ marginTop: 6 }}>
      <div className="mono" style={{ color: '#AEB5BF', overflow: 'hidden', textOverflow: 'ellipsis' }}>{`${e.start} → ${e.end}`}</div>
      <KV label="Delay" solved>{`${e.delay_ps.toFixed(1)} ps${e.package_ps ? `, ${e.package_ps.toFixed(1)} in packages` : ''}`}</KV>
      <KV label="Length">{`${e.length_mm.toFixed(3)} mm${e.vias_mm ? `, ${e.vias_mm.toFixed(2)} in vias` : ''}`}</KV>
      {Object.entries(e.by_layer_mm).map(([l, mm]) => <KV key={l} label={`  ${l}`}>{`${mm.toFixed(3)} mm`}</KV>)}
      {e.stubs.map((s, i) => <KV key={i} label="Stub">{`${s.length_mm.toFixed(2)} mm at (${s.at_mm[0].toFixed(1)}, ${s.at_mm[1].toFixed(1)})`}</KV>)}
    </div>
  )
}

function Cut({ r, piece, target }: { r: SiResult; piece: SiPiece; target: ReturnType<typeof targetsByNet> extends Map<string, infer T> ? T | undefined : never }) {
  const s = r.sections[piece[P.section]], own = piece[P.own], layer = r.layers[piece[P.layer]]
  const z = pieceZ(piece, target), off = z !== null && target ? (z / target.ohm - 1) * 100 : null
  const beside = (piece[P.flags] & COUPLED) !== 0 && s.signals.length > 1
  return (
    <div style={body}>
      <CutDrawing s={s} own={own} colour={layerColor(layer)} />
      <KV label="Layer">{layer}</KV>
      {beside && <KV label="As a pair" solved>{piece[P.zDiff] === null ? '—' : `${piece[P.zDiff]!.toFixed(1)} Ω differential`}</KV>}
      <KV label="Alone" solved>{`${s.z0[own].toFixed(1)} Ω to the plane`}</KV>
      {off !== null && <KV label="Off target" solved>{<span style={{ color: Math.abs(off) > target!.tol_pct ? 'var(--fail-text)' : 'var(--ok)' }}>{`${off >= 0 ? '+' : '−'}${Math.abs(off).toFixed(1)} %`}</span>}</KV>}
      <KV label="εr effective" solved>{s.eps_eff[own].toFixed(3)}</KV>
      <KV label="Per metre" solved>{`${s.c_pf_m[own][own].toFixed(1)} pF, ${s.l_nh_m[own][own].toFixed(0)} nH`}</KV>
      <KV label="Mesh" solved>{<span style={{ color: s.converged ? 'var(--ok)' : 'var(--fail-text)' }}>{`${s.converged ? '✓ settled' : '✗ not settled'} · ${(s.delta * 100).toFixed(2)} % left`}</span>}</KV>
    </div>
  )
}

type Rect = [number, number, number, number]
const overlaps = (a: Rect, b: Rect) => a[0] < b[2] && b[0] < a[2]

/** The cut to scale, in µm: copper, dielectrics and solder mask around the trace, with the sizes that set its impedance. */
export function CutDrawing({ s, own, colour }: { s: SiSection; own: number; colour: string }) {
  const me = s.signals[own], all = [...s.signals, ...s.refs]
  const below = s.refs.filter((r) => r[1] >= me[3] - 0.01 && overlaps(r, me)).sort((a, b) => a[1] - b[1])[0]
  const above = s.refs.filter((r) => r[3] <= me[1] + 0.01 && overlaps(r, me)).sort((a, b) => b[3] - a[3])[0]
  const partner = s.signals.find((_, i) => i !== own)
  const coat = Math.max(0, ...s.coats.map((c) => c[1]))
  const sx0 = Math.min(...s.signals.map((r) => r[0])), sx1 = Math.max(...s.signals.map((r) => r[2]))
  let z0 = Math.min(me[1] - coat, above ? above[1] : Infinity, ...s.signals.map((r) => r[1] - coat)), z1 = Math.max(me[3] + coat, below ? below[3] : -Infinity)
  const margin = Math.max(z1 - z0, me[2] - me[0]) * 0.9
  const x0 = sx0 - margin, x1 = sx1 + margin
  const pad = (z1 - z0) * 0.12
  z0 -= pad; z1 += pad
  const W = 256, k = W / (x1 - x0), H = Math.max(60, Math.min(190, (z1 - z0) * k)), kz = H / (z1 - z0) // flat stacks are stretched in height, never squeezed out of sight
  const X = (x: number) => (x - x0) * k, Z = (z: number) => (z - z0) * kz
  const box = (r: Rect) => ({ x: X(Math.max(r[0], x0)), y: Z(Math.max(r[1], z0)), width: Math.max(0, X(Math.min(r[2], x1)) - X(Math.max(r[0], x0))), height: Math.max(0, Z(Math.min(r[3], z1)) - Z(Math.max(r[1], z0))) })
  const mid = X((me[0] + me[2]) / 2)
  const label = { fill: '#EEF1F4', fontSize: 10, fontFamily: 'var(--font-mono)', paintOrder: 'stroke', stroke: 'rgba(0,0,0,.75)', strokeWidth: 3 } as const
  const gap = partner && (partner[0] >= me[2] ? partner[0] - me[2] : me[0] - partner[2])
  const gapX = partner && X(partner[0] >= me[2] ? (partner[0] + me[2]) / 2 : (partner[2] + me[0]) / 2)
  const toScale = Math.abs(kz / k - 1) < 0.02
  const text = [`trace ${um(me[2] - me[0])} wide, ${um(me[3] - me[1])} thick`, gap !== undefined && `gap ${um(gap)}`, above && `${um(me[1] - above[3])} to the plane above`, below && `${um(below[1] - me[3])} to the plane below`].filter(Boolean).join(', ')
  return (
    <figure style={{ margin: '0 0 6px' }}>
      <svg role="img" aria-label={`Cross-section: ${text}`} viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', display: 'block', background: '#0E1013', border: '1px solid var(--line)', borderRadius: 3 }}>
        {s.slabs.map(([a, b, e], i) => {
          const r = box([x0, a, x1, b])
          return r.height > 0 && (
            <g key={i}>
              <rect {...r} fill={i % 2 ? '#24403A' : '#1F3833'} />
              {r.height > 13 && <text x={5} y={r.y + r.height / 2 + 3.5} {...label} fill="#A9C6BC">{`εr ${e}`}</text>}
            </g>
          )
        })}
        {s.coats.map(([z, t, , up], i) => (
          <g key={`c${i}`} fill="#1E7A4A" opacity={0.75}>
            <rect {...box(up ? [x0, z - t, x1, z] : [x0, z, x1, z + t])} />
            {all.filter((r) => Math.abs((up ? r[3] : r[1]) - z) < 0.5).map((r, j) => <rect key={j} {...box([r[0] - t, r[1] - (up ? t : 0), r[2] + t, r[3] + (up ? 0 : t)])} />)}
          </g>
        ))}
        {s.refs.map((r, i) => {
          // a solid plane is a line in the calculation, as no field reaches past it: drawn with a little thickness, away from the trace
          const b = box(r), h = Math.max(b.height, 5)
          return <rect key={`r${i}`} {...b} y={r[1] >= me[3] ? b.y : b.y + b.height - h} height={h} fill="#9C8456" />
        })}
        {s.signals.map((r, i) => <rect key={`s${i}`} {...box(r)} fill={colour} opacity={i === own ? 1 : 0.65} stroke={i === own ? '#FFFFFF' : 'none'} strokeWidth={1} />)}
        {/* with a plane above, its distance stands to the right of the middle: the width goes to the left */}
        <text x={above ? mid - 5 : mid} y={Math.max(10, Z(me[1]) - 5)} textAnchor={above ? 'end' : 'middle'} {...label}>{um(me[2] - me[0])}</text>
        {gap !== undefined && <text x={gapX} y={Math.min(H - 3, Z(me[3]) + 12)} textAnchor="middle" {...label}>{um(gap)}</text>}
        {([below && [me[3], below[1]], above && [above[3], me[1]]] as const).map((v, i) => v && Z(v[1]) - Z(v[0]) > 14 && (
          <g key={`h${i}`}>
            <line x1={mid} x2={mid} y1={Z(v[0])} y2={Z(v[1])} stroke="#EEF1F4" strokeDasharray="3 2" />
            <text x={mid + 5} y={(Z(v[0]) + Z(v[1])) / 2 + (gap !== undefined ? 8 : 3.5)} {...label}>{um(v[1] - v[0])}</text>
          </g>
        ))}
      </svg>
      <figcaption style={{ ...note, marginTop: 3 }}>{`${text}${toScale ? '' : '. Height not to scale'}.`}</figcaption>
    </figure>
  )
}
