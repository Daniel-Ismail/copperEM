import { useShallow } from 'zustand/react/shallow'
import { useApp, useAppStore } from '../store/context'
import type { ViewState } from '../store/store'

const row = { display: 'flex', alignItems: 'center', gap: 8, whiteSpace: 'nowrap' } as const

/** DISPLAY section: dimming, traces over the heatmap, silkscreen, the threshold contour and the trace colouring mode. */
export function DisplayPanel() {
  const store = useAppStore()
  const { dim, silk, trace, over, contour } = useApp(useShallow((s) => ({
    dim: s.view.dimUnselected, silk: s.view.silk, trace: s.view.traceColour, over: s.view.tracesOverHeat, contour: s.view.contour,
  })))
  const setView = (p: Partial<ViewState>) => store.getState().setView(p)
  return (
    <section aria-label="Display" style={{ flex: '0 0 auto' }}>
      <div className="ph" style={{ borderTop: '1px solid var(--line)' }}>Display</div>
      <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 6 }}>
        <label style={{ ...row, cursor: 'pointer' }}>
          <input type="checkbox" checked={dim} onChange={(e) => setView({ dimUnselected: e.target.checked })} />Dim everything not selected
        </label>
        <label style={{ ...row, cursor: 'pointer' }}>
          <input type="checkbox" checked={over} onChange={(e) => setView({ tracesOverHeat: e.target.checked })} />Signal traces over heatmap
        </label>
        <label style={{ ...row, cursor: 'pointer' }}>
          <input type="checkbox" checked={silk} onChange={(e) => setView({ silk: e.target.checked })} />Silkscreen and refdes
        </label>
        <label style={{ ...row, color: '#C5CAD1' }}>
          Trace colour
          <select className="sel" value={trace} style={{ marginLeft: 'auto' }}
            onChange={(e) => setView({ traceColour: e.target.value as ViewState['traceColour'] })}>
            <option value="layer">By layer (KiCad)</option>
            <option value="class">By net class</option>
          </select>
        </label>
        <label style={{ ...row, cursor: 'pointer' }}>
          <input type="checkbox" checked={contour} onChange={(e) => setView({ contour: e.target.checked })} />Threshold contour
        </label>
      </div>
    </section>
  )
}
