import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import type { TraceResult } from '../engine/types'
import { useApp, useAppStore } from '../store/context'
import { progressText } from '../store/si'
import { TRACE_MAP, traceStale } from '../store/store'
import { body, help, rowStyle } from './KicadFixes'
import { FindingRows } from './KicadMap'
import { CrosstalkPart, EmissionPart } from './KicadNoise'

export const short = (net: string) => net.split('/').pop() || net
const ohms = (lo: number, hi: number) => (hi - lo < 0.05 ? `${lo.toFixed(1)} Ω` : `${lo.toFixed(1)} to ${hi.toFixed(1)} Ω`)
const range = (x: { z_min: number | null; z_max: number | null }) => (x.z_min === null || x.z_max === null ? null : ohms(x.z_min, x.z_max))

/** The trace clicked in KiCad: its impedance and delay, and where its reference plane is broken. */
export function TracePage({ busy, linked }: { busy: boolean; linked: boolean }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({ run: a.traceRun, pick: a.tracePick, stale: traceStale(a), map: a.kicadMap })))
  const { run } = s, r = run.result, again = () => { void store.getState().checkTrace() }
  const net = r?.net ?? run.pick?.net
  const held = (r?.held ?? []).filter((h) => !h.startsWith('the reference plane is broken')) // listed one by one above
  if (!net) {
    return <section aria-label="Signal" style={{ ...body, borderBottom: 0 }}>
      <div style={{ fontWeight: 600, marginBottom: 4 }}>Click a trace in KiCad</div>
      <div style={help}>Its impedance, its delay and any break in its reference plane appear here. The board is read as it is now in KiCad, saved or not. Your board is not changed.</div>
    </section>
  }
  return (
    <>
      <section aria-label="Signal" style={{ ...body, borderLeft: `3px solid ${r && !s.stale ? colour(r) : 'var(--line)'}` }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span title={net} style={{ flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', fontWeight: 600 }}>{r?.kind === 'diff' ? r.nets.map(short).join(' / ') : short(net)}</span>
          {r && !!run.live && <Tag text="LIVE" />}
        </div>
        {run.busy && <div role="status" style={help}>{busy ? 'Reading the board from KiCad…' : progressText(run.progress)}</div>}
        {run.error && <div role="alert" style={{ color: 'var(--warn)' }}>{run.error}</div>}
        {r && s.stale && <div style={{ color: 'var(--warn)' }}>Out of date: the board or the settings changed since this was calculated.</div>}
        {(run.error || s.stale) && <button type="button" className="btn" disabled={busy || !linked} style={{ marginTop: 6 }} onClick={again}>Calculate again</button>}
        {r && <Values r={r} stale={s.stale} />}
      </section>
      {r && <Breaks r={r} disabled={busy || !linked || s.stale} shown={s.map.layer === TRACE_MAP && !s.map.fix?.startsWith('beside ') ? s.map.fix ?? 'whole' : null} />}
      {s.map.note && <div role="alert" style={{ ...body, color: 'var(--warn)' }}>{s.map.note}</div>}
      {r && <CrosstalkPart key={`x ${r.net}`} disabled={busy || !linked || s.stale} stale={s.stale} />}
      {r && <EmissionPart key={`e ${r.net}`} r={r} stale={s.stale} />}
      {r && <Layers r={r} />}
      {r && <FindingRows findings={r.findings.filter((f) => f.severity !== 'info' && f.rule !== 'SI-PLANE')} linked={linked} />}
      {r && held.length > 0 && (
        <section aria-label="Limits of this result" style={{ ...body, ...help }}>
          <div style={{ fontWeight: 600 }}>{r.target ? 'Not signed off, because' : 'Keep in mind'}</div>
          {held.map((h) => <div key={h}>{`${h[0].toUpperCase()}${h.slice(1)}.`}</div>)}
        </section>
      )}
    </>
  )
}

/** Red outside the target; amber otherwise: a board read live from KiCad is never signed off. */
function colour(r: TraceResult): string {
  if (r.target?.status === 'fail') return 'var(--fail-text)'
  return r.target || r.breaks.some((b) => b.accepted === null) ? 'var(--warn)' : 'var(--line)'
}

function Values({ r, stale }: { r: TraceResult; stale: boolean }) {
  const { here, target: t, path } = r, z = here && range(here), whole = range(r)
  const what = r.kind === 'diff' ? 'Differential impedance' : 'Impedance'
  return (
    <div style={{ marginTop: 6, color: stale ? 'var(--muted)' : undefined }}>
      {r.by === 'name' && <div style={help}>Taken as a pair because of the two names.</div>}
      {here && <Row name={`${what} of this track`} value={z ?? (here.broken_mm > 0 ? 'no reference plane' : 'inside a pad')} strong />}
      <Row name={here ? 'Whole net' : what} value={whole ?? 'not calculated'} strong={!here} />
      {t ? (
        <div style={{ color: t.inside === false ? 'var(--fail-text)' : 'var(--warn)' }}>
          {`${t.inside === null ? 'Not compared with' : t.inside ? 'Inside' : 'Outside'} ${t.label}: ${t.ohm} Ω ± ${t.tol_pct} %`}
        </div>
      ) : <div style={help}>No impedance target is set for this net, so it is not judged. Set one in the full window, under Set up signal integrity.</div>}
      {here && <Row name={`Delay of this track, ${here.length_mm.toFixed(2)} mm`} value={`${here.delay_ps.toFixed(1)} ps`} />}
      {!path && <div style={help}>No track joins two parts on this net, so there is no delay from pin to pin.</div>}
      {path && <Row name="Delay from pin to pin" value={`${path.delay_ps.toFixed(1)} ps`} />}
      {path && <Row name={`Length ${path.from} to ${path.to}`} value={`${path.length_mm.toFixed(2)} mm`} />}
      {r.skew_ps !== null && <Row name="Difference inside the pair" value={`${r.skew_ps.toFixed(2)} ps${r.skew_limit_ps === null ? '' : `, limit ${r.skew_limit_ps} ps`}`} />}
    </div>
  )
}

export function Row({ name, value, strong }: { name: string; value: string; strong?: boolean }) {
  return (
    <div style={{ display: 'flex', gap: 8, lineHeight: strong ? '24px' : '18px' }}>
      <span style={{ flex: '1 1 0', color: 'var(--muted)' }}>{name}</span>
      <span className="mono" style={strong ? { fontSize: 15 } : undefined}>{value}</span>
    </div>
  )
}

function Breaks({ r, disabled, shown }: { r: TraceResult; disabled: boolean; shown: string | null }) {
  const store = useAppStore()
  return (
    <section aria-label="Reference plane">
      <div className="ph">Reference plane</div>
      {r.breaks.map((b, i) => (
        <button key={i} type="button" disabled={disabled} aria-pressed={shown === `break ${i}`} title="Show it on the layout" style={rowStyle(shown === `break ${i}`)} onClick={() => { void store.getState().showTrace(i) }}>
          <div style={{ color: b.accepted === null ? 'var(--warn)' : undefined }}>{`Missing for ${b.length_mm.toFixed(2)} mm under ${short(b.net)} on ${b.layer}`}</div>
          <div style={help}>{b.accepted === null ? 'The return current has to go around: close the gap, or route over whole copper.' : `Accepted: ${b.accepted}`}</div>
        </button>
      ))}
      <div style={body}>
        {!r.breaks.length && <div>{r.drawing.length ? 'No break found under this trace.' : 'There is no track to check.'}</div>}
        <div style={{ display: 'flex', gap: 8, marginTop: r.breaks.length ? 0 : 6 }}>
          <button type="button" className="btn" disabled={disabled} aria-pressed={shown === 'whole'} onClick={() => { void store.getState().showTrace() }}>Show the whole trace</button>
          {shown !== null && <button type="button" className="btn" onClick={() => { void store.getState().clearKicadMap() }}>Clear</button>}
        </div>
        {shown !== null && <div style={{ ...help, marginTop: 6 }}>Blue: the plane is there. Dark red: it is missing. The copper layers are hidden while this is shown: Clear brings them back, and you can click another trace.</div>}
      </div>
    </section>
  )
}

function Layers({ r }: { r: TraceResult }) {
  return (
    <section aria-label="Layers of the trace">
      <div className="ph">By layer</div>
      <div style={body}>
        {r.layers.map((l) => (
          <div key={l.layer} style={{ marginBottom: 4 }}>
            <Row name={`${l.layer} · ${l.length_mm.toFixed(2)} mm`} value={range(l) ?? 'no reference plane'} />
            {l.planes.length > 0 && <div style={help}>{`Nearest plane: ${l.planes.join(', ')}`}</div>}
          </div>
        ))}
      </div>
    </section>
  )
}
