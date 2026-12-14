import { useMemo } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useApp, useAppStore } from '../store/context'
import { planeLayer, zoneAreas } from '../store/store'
import { layerColor } from '../theme/layers'

type Role = 'PWR' | 'GND' | 'signal'

/** BOARD section: one row per copper layer, `L<n> <name> · <role>`, KiCad swatch, thickness, eye and ACTIVE pill. */
export function LayersPanel() {
  const store = useAppStore()
  const { board, geometry, rail, activeLayer, visible } = useApp(useShallow((s) => ({
    board: s.project?.board, geometry: s.geometry, rail: s.project?.rails[s.activeRail],
    activeLayer: s.view.activeLayer, visible: s.view.visible,
  })))
  const layers = board?.layers
  const roles = useMemo(() => {
    const out: Record<string, Role> = {}
    if (!layers) return out
    const plane = rail?.net && (geometry[planeLayer(layers, geometry, rail.net)]?.zones.some((z) => z.net === rail.net) ?? false)
      ? planeLayer(layers, geometry, rail.net) : null
    for (const l of layers) {
      if (l === plane) { out[l] = 'PWR'; continue }
      let top = '', area = 0
      for (const [net, a] of zoneAreas(geometry[l])) if (a > area) { top = net; area = a }
      out[l] = rail?.ref_net && top === rail.ref_net ? 'GND' : 'signal'
    }
    return out
  }, [layers, geometry, rail?.net, rail?.ref_net])

  return (
    <section aria-label="Board layers" style={{ flex: '0 0 auto' }}>
      <div className="ph">Board</div>
      <div style={{ padding: '8px 0', display: 'flex', flexDirection: 'column', gap: 2 }}>
        {(layers ?? []).map((l, i) => {
          const active = l === activeLayer
          const shown = visible[l] !== false
          const t = board?.stackup.find((s) => s.name === l)?.thickness_mm
          return (
            <div key={l} data-layer-row={l} aria-current={active || undefined} onClick={() => store.getState().setView({ activeLayer: l })}
              style={{
                display: 'flex', alignItems: 'center', gap: 6, height: 22, padding: '0 6px 0 10px', whiteSpace: 'nowrap', overflow: 'hidden',
                cursor: 'pointer', background: active ? '#23272D' : 'transparent', color: active ? '#FFFFFF' : shown ? '#D4D8DE' : '#6A717B',
                fontWeight: active ? 600 : 400,
              }}>
              <span data-swatch={l} style={{ width: 24, height: 6, flex: '0 0 24px', background: layerColor(l), opacity: shown ? 1 : 0.35 }} />
              <span data-layer-label style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{`L${i + 1} ${l} · ${roles[l] ?? 'signal'}`}</span>
              {active && (
                <span style={{ flex: '0 0 auto', fontSize: 9.5, fontWeight: 600, letterSpacing: '.04em', color: '#0E1620', background: 'var(--accent)', padding: '0 4px', borderRadius: 2 }}>ACTIVE</span>
              )}
              <span className="mono" style={{ marginLeft: 'auto', flex: '0 0 auto', fontSize: 11, fontWeight: 400, color: active ? 'var(--text-2)' : 'var(--muted)' }}>
                {t === undefined ? '' : `${Math.round(t * 1000)} µm`}
              </span>
              <button className="ib" aria-label={`${shown ? 'Hide' : 'Show'} ${l}`} aria-pressed={shown}
                onClick={(e) => { e.stopPropagation(); store.getState().setView({ visible: { ...visible, [l]: !shown } }) }}
                style={{ width: 20, height: 20, flex: '0 0 20px', color: shown ? '#B8BEC7' : '#6A717B' }}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                  <path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z" />
                  {shown ? <circle cx="12" cy="12" r="3" /> : <path d="M4 4l16 16" />}
                </svg>
              </button>
            </div>
          )
        })}
      </div>
    </section>
  )
}
