import { useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { CapFix, CapLoop } from '../engine/types'
import { eng } from '../format'
import { useApp, useAppStore } from '../store/context'
import { body, help, rowStyle } from './KicadFixes'

const SHOWN = 6
const WHY = {
  stays: 'Kept where it is: it is close to the supply or to another part.',
  'no room': 'No free place for more vias, or closer to the load.',
  'no gain': 'Moving it or adding vias would not help.',
  'not solved': 'Something may help here: change the ones above first, then check again.',
} as const
const DOMINANT = { 'escape length': 'long tracks to its vias', 'via count': 'few vias', depth: 'its planes are deep in the board' } as const

/** Which capacitors reach the load through a long loop, and what moving one or adding vias would do. The board is not changed. */
export function Caps({ busy, linked }: { busy: boolean; linked: boolean }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({ run: a.capRun, other: a.fixRun.busy, target: a.capTarget(), shown: a.kicadMap.fix })))
  const [all, setAll] = useState(false)
  if (!s.target) return null
  const mine = s.run.forJob === s.target, r = mine ? s.run.result : undefined
  const over = r && r.worst_ohm > r.target_ohm
  return (
    <section aria-label="Capacitor help">
      <div className="ph">Capacitors</div>
      {!r && (
        <div style={body}>
          <button type="button" className="btn" disabled={busy || s.run.busy || s.other} onClick={() => { void store.getState().checkCaps() }}>{s.run.busy ? 'Checking capacitors…' : 'Check capacitors'}</button>
          <div role="status" style={{ ...help, marginTop: 6 }}>{mine && s.run.error ? s.run.error : mine && s.run.progress ? `${s.run.progress.step ? `Step ${s.run.progress.step} of ${s.run.progress.steps}: ` : ''}${s.run.progress.text}`
            : 'Finds the capacitors with a long loop to the load, and solves what moving them or adding vias would do. Your board is not touched.'}</div>
        </div>
      )}
      {r?.fixes.map((f) => <CapRow key={f.id} f={f} target={r.target_ohm} on={s.shown === f.id} disabled={busy || !linked} show={() => { void store.getState().showCap(f.id) }} />)}
      {r && (
        <div style={body}>
          {r.together && <div>{`All together: ${eng(r.together.before_ohm, 'Ω')} → ${eng(r.together.after_ohm, 'Ω')}, target ${eng(r.target_ohm, 'Ω')}.`}</div>}
          {over && (r.together?.after_ohm ?? r.fixes[0]?.after_ohm ?? r.worst_ohm) > r.target_ohm && (
            <div style={{ color: 'var(--warn)' }}>{`${r.fixes.length ? 'These changes are not enough to meet the target' : 'No change to these capacitors gets closer to the target'}. Look at more or other capacitors, planes closer together, or a lower top frequency if the part has its own capacitors.`}</div>
          )}
          {!over && !r.fixes.length && <div>The target is met and no change to these capacitors helps.</div>}
          <div style={help}>{`Highest impedance at ${r.load} up to the top frequency. Calculated with 0.2 mm clearance and 0.3 mm between parts. Make the change in KiCad, refill the zones, run DRC, then run again.`}</div>
        </div>
      )}
      {r && (
        <div role="group" aria-label="Loops to the load" style={body}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>{`Longest loops to ${r.load}`}</div>
          {r.caps.slice(0, all ? undefined : SHOWN).map((c) => <LoopRow key={c.ref} c={c} />)}
          {r.caps.length > SHOWN && <button type="button" className="btn" style={{ marginTop: 6 }} onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${r.caps.length}`}</button>}
        </div>
      )}
    </section>
  )
}

function CapRow({ f, target, on, disabled, show }: { f: CapFix; target: number; on: boolean; disabled: boolean; show: () => void }) {
  return (
    <button type="button" disabled={disabled} aria-pressed={on} onClick={show} title="Show it on the layout" style={rowStyle(on)}>
      <div>{f.text}</div>
      <div className="mono" style={{ ...help, color: 'var(--text-2)' }}>
        <span style={{ color: f.after_ohm <= target ? 'var(--ok)' : 'var(--warn)' }}>{`${eng(f.before_ohm, 'Ω')} → ${eng(f.after_ohm, 'Ω')}`}</span>
        {f.kind === 'move' && ` · ${f.dist_mm[0].toFixed(1)} → ${f.dist_mm[1].toFixed(1)} mm`}
        {` · mounting ${f.mount_h[0] === null ? 'unknown' : eng(f.mount_h[0], 'H')} → ${eng(f.mount_h[1], 'H')}`}
      </div>
      {f.others.map((o) => <div key={o.ref} style={{ ...help, color: 'var(--warn)' }}>{`Worse for ${o.ref}: ${eng(o.before_ohm, 'Ω')} → ${eng(o.after_ohm, 'Ω')}`}</div>)}
    </button>
  )
}

function LoopRow({ c }: { c: CapLoop }) {
  const parts = c.mount_h !== null && c.planes_h !== null ? `mounting ${eng(c.mount_h, 'H')}, planes ${eng(c.planes_h, 'H')}` : c.error ?? ''
  return (
    <div style={{ padding: '3px 0' }}>
      <div style={{ display: 'flex', gap: 8 }}>
        <span style={{ flex: '1 1 0' }}>{`${c.ref} · ${c.dist_mm.toFixed(1)} mm away`}</span>
        <span className="mono">{c.loop_h === null ? 'not connected' : eng(c.loop_h, 'H')}</span>
      </div>
      {parts && <div style={help}>{`${parts}${c.dominant && c.mount_h !== null && c.mount_h > (c.planes_h ?? 0) ? `: ${DOMINANT[c.dominant]}` : ''}`}</div>}
      {c.why_not && <div style={help}>{WHY[c.why_not]}</div>}
    </div>
  )
}
