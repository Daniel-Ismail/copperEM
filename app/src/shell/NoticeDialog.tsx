import { useEffect, useId, useRef } from 'react'
import { useApp, useAppStore } from '../store/context'

/** A message from the store the user must read (a KiCad action that was refused), as a modal; Close or Esc dismisses it. */
export function NoticeDialog() {
  const store = useAppStore()
  const notice = useApp((s) => s.notice)
  const close = useRef<HTMLButtonElement>(null)
  const titleId = useId()
  useEffect(() => { if (notice) close.current?.focus() }, [notice])
  if (!notice) return null
  const dismiss = () => store.getState().dismissNotice()
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}
      onPointerDown={(e) => { if (e.target === e.currentTarget) dismiss() }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); dismiss() } }}
        style={{ width: 440, maxWidth: 'calc(100vw - 40px)', background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)' }}>
        <div id={titleId} style={{ height: 30, display: 'flex', alignItems: 'center', padding: '0 12px', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)', color: 'var(--text)', fontWeight: 600 }}>
          {notice.title}
        </div>
        <div style={{ padding: '12px 12px 4px', color: 'var(--text)', fontSize: 12, lineHeight: 1.5, overflowWrap: 'anywhere' }}>{notice.text}</div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', padding: '10px 12px 12px' }}>
          <button ref={close} type="button" className="btn" onClick={dismiss}>Close</button>
        </div>
      </div>
    </div>
  )
}
