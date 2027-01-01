import { useShallow } from 'zustand/react/shallow'
import type { FixWire } from '../engine/types'
import { eng } from '../format'
import { short } from '../panels/powerTree'
import { ALL, changes, moved } from '../store/compare'
import { useApp, useAppStore } from '../store/context'

export const body = { padding: '10px 14px', borderBottom: '1px solid var(--line)', whiteSpace: 'normal' } as const
export const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const pct = (x: number) => `${Math.round(x * 100)} %`

/** Vias to add and copper to widen where a current limit is passed, each with what it would do. The board is not changed. */
export function Fixes({ busy, linked }: { busy: boolean; linked: boolean }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({ run: a.fixRun, target: a.fixTarget(), shown: a.kicadMap.fix })))
  if (!s.target) return null
  const mine = s.run.forJob === s.target, r = mine ? s.run.result : undefined, t = r?.together
  const loads = t?.loads.filter((l) => moved(l.before_v, l.after_v)).sort((a, b) => (b.before_v - b.after_v) - (a.before_v - a.after_v)) ?? []
  return (
    <section aria-label="Suggested fixes">
      <div className="ph">Suggested fixes</div>
      {!r && (
        <div style={body}>
          <button type="button" className="btn" disabled={busy || s.run.busy} onClick={() => { void store.getState().suggestFixes() }}>{s.run.busy ? 'Working out fixes…' : 'Suggest fixes'}</button>
          <div role="status" style={{ ...help, marginTop: 6 }}>{mine && s.run.error ? s.run.error : mine && s.run.progress ? `Step ${s.run.progress.step} of ${s.run.progress.steps}: ${s.run.progress.text}`
            : 'Finds room for more vias or wider copper and solves each change. Your board is not touched.'}</div>
        </div>
      )}
      {r?.fixes.map((f) => <FixRow key={f.id} f={f} on={s.shown === f.id} disabled={busy || !linked} show={() => { void store.getState().showFix(f.id) }} />)}
      {t && (
        <div role="group" aria-label="All fixes together" style={body}>
          <div>{`All together: ${t.over_before} place${t.over_before === 1 ? '' : 's'} over the limit now, ${t.over_after} after.`}</div>
          {loads.slice(0, 5).map((l) => <div key={`${l.net}|${l.ref}`} className="mono" style={{ ...help, color: 'var(--text-2)' }}>{`${short(l.net)} at ${l.ref}: ${eng(l.before_v, 'V')} → ${eng(l.after_v, 'V')}${l.budget_v !== null ? ` of ${eng(l.budget_v, 'V')}` : ''}`}</div>)}
        </div>
      )}
      {r && <div style={{ ...body, ...help }}>{r.fixes.length === 0 ? 'Nothing is over a current limit, so there is nothing to fix here.'
        : `${r.left_out ? `${r.left_out} more places are not worked out: fix these first and run again. ` : ''}Calculated with 0.2 mm clearance to other nets and 0.5 mm to the board edge. Other nets are not solved again. Make the change in KiCad, refill the zones, run DRC, then run again.`}</div>}
    </section>
  )
}

/** A suggestion that shows itself on the layout when clicked. */
export const rowStyle = (on: boolean) => ({
  display: 'block', width: '100%', padding: '7px 14px', border: 0, borderBottom: '1px solid var(--line-soft)', textAlign: 'left', whiteSpace: 'normal', cursor: 'pointer',
  background: on ? 'var(--bg)' : 'transparent', borderLeft: `3px solid ${on ? '#2C77B8' : 'transparent'}`, color: 'var(--text)',
}) as const

