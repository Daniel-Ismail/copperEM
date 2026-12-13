import { useState } from 'react'
import { Shell, type Layout } from './shell/Shell'
import { MenuBar } from './shell/MenuBar'
import { Toolbar, type Tool } from './shell/Toolbar'
import { Tabs, type ViewId } from './shell/Tabs'
import { StatusBar } from './shell/StatusBar'
import { Icon } from './shell/Icon'
import { layerColor } from './theme/layers'

const DOCK_TABS = ['Findings', 'Probes', 'Solver log']
const SCROLL: React.CSSProperties = { flex: '1 1 auto', minHeight: 0, overflowY: 'auto', overflowX: 'hidden' }

// Placeholders: later tasks replace each section's body.
function Section({ title, children }: { title: string; children?: React.ReactNode }) {
  return <><div className="ph" style={{ borderTop: '1px solid var(--line)' }}>{title}</div>{children}</>
}

const LAYERS: [string, string][] = [['L1 F.Cu · signal', 'F.Cu'], ['L2 In1.Cu · GND', 'In1.Cu'], ['L3 In2.Cu · PWR', 'In2.Cu'], ['L4 B.Cu · signal', 'B.Cu']]

function LeftPanel() {
  return (
    <div style={SCROLL}>
      <div className="ph">Board</div>
      <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 4 }}>
        {LAYERS.map(([label, cu]) => (
          <div key={cu} style={{ display: 'flex', alignItems: 'center', gap: 8, whiteSpace: 'nowrap' }}>
            <span style={{ width: 26, height: 6, background: layerColor(cu) }} />{label}
          </div>
        ))}
      </div>
      <Section title="Nets & buses" />
      <Section title="Display" />
    </div>
  )
}

function RightPanel() {
  return (
    <div style={SCROLL}>
      <div className="ph">Cursor</div>
      <div style={{ padding: '10px 12px' }}>
        <div className="mono" style={{ fontSize: 20, fontWeight: 500, color: 'var(--text)' }}>Hover the board</div>
      </div>
      <Section title="Selection" />
      <Section title="Distribution over plane area" />
      <Section title="Analysis setup" />
      <Section title="Run quality" />
    </div>
  )
}

function Dock({ layout, onLayout }: { layout: Layout; onLayout: (l: Layout) => void }) {
  const [tab, setTab] = useState(DOCK_TABS[0])
  return (
    <>
      <div role="tablist" style={{ display: 'flex', flex: '0 0 26px', borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap' }}>
        {DOCK_TABS.map((t) => (
          <button key={t} role="tab" className="tab" aria-selected={t === tab} onClick={() => setTab(t)}
            style={t === tab ? { background: '#16181C' } : undefined}>{t}</button>
        ))}
        <div style={{ flex: '1 1 auto' }} />
        <button className="ib" style={{ height: 26, borderRadius: 0 }} aria-label={layout.dockOpen ? 'Collapse the dock' : 'Expand the dock'}
          onClick={() => onLayout({ ...layout, dockOpen: !layout.dockOpen })}>
          <Icon name={layout.dockOpen ? 'chevDown' : 'chevUp'} size={14} />
        </button>
      </div>
      <div style={SCROLL} />
    </>
  )
}

export default function App() {
  const [layout, onLayout] = useState<Layout>({ leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 })
  const [view, setView] = useState<ViewId>('board')
  const [tool, setTool] = useState<Tool>('select')
  return (
    <Shell layout={layout} onLayout={onLayout}
      menu={<MenuBar caption="demo_board_revB.kicad_pcb · rev B · 4 layers" />}
      toolbar={<Toolbar layout={layout} onLayout={onLayout} tool={tool} onTool={setTool} caption="Demo board" />}
      left={<LeftPanel />} right={<RightPanel />}
      tabs={<Tabs active={view} onChange={setView} />}
      center={<div style={{ position: 'absolute', inset: 0, background: '#001023' }} />}
      dock={<Dock layout={layout} onLayout={onLayout} />}
      status={<StatusBar left={<span>Ready</span>} right={<span>KiCad 10 · IPC linked</span>} />} />
  )
}
