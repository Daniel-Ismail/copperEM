// The 3D view's right column: the Layers panel (a checkbox per drawn layer, peel from top / bottom) above the panels
// the 3D view shares with the Board tab. No three.js here: it is part of the main bundle, the 3D canvas is not.
import { useShallow } from 'zustand/react/shallow'
import { AnalysisSetup } from '../panels/AnalysisSetup'
import { Section } from '../panels/common'
import { RunQuality } from '../panels/RunQuality'
import { SelectionPanel } from '../panels/SelectionPanel'
import { useApp, useAppStore } from '../store/context'
import { layerColor } from '../theme/layers'

const BTN: React.CSSProperties = { height: 20, padding: '0 8px', flex: '0 0 auto' }

/** The layers of the scene in stackup order (those with copper of the rail or its reference in the region). */
function useSceneLayers(): { name: string; nets: string[] }[] {
  return useApp(useShallow((s) => (s.view3d.scene?.layers ?? []).map((l) => `${l.name}\u0000${Object.keys(l.nets).join(' · ')}`)))
    .map((k) => { const [name, nets] = k.split('\u0000'); return { name, nets: nets ? nets.split(' · ') : [] } })
}

/** Layers: hide a sheet with its checkbox; "Peel from top / bottom" hide the next shown layer from that side. */
export function Layers3D() {
  const store = useAppStore()
  const layers = useSceneLayers()
  const peeled = useApp((s) => s.view3d.peeled)
  const names = layers.map((l) => l.name)
  const shown = names.filter((n) => !peeled.includes(n))
  const setPeeled = (p: string[]) => store.getState().setView3d({ peeled: p })
  // the stored order is the peel order; layers of other scenes stay peeled
  const peel = (fromTop: boolean) => {
    const next = fromTop ? shown[0] : shown[shown.length - 1]
    if (next) setPeeled([...peeled, next])
  }
  return (
    <Section title="Layers" first right={layers.length ? `${shown.length} of ${layers.length} shown` : undefined}>
      <div style={{ padding: '6px 0', display: 'flex', flexDirection: 'column', gap: 2 }}>
        {!layers.length && <div style={{ padding: '0 10px', color: 'var(--muted)' }}>No 3D scene loaded</div>}
        {layers.map((l) => {
          const on = !peeled.includes(l.name)
          return (
            <label key={l.name} data-layer3d={l.name} style={{
              display: 'flex', alignItems: 'center', gap: 6, height: 22, padding: '0 10px', whiteSpace: 'nowrap', overflow: 'hidden',
              cursor: 'pointer', color: on ? '#D4D8DE' : '#6A717B',
            }}>
              <input type="checkbox" aria-label={l.name} checked={on}
                onChange={() => setPeeled(on ? [...peeled, l.name] : peeled.filter((p) => p !== l.name))} />
              <span style={{ width: 24, height: 6, flex: '0 0 24px', background: layerColor(l.name), opacity: on ? 1 : 0.35 }} />
              <span style={{ flex: '0 0 auto' }}>{l.name}</span>
              <span className="mono" style={{ marginLeft: 'auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', fontSize: 11, color: 'var(--muted)' }}>
                {l.nets.join(' · ')}
              </span>
            </label>
          )
        })}
        {layers.length > 0 && (
          <div style={{ display: 'flex', gap: 6, padding: '6px 10px 2px', whiteSpace: 'nowrap' }}>
            <button type="button" className="btn" style={BTN} disabled={!shown.length} onClick={() => peel(true)}>Peel from top</button>
            <button type="button" className="btn" style={BTN} disabled={!shown.length} onClick={() => peel(false)}>Peel from bottom</button>
            <button type="button" className="btn" style={BTN} disabled={shown.length === names.length}
              onClick={() => setPeeled(peeled.filter((p) => !names.includes(p)))}>Show all</button>
          </div>
        )}
      </div>
    </Section>
  )
}

/** The right column on the 3D view tab: Layers, then Selection, Analysis setup and Run quality as on the Board tab. */
export function View3dSide() {
  return (
    <aside aria-label="Right panel" className="nosb" style={{
      height: '100%', minHeight: 0, overflowY: 'auto', overflowX: 'hidden', background: 'var(--panel)',
      borderLeft: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <Layers3D />
      <SelectionPanel />
      <AnalysisSetup />
      <RunQuality />
    </aside>
  )
}
