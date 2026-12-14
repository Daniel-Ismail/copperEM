import { AnalysisSetup } from './AnalysisSetup'
import { CursorPanel } from './CursorPanel'
import { Distribution } from './Distribution'
import { RunQuality } from './RunQuality'
import { SelectionPanel } from './SelectionPanel'
import { ViaTable } from './ViaTable'

/**
 * The docked right column, top to bottom as the mockup: Cursor, Selection, Distribution over plane area, Analysis setup,
 * Run quality. One internally scrolling column; each section header sticks to the top while its body scrolls.
 */
export function RightPanel() {
  return (
    <aside aria-label="Right panel" className="nosb" style={{
      height: '100%', minHeight: 0, overflowY: 'auto', overflowX: 'hidden', background: 'var(--panel)',
      borderLeft: '1px solid var(--line)', whiteSpace: 'nowrap',
    }}>
      <CursorPanel />
      <SelectionPanel />
      <Distribution />
      <ViaTable />
      <AnalysisSetup />
      <RunQuality />
    </aside>
  )
}
