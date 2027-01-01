import { useShallow } from 'zustand/react/shallow'
import { isStale } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import { progressText, type SiColour } from '../store/si'

const BY: { id: SiColour; label: string }[] = [
  { id: 'target', label: 'Against target' },
  { id: 'z', label: 'Impedance' },
  { id: 'delay', label: 'Delay' },
]

/** The row above the board on the Signal integrity tab: colouring, how the checks stand, set-up, cancel and report. */
export function SiBar() {
  const store = useAppStore()
  const { by, run, hasSi, phase, running, hasBoard } = useApp(useShallow((s) => ({
    by: s.siColour, run: s.siRun, hasSi: !!s.project?.si, phase: s.phase, running: s.running !== null, hasBoard: !!s.project,
  })))
  const st = store.getState
  const solving = phase === 'si'
  const n = (x: string) => run.result?.checks.filter((c) => c.status === x).length ?? 0
  const summary = solving ? progressText(run.progress)
    : run.error ? run.error
      : run.result ? [`${n('pass') + n('warn')} pass`, `${n('fail')} fail`, `${n('held')} not signed off`].join(' · ') + (isStale(run) ? ' · from before the last change' : '')
        : ''
  return (
    <>
      <span style={{ color: 'var(--muted)' }}>Colour by</span>
      <div role="radiogroup" aria-label="Colour by" style={{ display: 'flex', flex: '0 0 auto', gap: 1, padding: 2, background: '#111316', border: '1px solid var(--line)', borderRadius: 3 }}>
        {BY.map((o) => <button key={o.id} role="radio" className="seg" aria-checked={by === o.id} onClick={() => st().setSiColour(o.id)}>{o.label}</button>)}
      </div>
      <span role="status" aria-label="Signal integrity status" title={summary} style={{
        flex: '1 1 0', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', textAlign: 'right', color: run.error && !solving ? 'var(--fail-text)' : 'var(--text-2)',
      }}>{summary}</span>
      {solving ? (
        <button type="button" className="btn" style={{ height: 22 }} disabled={!run.jobId} onClick={() => void st().cancelSi()}>Cancel</button>
      ) : (
        <>
          <button type="button" className="btn" style={{ height: 22 }} disabled={!hasBoard || running} onClick={() => st().setSiOpen(true)}>Set up…</button>
          <button type="button" className="btn" style={{ height: 22 }} disabled={!hasSi || running} onClick={() => void st().exportSiReport()}>Report…</button>
        </>
      )}
    </>
  )
}
