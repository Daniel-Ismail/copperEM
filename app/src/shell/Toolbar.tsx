import { Icon, type IconName } from './Icon'
import type { Layout } from './Shell'

const Sep = () => <div style={{ width: 1, height: 18, background: '#2E333A', margin: '0 6px', flex: '0 0 1px' }} />

function Btn({ icon, label, pressed, toggle, disabled, onClick }: {
  icon: IconName; label: string; pressed?: boolean; toggle?: boolean; disabled?: boolean; onClick?: () => void
}) {
  return (
    <button className={toggle ? 'ib toggle' : 'ib'} aria-label={label} title={label} aria-pressed={pressed} disabled={disabled}
      style={pressed && !toggle ? { background: '#23364A' } : undefined} onClick={onClick}>
      <Icon name={icon} />
    </button>
  )
}

export type Tool = 'select' | 'probe' | 'measure' | 'region'
export type ZoomKind = 'fit' | 'in' | 'out' | 'selection'

/** The main toolbar: board, tools, zoom, panel toggles and focus mode, sign-off report, Run. Never wraps. */
export function Toolbar({ layout, onLayout, tool, onTool, onOpenBoard, onZoom, onExport, onRun, running, canRun, hasBoard, caption, crossProbe, solveLive, runs = 'power' }: {
  /** what Run solves: the active rail's DC and PDN, or the signals */
  runs?: 'power' | 'si'
  layout: Layout
  onLayout: (l: Layout) => void
  tool: Tool
  onTool: (t: Tool) => void
  onOpenBoard: () => void
  onZoom: (k: ZoomKind) => void
  onExport: () => void
  onRun: () => void
  /** a run or export is in progress: Run and Export are disabled */
  running: boolean
  /** a project with a rail net is open */
  canRun: boolean
  hasBoard: boolean
  caption?: string
  /** The KiCad cross-probe toggle: given only while the link is `linked` or `other-board`. */
  crossProbe?: { on: boolean; onChange: (on: boolean) => void }
  /** Solve live board: given while the link is not off; `disabled` unless linked (or another board is open) and no run or zone refill is in progress. */
  solveLive?: { disabled: boolean; onClick: () => void }
}) {
  const focus = !layout.leftOpen && !layout.rightOpen && !layout.dockOpen
  const set = (p: Partial<Layout>) => onLayout({ ...layout, ...p })
  return (
    <div role="toolbar" aria-label="Main toolbar" data-nowrap className="nosb" style={{
      display: 'flex', alignItems: 'center', gap: 2, height: '100%', padding: '0 8px', boxSizing: 'border-box', background: '#1D2025',
      borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap',
    }}>
      <Btn icon="open" label="Open board" onClick={onOpenBoard} />
      <Btn icon="stackup" label="Stackup editor · M2" disabled />
      <Btn icon="library" label="Model library · M2" disabled />
      <Sep />
      <Btn icon="select" label="Select (S)" pressed={tool === 'select'} onClick={() => onTool('select')} />
      <Btn icon="probe" label="Probe (P)" pressed={tool === 'probe'} onClick={() => onTool('probe')} />
      <Btn icon="measure" label="Measure distance (M)" pressed={tool === 'measure'} onClick={() => onTool('measure')} />
      <Btn icon="region" label="Region for 3D view (R)" pressed={tool === 'region'} onClick={() => onTool('region')} />
      <Btn icon="fit" label="Zoom to fit (Home)" disabled={!hasBoard} onClick={() => onZoom('fit')} />
      <Btn icon="zoomIn" label="Zoom in (+)" disabled={!hasBoard} onClick={() => onZoom('in')} />
      <Btn icon="zoomOut" label="Zoom out (−)" disabled={!hasBoard} onClick={() => onZoom('out')} />
      <Btn icon="zoomSel" label="Zoom to selection (Z)" disabled={!hasBoard} onClick={() => onZoom('selection')} />
      <Sep />
      <Btn icon="left" label="Show or hide the left panel" toggle pressed={layout.leftOpen} onClick={() => set({ leftOpen: !layout.leftOpen })} />
      <Btn icon="bottom" label="Show or hide the bottom dock" toggle pressed={layout.dockOpen} onClick={() => set({ dockOpen: !layout.dockOpen })} />
      <Btn icon="right" label="Show or hide the right panel" toggle pressed={layout.rightOpen} onClick={() => set({ rightOpen: !layout.rightOpen })} />
      <Btn icon="focus" label="Maximise the board view" pressed={focus}
        onClick={() => onLayout({ ...layout, leftOpen: focus, rightOpen: focus, dockOpen: focus })} />
      <Sep />
      <Btn icon="report" label="Sign-off report (HTML)" disabled={running || !canRun} onClick={onExport} />
      {solveLive && <Btn icon="live" label="Solve live board" disabled={solveLive.disabled} onClick={solveLive.onClick} />}
      {crossProbe && (
        <label title="Select in KiCad what you select here, and the other way round" style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 11.5, color: 'var(--muted)', marginLeft: 6 }}>
          <input type="checkbox" checked={crossProbe.on} onChange={e => crossProbe.onChange(e.target.checked)} />Cross-probe
        </label>
      )}
      <div style={{ flex: '1 1 auto', minWidth: 8 }} />
      {caption && <span style={{ fontSize: 11.5, color: 'var(--muted)', marginRight: 8, overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{caption}</span>}
      <button type="button" aria-label={runs === 'si' ? 'Run signal integrity' : 'Run all (DC and PDN)'} title={runs === 'si' ? 'Run signal integrity' : 'Run all: DC IR drop, then PDN impedance'} disabled={running || !canRun} onClick={onRun}
        className="run" style={{
          display: 'flex', alignItems: 'center', gap: 6, height: 22, padding: '0 12px', flex: '0 0 auto', border: '1px solid #2F6FAE', borderRadius: 3,
          background: '#1F4D7A', color: '#EAF4FF', font: '600 12px var(--font-ui)', cursor: 'pointer',
        }}>
        <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4l14 8-14 8z" /></svg>{running ? 'Solving…' : 'Run'}
      </button>
    </div>
  )
}
