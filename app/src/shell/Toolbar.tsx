import type { ReactNode } from 'react'
import { Icon, type IconName } from './Icon'
import type { Layout } from './Shell'

const Sep = () => <div style={{ width: 1, height: 18, background: '#2E333A', margin: '0 6px', flex: '0 0 1px' }} />

function Btn({ icon, label, pressed, toggle, onClick }: { icon: IconName; label: string; pressed?: boolean; toggle?: boolean; onClick?: () => void }) {
  return (
    <button className={toggle ? 'ib toggle' : 'ib'} aria-label={label} title={label} aria-pressed={pressed}
      style={pressed && !toggle ? { background: '#23364A' } : undefined} onClick={onClick}>
      <Icon name={icon} />
    </button>
  )
}

export type Tool = 'select' | 'probe' | 'measure'

export function Toolbar({ layout, onLayout, tool = 'select', onTool, caption, onRun, children }: {
  layout: Layout
  onLayout: (l: Layout) => void
  tool?: Tool
  onTool?: (t: Tool) => void
  caption?: string
  onRun?: () => void
  children?: ReactNode
}) {
  const focus = !layout.leftOpen && !layout.rightOpen && !layout.dockOpen
  const set = (p: Partial<Layout>) => onLayout({ ...layout, ...p })
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 2, height: '100%', padding: '0 8px', background: '#1D2025', borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap' }}>
      <Btn icon="open" label="Open board" />
      <Btn icon="stackup" label="Project list" />
      <Btn icon="library" label="Panel" />
      <Sep />
      <Btn icon="select" label="Select (S)" pressed={tool === 'select'} onClick={() => onTool?.('select')} />
      <Btn icon="probe" label="Probe (P)" pressed={tool === 'probe'} onClick={() => onTool?.('probe')} />
      <Btn icon="measure" label="Measure distance (M)" pressed={tool === 'measure'} onClick={() => onTool?.('measure')} />
      <Btn icon="fit" label="Zoom to fit (Home)" />
      <Btn icon="zoomIn" label="Zoom in (+)" />
      <Btn icon="zoomOut" label="Zoom out (−)" />
      <Btn icon="zoomSel" label="Zoom to selection (Z)" />
      <Sep />
      <Btn icon="left" label="Show or hide the left panel" toggle pressed={layout.leftOpen} onClick={() => set({ leftOpen: !layout.leftOpen })} />
      <Btn icon="bottom" label="Show or hide the bottom dock" toggle pressed={layout.dockOpen} onClick={() => set({ dockOpen: !layout.dockOpen })} />
      <Btn icon="right" label="Show or hide the right panel" toggle pressed={layout.rightOpen} onClick={() => set({ rightOpen: !layout.rightOpen })} />
      <Btn icon="focus" label="Maximise the board view" pressed={focus}
        onClick={() => onLayout({ ...layout, leftOpen: focus, rightOpen: focus, dockOpen: focus })} />
      <Sep />
      <Btn icon="report" label="Sign-off report" />
      {children}
      <div style={{ flex: '1 1 auto' }} />
      {caption && <span style={{ fontSize: 11.5, color: 'var(--muted)', marginRight: 8 }}>{caption}</span>}
      <button onClick={onRun} style={{ display: 'flex', alignItems: 'center', gap: 6, height: 22, padding: '0 12px', border: '1px solid #2F6FAE', borderRadius: 3, background: '#1F4D7A', color: '#EAF4FF', font: '600 12px var(--font-ui)', cursor: 'pointer' }}>
        <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4l14 8-14 8z" /></svg>Run
      </button>
    </div>
  )
}
