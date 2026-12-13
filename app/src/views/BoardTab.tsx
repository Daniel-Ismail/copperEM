import { useShallow } from 'zustand/react/shallow'
import type { Rail } from '../engine/types'
import { BoardView } from '../board/BoardView'
import type { BoardRenderer } from '../board/renderer'
import { useApp, useAppStore } from '../store/context'
import type { ViewState } from '../store/store'

const OVERLAYS: { id: ViewState['overlay']; label: string }[] = [
  { id: 'none', label: 'Layout only' },
  { id: 'drop', label: 'Voltage drop' },
  { id: 'j', label: 'Current density' },
]
const COLORMAP_OPTIONS: { id: ViewState['colormap']; label: string }[] = [
  { id: 'turbo', label: 'Turbo' },
  { id: 'jet', label: 'Jet' },
  { id: 'viridis', label: 'Viridis' },
  { id: 'cividis', label: 'Cividis (CVD-safe)' },
]
const SCALE_OPTIONS: { id: ViewState['scale']; label: string }[] = [
  { id: 'percentile', label: 'Percentile' },
  { id: 'log', label: 'Log' },
  { id: 'linear', label: 'Linear' },
]

const amps = (a: number) => `${Number(a.toPrecision(3))} A`

/** `+0V85_CORE · U3 → U1 9 A, U5 2.5 A` for the active rail ('' without a rail net). */
export function railCaption(r: Rail | undefined): string {
  if (!r?.net) return ''
  const sinks = r.sinks.map((s) => `${s.ref} ${amps(s.current_a)}`).join(', ')
  return [r.net, r.source.ref ? `${r.source.ref} → ${sinks}` : sinks].filter(Boolean).join(' · ')
}

/** The board tab: a 30 px overlay toolbar row above the board view. */
export function BoardTab({ rendererFactory }: { rendererFactory?: (c: HTMLCanvasElement) => BoardRenderer }) {
  const store = useAppStore()
  const { overlay, colormap, scale } = useApp(useShallow((s) => ({ overlay: s.view.overlay, colormap: s.view.colormap, scale: s.view.scale })))
  const caption = useApp((s) => railCaption(s.project?.rails[s.activeRail]))
  const setView = (p: Partial<ViewState>) => store.getState().setView(p)
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <div data-nowrap className="nosb" style={{
        flex: '0 0 30px', height: 30, boxSizing: 'border-box', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px',
        background: 'var(--panel-head)', borderBottom: '1px solid var(--line-soft)', whiteSpace: 'nowrap', overflow: 'hidden',
      }}>
        <span style={{ color: 'var(--muted)' }}>Overlay</span>
        <div role="radiogroup" aria-label="Overlay" style={{ display: 'flex', flex: '0 0 auto', gap: 1, padding: 2, background: '#111316', border: '1px solid var(--line)', borderRadius: 3 }}>
          {OVERLAYS.map((o) => (
            <button key={o.id} role="radio" className="seg" aria-checked={overlay === o.id} onClick={() => setView({ overlay: o.id })}>{o.label}</button>
          ))}
        </div>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--muted)' }}>
          <span>Colormap</span>
          <select className="sel" aria-label="Colormap" value={colormap} onChange={(e) => setView({ colormap: e.target.value as ViewState['colormap'] })}>
            {COLORMAP_OPTIONS.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--muted)' }}>
          <span>Scale</span>
          <select className="sel" aria-label="Scale" value={scale} onChange={(e) => setView({ scale: e.target.value as ViewState['scale'] })}>
            {SCALE_OPTIONS.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </label>
        <div style={{ flex: '1 1 auto', minWidth: 8 }} />
        <span className="mono" style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{caption}</span>
      </div>
      <div style={{ position: 'relative', flex: '1 1 auto', minHeight: 0 }}>
        <BoardView rendererFactory={rendererFactory} />
      </div>
    </div>
  )
}