function FixRow({ f, on, disabled, show }: { f: FixWire; on: boolean; disabled: boolean; show: () => void }) {
  const ok = f.share_after !== null && f.share_after <= 1
  return (
    <button type="button" disabled={disabled} aria-pressed={on} onClick={show} title="Show it on the layout" style={rowStyle(on)}>
      <div>{`${short(f.net)}: ${f.text}`}</div>
      {f.fits ? (
        <div className="mono" style={{ ...help, color: 'var(--text-2)' }}>
          <span style={{ color: ok ? 'var(--ok)' : 'var(--warn)' }}>{`${pct(f.share_before)} → ${pct(f.share_after!)} of the limit`}</span>
          {moved(f.drop_before_v, f.drop_after_v!) && ` · ${f.load} ${eng(f.drop_before_v, 'V')} → ${eng(f.drop_after_v!, 'V')}`}
        </div>
      ) : <div style={{ ...help, color: 'var(--warn)' }}>{`${pct(f.share_before)} of the limit. No room beside it: move what is in the way, or carry the current on another layer.`}</div>}
      {f.fits && !ok && <div style={{ ...help, color: 'var(--warn)' }}>Not enough alone: also carry current on another layer.</div>}
      {f.takes_from.length > 0 && <div style={help}>{`Takes room from the ${f.takes_from.map(short).join(', ')} pour.`}</div>}
    </button>
  )
}

/** The latest run against the one before it, or against a run the user keeps. */
export function Changes({ of, stale }: { of: string; stale: boolean }) {
  const store = useAppStore()
  const h = useApp((a) => a.runHistory[of])
  if (!h || stale) return null
  const ref = h.kept && h.kept !== h.last ? h.kept : h.previous
  const button = <button type="button" className="btn" style={{ marginLeft: 'auto' }} onClick={() => store.getState().keepRun(of, !h.kept)}>{h.kept ? 'Stop comparing' : 'Compare later runs with this'}</button>
  if (!ref) return <section aria-label="Before and after" style={{ ...body, display: 'flex' }}>{button}</section>
  const all = changes(ref, h.last), list = all.filter((c) => c.before === undefined || c.after === undefined || moved(c.before, c.after))
  const v = (x: number | undefined) => (x === undefined ? 'none' : eng(x, 'V'))
  return (
    <section aria-label="Before and after" style={body}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}><span style={{ fontWeight: 600 }}>{`Since ${ref === h.kept ? 'the kept run' : 'the last run'}, ${ref.at}`}</span>{button}</div>
      {ref.settings !== h.last.settings && <div style={{ ...help, color: 'var(--warn)', marginBottom: 4 }}>A setting changed too, so the layout is not the only reason.</div>}
      {ref.sha256 === h.last.sha256 && ref.settings === h.last.settings && <div style={help}>The board and the settings are the same.</div>}
      {list.slice(0, 8).map((c) => {
        const d = c.before !== undefined && c.after !== undefined ? c.after - c.before : undefined
        return (
          <div key={`${c.net}|${c.ref}`} style={{ display: 'flex', gap: 8, lineHeight: '18px' }}>
            <span style={{ flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{of === ALL ? `${short(c.net)} · ${c.ref}` : c.ref}</span>
            <span className="mono" style={{ color: 'var(--text-2)' }}>{`${v(c.before)} → ${v(c.after)}`}</span>
            <span className="mono" style={{ width: 62, textAlign: 'right', color: d === undefined ? 'var(--muted)' : d > 0 ? 'var(--fail-text)' : 'var(--ok)' }}>{d === undefined ? '' : `${d > 0 ? '+' : '−'}${eng(Math.abs(d), 'V')}`}</span>
          </div>
        )
      })}
      {list.length === 0 && ref.sha256 !== h.last.sha256 && <div style={help}>No load changed by more than 0.5 %.</div>}
      {ref.over !== h.last.over && <div style={{ color: h.last.over > ref.over ? 'var(--fail-text)' : 'var(--ok)', marginTop: 4 }}>{`Places over a current limit: ${ref.over} → ${h.last.over}`}</div>}
      {ref.peak_ohm !== undefined && h.last.peak_ohm !== undefined && moved(ref.peak_ohm, h.last.peak_ohm) && (
        <div style={{ color: h.last.peak_ohm > ref.peak_ohm ? 'var(--fail-text)' : 'var(--ok)', marginTop: 4 }}>{`Highest impedance: ${eng(ref.peak_ohm, 'Ω')} → ${eng(h.last.peak_ohm, 'Ω')}`}</div>
      )}
    </section>
  )
}
