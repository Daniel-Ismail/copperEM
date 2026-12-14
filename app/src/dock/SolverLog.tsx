import { useLayoutEffect, useRef } from 'react'
import type { LogLine } from '../engine/types'
import { useApp } from '../store/context'
import { RefillButton } from './RefillButton'

const pad = (n: number) => String(n).padStart(2, '0')
const stamp = (t: number) => { const d = new Date(t); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` }

/** Line colour: result warnings by their severity, other lines by level. */
function colour(l: LogLine): string {
  if (l.severity === 'unvalidated') return 'var(--violet)'
  if (l.severity === 'caution') return 'var(--warn)'
  if (l.severity === 'info') return 'var(--muted)'
  return l.level === 'error' ? 'var(--fail-text)' : l.level === 'warn' ? 'var(--warn)' : 'var(--text-2)'
}

/** The Solver log dock tab: engine messages, run progress and result warnings, time-stamped; follows new lines. */
export function SolverLog() {
  const log = useApp((s) => s.log)
  const ref = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  useLayoutEffect(() => {
    const el = ref.current
    if (el && atEnd.current) el.scrollTop = el.scrollHeight
  }, [log.length])
  return (
    <div ref={ref} role="log" aria-label="Solver log" className="mono"
      onScroll={(e) => { const el = e.currentTarget; atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24 }}
      style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto', padding: '6px 12px', fontSize: 11.5, lineHeight: 1.6, userSelect: 'text' }}>
      {log.length === 0 && <div style={{ color: 'var(--muted)', fontFamily: 'var(--font-ui)' }}>No engine messages yet.</div>}
      {log.map((l, i) => (
        <div key={i} data-level={l.level} data-severity={l.severity} style={{ color: colour(l), whiteSpace: 'pre-wrap' }}>
          <span data-time style={{ color: '#6A717B', marginRight: 10 }}>{stamp(l.t)}</span>
          {l.severity && <span style={{ marginRight: 6 }}>[{l.severity}]</span>}
          <span>{l.text}</span>
          {(l.code === 'ZONE-STALE' || l.code === 'ZONE-UNFILLED') && <RefillButton style={{ marginLeft: 10, height: 18 }} />}
        </div>
      ))}
    </div>
  )
}
