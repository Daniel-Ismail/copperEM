import { useEffect, useId, useRef, useSyncExternalStore } from 'react'
import { answerUnsaved, currentUnsavedRequest, subscribeUnsavedRequests, type UnsavedRequest } from './unsavedPrompt'

/** Host of the unsaved-changes question (I7): mounted once by the app, a modal while a question is open. */
export function UnsavedDialog() {
  const req = useSyncExternalStore(subscribeUnsavedRequests, currentUnsavedRequest, currentUnsavedRequest)
  return req ? <Dialog key={req.id} req={req} /> : null
}

function Dialog({ req }: { req: UnsavedRequest }) {
  const save = useRef<HTMLButtonElement>(null)
  const titleId = useId()
  useEffect(() => { save.current?.focus() }, [])
  const cancel = () => answerUnsaved(req.id, 'cancel')
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}
      onPointerDown={(e) => { if (e.target === e.currentTarget) cancel() }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId}
        onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); cancel() } }}
        style={{ width: 440, maxWidth: 'calc(100vw - 40px)', background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)' }}>
        <div id={titleId} style={{ height: 30, display: 'flex', alignItems: 'center', padding: '0 12px', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)', color: 'var(--text)', fontWeight: 600 }}>
          Unsaved changes
        </div>
        <div style={{ padding: '12px 12px 4px', color: 'var(--text)', fontSize: 12, lineHeight: 1.5, overflowWrap: 'anywhere' }}>
          <span className="mono">{req.what}</span> has unsaved changes (rails, net classes or confirmations). Save them first?
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '10px 12px 12px' }}>
          <button type="button" className="btn" onClick={cancel}>Cancel</button>
          <button type="button" className="btn" onClick={() => answerUnsaved(req.id, 'discard')}>Discard</button>
          <button ref={save} type="button" className="btn" onClick={() => answerUnsaved(req.id, 'save')}
            style={{ background: '#1F4D7A', borderColor: '#2F6FAE', color: '#EAF4FF', fontWeight: 600, minWidth: 64 }}>Save</button>
        </div>
      </div>
    </div>
  )
}
