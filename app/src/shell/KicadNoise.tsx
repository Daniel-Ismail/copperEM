import { useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { Crosstalk, Emission, NoiseInputs, TraceResult } from '../engine/types'
import { Hint } from '../panels/Hint'
import type { HintKey } from '../panels/hints'
import { useApp, useAppStore } from '../store/context'
import { progressText } from '../store/si'
import { TRACE_MAP } from '../store/store'
import { body, help, rowStyle } from './KicadFixes'
import { Row, short } from './KicadTrace'

const MOST = 5, LEAST_PCT = 0.1 // rows shown, and the coupling below which a neighbour is only counted
const pct = (x: number) => `${x.toFixed(x < 1 ? 2 : 1)} %`
const time = (ps: number) => (ps < 1000 ? `${ps.toFixed(0)} ps` : `${(ps / 1000).toFixed(2)} ns`)

/** What the traces beside the clicked one couple into it. Shown, never judged: what the receiver takes is not on the board. */
export function CrosstalkPart({ disabled, stale }: { disabled: boolean; stale: boolean }) {
  const store = useAppStore()
  const { run, map, rise, progress } = useApp(useShallow((a) => ({ run: a.traceRun.crosstalk, progress: a.traceRun.progress, map: a.kicadMap, rise: a.noiseInputs[a.traceRun.result?.net ?? '']?.neighbour_rise_ps })))
  const x = run?.result, shown = map.layer === TRACE_MAP && map.fix?.startsWith('beside ') ? map.fix : null
  const strong = x?.neighbours.map((n, k) => ({ n, k })).filter(({ n }) => Math.max(n.near_pct, n.far_pct ?? 0) >= LEAST_PCT) ?? [], more = (x?.neighbours.length ?? 0) - Math.min(strong.length, MOST)
  return (
    <section aria-label="Crosstalk" style={stale ? { color: 'var(--muted)' } : undefined}>
      <div className="ph">Crosstalk into this trace</div>
      {run?.busy && <div role="status" style={{ ...body, ...help }}>{x ? 'Calculating…' : progressText(progress)}</div>}
      {run?.error && <div role="alert" style={{ ...body, color: 'var(--warn)' }}>{run.error}</div>}
      {x && strong.slice(0, MOST).map(({ n, k }) => {
        const id = `beside ${n.nets.join(' ')}`
        return (
          <button key={id} type="button" disabled={disabled || run?.busy} aria-pressed={shown === id} title="Show where on the layout" style={rowStyle(shown === id)} onClick={() => { void store.getState().showNeighbour(k) }}>
            <Row name={n.nets.map(short).join(' / ')} value={n.far_pct === null ? `up to ${pct(n.near_pct)}` : pct(Math.max(n.near_pct, n.far_pct))} />
            <div style={help}>{`${n.gap_mm > 0 ? `${n.gap_mm.toFixed(2)} mm away` : 'Over or under it'} on ${n.layers.join(', ')}, beside it for ${n.length_mm.toFixed(1)} mm. ${ends(n)}`}</div>
          </button>
        )
      })}
      <div style={body}>
        {x && !strong.length && <div style={{ marginBottom: 6 }}>No other trace couples more than {LEAST_PCT} % into it.</div>}
        {x && strong.length > 0 && more > 0 && <div style={{ ...help, marginBottom: 6 }}>{`${more} more, weaker.`}</div>}
        {x && x.left_out_mm > 0 && <div style={{ color: 'var(--warn)', marginBottom: 6 }}>{`Not calculated over ${x.left_out_mm.toFixed(2)} mm without a reference plane, where crosstalk is stronger.`}</div>}
        {x && x.crowded_mm > 0 && <div style={{ ...help, marginBottom: 6 }}>{`Over ${x.crowded_mm.toFixed(1)} mm only the six nearest traces are counted.`}</div>}
        {x && x.rough && <div style={{ color: 'var(--warn)', marginBottom: 6 }}>Some cross-sections did not settle: take these values as rough.</div>}
        {shown && <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}><span style={{ ...help, flex: '1 1 0' }}>Dark red: where that trace runs beside this one.</span><button type="button" className="btn" onClick={() => { void store.getState().clearKicadMap() }}>Clear</button></div>}
        <Field label="Neighbour’s rise time" hint="noiseNeighbourRise" unit="ns" value={rise === undefined ? undefined : rise / 1000} disabled={stale} set={(v) => store.getState().setNoiseInputs({ neighbour_rise_ps: v === undefined ? undefined : v * 1000 })} />
        <div style={help}>In % of the neighbour’s voltage swing, with both ends of the trace matched. An open receiver can see up to twice as much. Vias, pads and connectors are not included. To lower it: more distance, less length side by side, or a plane closer to the traces.</div>
      </div>
    </section>
  )
}

const ends = (n: Crosstalk['neighbours'][number]) => (n.far_pct === null
  ? `Reached by edges of ${time(n.full_rise_ps)} or faster; slower ones couple less.`
  : `Near end ${pct(n.near_pct)}, far end ${pct(n.far_pct)}.`)

