import { useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { HINTS, type HintKey } from './hints'

const W = 280, GAP = 6, EDGE = 8

/** The small `i` beside a field's label. Hover, keyboard focus or a click shows what the field is and what to enter; Esc hides it. */
export function Hint({ k }: { k: HintKey }) {
  const h: { title: string; what: string; enter: string; example?: string } = HINTS[k]
  const id = useId()
  const button = useRef<HTMLButtonElement>(null)
  const [at, setAt] = useState<{ left: number; top?: number; bottom?: number } | null>(null)
  const show = () => {
    const r = button.current!.getBoundingClientRect()
    const left = Math.max(EDGE, Math.min(r.left, window.innerWidth - W - EDGE))
    // below the button, or above it in the lower half of the window, so that it is never cut off
    setAt(r.bottom < window.innerHeight / 2 ? { left, top: r.bottom + GAP } : { left, bottom: window.innerHeight - r.top + GAP })
  }
  const hide = () => setAt(null)
  useEffect(() => {
    if (!at) return
    // Esc closes the hint only, not the window it is in
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); hide() } }
    document.addEventListener('keydown', key, true)
    document.addEventListener('scroll', hide, true)
    return () => { document.removeEventListener('keydown', key, true); document.removeEventListener('scroll', hide, true) }
  }, [at])
  return (
    <>
      <button ref={button} type="button" className="hint" aria-label={`About ${h.title}`} aria-describedby={at ? id : undefined}
        onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide} onClick={show}>i</button>
      {at && createPortal(
        <div id={id} role="tooltip" style={{
          position: 'fixed', ...at, width: W, boxSizing: 'border-box', zIndex: 3000, padding: '8px 10px', pointerEvents: 'none', whiteSpace: 'normal',
          background: '#0E1013', border: '1px solid #3A4048', borderRadius: 3, boxShadow: '0 6px 18px rgba(0,0,0,.5)', fontSize: 11.5, lineHeight: '16px', color: 'var(--text-2)',
        }}>
          <div style={{ color: 'var(--text)', fontWeight: 600 }}>{h.title}</div>
          <div>{h.what}</div>
          <div style={{ marginTop: 6 }}><span style={{ color: 'var(--text)' }}>Enter: </span>{h.enter}</div>
          {h.example && <div style={{ marginTop: 6 }}><span style={{ color: 'var(--text)' }}>Example: </span>{h.example}</div>}
        </div>, document.body)}
    </>
  )
}
