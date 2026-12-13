import { Tag } from '../board/overlays/Tag'
import { useApp, useAppStore } from '../store/context'
import { diskReloadShown, staleResultShown } from '../store/store'

const STRIP: React.CSSProperties = {
  flex: '0 0 26px', height: 26, boxSizing: 'border-box', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px',
  background: '#2A2414', borderBottom: '1px solid #4A3F1E', color: '#F2DFA8', whiteSpace: 'nowrap', overflow: 'hidden',
}
const BTN: React.CSSProperties = { height: 20, padding: '0 8px', flex: '0 0 auto' }

/**
 * A strip above the view while a stale DC or PDN result is on screen (never without one, Task 8 minor), with Re-solve;
 * or, when the board file changed on disk and no result speaks for it, `Board changed on disk — Reload` (I17). Reload
 * re-opens the board without solving; it is offered whenever a change on disk is pending.
 */
export function StaleBanner() {
  const store = useAppStore()
  const stale = useApp(staleResultShown)
  const reloadOnly = useApp(diskReloadShown)
  const pending = useApp((s) => s.diskChange)
  const onDisk = useApp((s) => s.staleReason === 'disk')
  const running = useApp((s) => s.running !== null)
  const noRail = useApp((s) => !s.project?.rails[s.activeRail]?.net)
  if (!stale && !reloadOnly) return null
  const reload = pending && (
    <button type="button" className="btn" style={BTN} disabled={running}
      onClick={() => { void store.getState().reloadBoard() }}>Reload</button>
  )
  if (!stale) {
    return (
      <div role="alert" aria-label="Board changed on disk" data-nowrap style={STRIP}>
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>Board changed on disk — Reload to show the new copper.</span>
        <div style={{ flex: '1 1 auto' }} />
        {reload}
      </div>
    )
  }
  return (
    <div role="alert" aria-label="Stale results" data-nowrap style={STRIP}>
      <Tag text="STALE" />
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>
        {onDisk
          ? 'Board file changed on disk — results are stale.'
          : 'Results are stale: the board or the analysis setup changed after they were solved.'}
      </span>
      <div style={{ flex: '1 1 auto' }} />
      {reload}
      <button type="button" className="btn" style={BTN} disabled={running || noRail}
        onClick={() => { void store.getState().runAll() }}>Re-solve</button>
    </div>
  )
}
