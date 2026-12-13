import { Tag } from '../board/overlays/Tag'
import { useApp, useAppStore } from '../store/context'
import { staleResultShown } from '../store/store'

/** A strip above the view while a stale DC or PDN result is on screen (never without one, Task 8 minor), with Re-solve. */
export function StaleBanner() {
  const store = useAppStore()
  const show = useApp(staleResultShown)
  const onDisk = useApp((s) => s.staleReason === 'disk')
  const disabled = useApp((s) => s.running !== null || !s.project?.rails[s.activeRail]?.net)
  if (!show) return null
  return (
    <div role="alert" aria-label="Stale results" data-nowrap style={{
      flex: '0 0 26px', height: 26, boxSizing: 'border-box', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px',
      background: '#2A2414', borderBottom: '1px solid #4A3F1E', color: '#F2DFA8', whiteSpace: 'nowrap', overflow: 'hidden',
    }}>
      <Tag text="STALE" />
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>
        {onDisk
          ? 'Board file changed on disk — results are stale.'
          : 'Results are stale: the board or the analysis setup changed after they were solved.'}
      </span>
      <div style={{ flex: '1 1 auto' }} />
      <button type="button" className="btn" style={{ height: 20, padding: '0 8px', flex: '0 0 auto' }} disabled={disabled}
        onClick={() => { void store.getState().runAll() }}>Re-solve</button>
    </div>
  )
}
