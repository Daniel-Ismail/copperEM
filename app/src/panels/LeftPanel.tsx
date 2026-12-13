import { DisplayPanel } from './DisplayPanel'
import { LayersPanel } from './LayersPanel'
import { NetTree } from './NetTree'

/** The docked left column: Board (natural height), Nets & buses (fills, scrolls inside), Display (natural height). */
export function LeftPanel() {
  return (
    <aside aria-label="Left panel" style={{
      display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0, overflow: 'hidden', background: 'var(--panel)',
      borderRight: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <LayersPanel />
      <NetTree />
      <DisplayPanel />
    </aside>
  )
}
