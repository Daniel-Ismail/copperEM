// The 3D view's toolbar row (30 px, as the Board tab's): rail, region, Z exaggeration, what is shown, which return.
import { useEffect, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { Box } from '../board/camera'
import { useApp, useAppStore } from '../store/context'
import type { AppStore, View3dShow } from '../store/store'
import { defaultZScale } from './scene'

/** The last region box of each store: "Region" brings it back after "Whole rail" (the store keeps only the one in use). */
const lastBox = new WeakMap<AppStore, Box>()

const GROUP: React.CSSProperties = { display: 'flex', flex: '0 0 auto', gap: 1, padding: 2, background: '#111316', border: '1px solid var(--line)', borderRadius: 3 }
const SHOW: { key: keyof View3dShow; label: string; title: string }[] = [
  { key: 'current', label: 'Current', title: 'Colour copper by |J| and vias by |I| / limit' },
  { key: 'return', label: 'Return', title: 'Show the reference (GND) copper and vias with the return current' },
  { key: 'loops', label: 'Decap loops', title: 'Show each decap\'s mounting loop, labelled with its computed inductance' },
]
const fmt = (v: number) => `${Number(v.toFixed(1))}`
/** The Z slider commits this long after its last step (or at once when released): one rebuild, one edit per gesture. */
export const Z_COMMIT_MS = 180

export function Toolbar3D() {
  const store = useAppStore()
  // rails with a DC setup: a net and at least one load
  const rails = useApp(useShallow((s) => (s.project?.rails ?? []).filter((r) => r.net && r.sinks.length > 0).map((r) => r.net)))
  const active = useApp((s) => s.project?.rails[s.activeRail]?.net ?? '')
  const v = useApp((s) => s.view3d)
  if (v.region) lastBox.set(store, v.region)
  const box = v.region ?? lastBox.get(store)
  const set = store.getState().setView3d
  const rail = v.rail ?? active
  const z = v.zScale ?? (v.scene ? defaultZScale(v.scene) : 1)
  // the slider shows the value being dragged; the store (which rebuilds the scene and marks the project edited) gets it
  // once the gesture ends
  const [dragZ, setDragZ] = useState<number | null>(null)
  const pending = useRef<{ z: number; timer: ReturnType<typeof setTimeout> } | null>(null)
  const commitZ = () => {
    const p = pending.current
    if (!p) return
    clearTimeout(p.timer)
    pending.current = null
    setDragZ(null)
    store.getState().setView3d({ zScale: p.z })
  }
  const stepZ = (value: number) => {
    if (pending.current) clearTimeout(pending.current.timer)
    pending.current = { z: value, timer: setTimeout(commitZ, Z_COMMIT_MS) }
    setDragZ(value)
  }
  const commitRef = useRef(commitZ)
  commitRef.current = commitZ
  useEffect(() => () => commitRef.current(), []) // leaving the tab mid-gesture keeps the value
  const boxText = box ? `${fmt(box.x1 - box.x0)} × ${fmt(box.y1 - box.y0)} mm at (${fmt(box.x0)}, ${fmt(box.y0)})` : ''
  return (
    <div role="toolbar" aria-label="3D view" data-nowrap className="nosb" style={{
      flex: '0 0 30px', height: 30, boxSizing: 'border-box', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px',
      background: 'var(--panel-head)', borderBottom: '1px solid var(--line-soft)', whiteSpace: 'nowrap', overflow: 'hidden',
    }}>
      <select className="sel" aria-label="Rail" title="Rail shown (rails with a DC setup)" value={rails.includes(rail) ? rail : ''}
        style={{ maxWidth: 130 }} onChange={(e) => set({ rail: e.target.value === active ? null : e.target.value })}>
        {!rails.includes(rail) && <option value="" disabled>{rail || 'No rail'}</option>}
        {rails.map((r) => <option key={r} value={r}>{r}</option>)}
      </select>
      <div role="radiogroup" aria-label="Region" style={GROUP}>
        <button role="radio" className="seg" aria-checked={!v.region} title="The rail's whole copper" onClick={() => set({ region: null })}>Whole rail</button>
        <button role="radio" className="seg" aria-checked={!!v.region} disabled={!box}
          title={box ? `Region ${boxText}` : 'Draw a box with the Region tool on the Board tab (R), then Open in 3D'}
          onClick={() => { if (box) set({ region: box }) }}>Region</button>
      </div>
      <label title="Z exaggeration: the stack drawn this many times its real height" style={{ display: 'flex', alignItems: 'center', gap: 4, flex: '0 0 auto', color: 'var(--muted)' }}>
        <span>Z</span>
        <input type="range" aria-label="Z exaggeration" min={1} max={50} step={1} value={dragZ ?? z} style={{ width: 64 }}
          onChange={(e) => stepZ(Number(e.target.value))} onPointerUp={commitZ} onKeyUp={commitZ} onBlur={commitZ} />
        <span className="mono" style={{ width: '3.5ch', color: 'var(--text-2)', fontSize: 11 }}>{`×${dragZ ?? z}`}</span>
      </label>
      <div role="group" aria-label="Show" style={GROUP}>
        {SHOW.map((t) => (
          <button key={t.key} type="button" className="seg" aria-pressed={v.show[t.key]} title={t.title}
            onClick={() => set({ show: { ...v.show, [t.key]: !v.show[t.key] } })}>{t.label}</button>
        ))}
      </div>
      <select className="sel" aria-label="Return shown" value={v.returnMode} disabled={!v.show.return}
        title={'GND return drawn: this rail\'s own, or every rail\'s added together (information only: each rail is signed off on its own return)'}
        onChange={(e) => set({ returnMode: e.target.value as 'rail' | 'all' })}>
        <option value="rail">This rail</option>
        <option value="all">All rails</option>
      </select>
    </div>
  )
}