/** What the clicked trace radiates by itself. A value under the limit is never called a pass. */
export function EmissionPart({ r, stale }: { r: TraceResult; stale: boolean }) {
  const store = useAppStore()
  const { run, v } = useApp(useShallow((a) => ({ run: a.traceRun.emission, v: a.noiseInputs[r.net] })))
  const e = run?.result, set = (patch: NoiseInputs) => store.getState().setNoiseInputs(patch)
  const all = !!(v?.swing_v && v.rise_ps && v.freq_mhz)
  return (
    <section aria-label="Noise emission" style={stale ? { color: 'var(--muted)' } : undefined}>
      <div className="ph">Noise emission</div>
      <div style={body}>
        {run?.busy && !e && <div role="status" style={help}>Calculating…</div>}
        {e && <Row name="Loop area, trace to plane" value={`${e.loop_mm2.toFixed(2)} mm²`} />}
        {e && e.shielded_mm > 0 && <Row name="Shielded between two planes" value={`${e.shielded_mm.toFixed(1)} of ${(e.shielded_mm + e.exposed_mm).toFixed(1)} mm`} />}
        {e?.breaks.map((b, i) => (b.loop_mm2 === null
          ? <div key={i} style={{ color: 'var(--warn)' }}>{`Break ${i + 1}: ${b.why}.`}</div>
          : <Row key={i} name={`Detour around break ${i + 1}`} value={`+ ${b.loop_mm2.toFixed(2)} mm²`} />))}
        <div style={{ marginTop: 6 }}>
          <Field label={r.kind === 'diff' ? 'Voltage swing of one wire' : 'Voltage swing'} hint="noiseSwing" unit="V" value={v?.swing_v} disabled={stale} set={(x) => set({ swing_v: x })} />
          <Field label="Rise time" hint="noiseRise" unit="ns" value={v?.rise_ps === undefined ? undefined : v.rise_ps / 1000} disabled={stale} set={(x) => set({ rise_ps: x === undefined ? undefined : x * 1000 })} />
          <Field label="Frequency" hint="noiseFreq" unit="MHz" value={v?.freq_mhz} disabled={stale} set={(x) => set({ freq_mhz: x })} />
        </div>
        {run?.error && <div role="alert" style={{ color: 'var(--warn)' }}>{run.error}</div>}
        {all && e && !run?.busy && <Estimate e={e} />}
        {!all && <div style={help}>Enter all three for an estimate of the field against the CISPR 32 Class B limit. The board file does not hold them.</div>}
        <div style={{ ...help, marginTop: 6 }}>This is not an EMC pass or fail. Cables, connectors, chips, vias and power planes are not included, and cables often radiate most.</div>
      </div>
    </section>
  )
}

const WHY = {
  cut: 'No estimate: at a break the return current has no known way around. Close the break first, it matters more than any other value here.',
  no_plane: 'No estimate: the trace has no reference plane.',
  shielded: 'The whole trace runs between two planes, so its own loop is shielded.',
  no_harmonic: 'No harmonic of this frequency lies between 30 MHz and 6 GHz.',
}

function Estimate({ e }: { e: Emission }) {
  const x = e.estimate
  if (!x) return e.why_not ? <div style={{ color: e.why_not === 'cut' || e.why_not === 'no_plane' ? 'var(--warn)' : undefined }}>{WHY[e.why_not]}</div> : null
  const db = Math.abs(x.over_db).toFixed(0), colour = { over: 'var(--fail-text)', close: 'var(--warn)', below: undefined }[x.status]
  return (
    <div role="group" aria-label="Estimate">
      <div style={{ color: colour }}>{x.status === 'over' ? `About ${db} dB over the Class B limit` : `About ${db} dB under the Class B limit`}</div>
      <div style={help}>{`Largest at ${x.f_mhz < 1000 ? `${x.f_mhz.toFixed(0)} MHz` : `${(x.f_mhz / 1000).toFixed(2)} GHz`}: ${x.field_dbuv.toFixed(0)} dBµV/m at ${x.distance_m} m, limit ${x.limit_dbuv}. ${SAYS[x.status]}${x.detour_share > 0.5 ? ' Most of it comes from the breaks in the plane.' : ''}`}</div>
    </div>
  )
}
const SAYS = {
  over: 'Lower the loop, close the breaks, slow the edge or route it between two planes.',
  close: 'Too close to rule this trace out: a line that is not matched can radiate 10 to 20 dB more.',
  below: 'The loop of this trace is unlikely to be the problem.',
}

function Field({ label, hint, unit, value, disabled, set }: { label: string; hint: HintKey; unit: string; value: number | undefined; disabled: boolean; set: (v: number | undefined) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const text = draft ?? (value === undefined ? '' : String(+value.toPrecision(6))), v = Number(text.trim().replace(',', '.'))
  const bad = text.trim() !== '' && !(Number.isFinite(v) && v > 0)
  const commit = () => {
    if (draft === null || bad) return
    const next = text.trim() === '' ? undefined : v
    if (next !== value) set(next)
    setDraft(null)
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
      <span style={{ flex: '1 1 0', color: 'var(--muted)' }}>{label}<Hint k={hint} /></span>
      <input aria-label={label} aria-invalid={bad || undefined} title={bad ? 'must be a number above 0' : undefined} value={text} disabled={disabled} spellCheck={false} placeholder="not set" inputMode="decimal"
        style={{ width: 76, height: 24, padding: '0 7px', font: '12px var(--font-mono)', textAlign: 'right', ...(bad ? { borderColor: 'var(--fail)' } : {}) }}
        onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setDraft(null) }} />
      <span style={{ flex: '0 0 30px', color: 'var(--muted)' }}>{unit}</span>
    </div>
  )
}
