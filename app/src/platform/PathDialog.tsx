import { useEffect, useId, useRef, useState, useSyncExternalStore } from 'react'
import { answerPath, currentPathRequest, subscribePathRequests, type PathRequest } from './pathPrompt'

/** Host of the in-app path question (browser platform): mounted once by the app, shows a modal while a question is open. */
export function PathDialog() {
  const req = useSyncExternalStore(subscribePathRequests, currentPathRequest, currentPathRequest)
  return req ? <Dialog key={req.id} req={req} /> : null
}

function Dialog({ req }: { req: PathRequest }) {
  const [value, setValue] = useState(req.initial)
  const input = useRef<HTMLInputElement>(null)
  const titleId = useId()
  useEffect(() => { input.current?.focus(); input.current?.select() }, [])
  const ok = () => { if (value.trim()) answerPath(req.id, value) }
  const cancel = () => answerPath(req.id, null)
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}
      onPointerDown={(e) => { if (e.target === e.currentTarget) cancel() }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId}
        onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); cancel() } }}
        style={{ width: 560, maxWidth: 'calc(100vw - 40px)', background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)' }}>
        <div id={titleId} style={{ height: 30, display: 'flex', alignItems: 'center', padding: '0 12px', background: 'var(--panel-head)', borderBottom: '1px solid var(--line)', color: 'var(--text)', fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {req.message}
        </div>
        <div style={{ padding: '12px 12px 4px' }}>
          <input ref={input} className="mono" aria-label="Path" value={value} spellCheck={false} placeholder="/absolute/path"
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') { e.preventDefault(); ok() }
              else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancel() }
            }}
            style={{ width: '100%', boxSizing: 'border-box', height: 26, padding: '0 8px', border: '1px solid #343941', borderRadius: 3, background: '#141619', color: 'var(--text)', fontSize: 12, userSelect: 'text' }} />
          <div style={{ color: 'var(--muted)', fontSize: 11, marginTop: 6 }}>Absolute path on this computer · Enter to confirm, Esc to cancel</div>
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '10px 12px 12px' }}>
          <button type="button" className="btn" onClick={cancel}>Cancel</button>
          <button type="button" className="btn" disabled={!value.trim()} onClick={ok}
            style={{ background: '#1F4D7A', borderColor: '#2F6FAE', color: '#EAF4FF', fontWeight: 600, minWidth: 64 }}>OK</button>
        </div>
      </div>
    </div>
  )
}
