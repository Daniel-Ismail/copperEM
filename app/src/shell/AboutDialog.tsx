import { useEffect, useRef, useState } from 'react'
import { BRAND, Logo } from '../brand/Logo'
import { linkText } from '../link/format'
import { useApp } from '../store/context'

const KEYS: [string, string][] = [
  ['Wheel', 'zoom about the cursor'], ['Drag', 'pan'], ['Home / F', 'zoom to fit'], ['+ / −', 'zoom in / out'],
  ['Z', 'zoom to selection'], ['S / P / M', 'select, probe, measure'], ['Shift+click', 'add to the selection'],
  ['Double-click', 'select a track’s bus'], ['Esc', 'clear the selection'],
]

/** Help > About: the CopperEM mark and wordmark, engine version, KiCad link state and the board view keys. */
export function AboutDialog({ onClose, loadNotices }: { onClose: () => void; loadNotices?: () => Promise<string> }) {
  const version = useApp((s) => s.engine.version)
  const link = useApp((s) => s.link)
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => { close.current?.focus() }, [])
  const [notices, setNotices] = useState<{ text: string } | { error: string } | 'loading' | null>(null)
  const showNotices = () => {
    if (!loadNotices) return
    setNotices('loading')
    loadNotices().then((text) => setNotices({ text }), (e) => setNotices({ error: e instanceof Error ? e.message : String(e) }))
  }
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}
      onPointerDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div role="dialog" aria-modal="true" aria-label={`About ${BRAND}`} onKeyDown={(e) => { if (e.key === 'Escape') onClose() }}
        style={{ width: 420, background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)' }}>
        <div className="ph" style={{ height: 30 }}>{`About ${BRAND}`}</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '16px 14px 6px' }}>
          <Logo size={64} wordmark />
        </div>
        <div style={{ padding: '10px 14px', display: 'grid', gridTemplateColumns: '110px 1fr', gap: '5px 12px' }}>
          <span style={{ color: 'var(--muted)' }}>Engine</span><span className="mono">{version ?? '—'}</span>
          <span style={{ color: 'var(--muted)' }}>KiCad link</span><span>{linkText(link)}</span>
          <span style={{ color: 'var(--muted)', gridColumn: '1 / -1', marginTop: 6, textTransform: 'uppercase', letterSpacing: '.06em', fontSize: 10.5, fontWeight: 600 }}>Board view</span>
          {KEYS.flatMap(([k, v]) => [<span key={k} className="mono" style={{ color: '#D4D8DE' }}>{k}</span>, <span key={`${k}-v`} style={{ color: 'var(--text-2)' }}>{v}</span>])}
        </div>
        {notices !== null && (
          notices === 'loading' ? <div style={{ padding: '0 14px 8px', color: 'var(--muted)' }}>Loading…</div>
            : 'error' in notices ? <div role="alert" style={{ padding: '0 14px 8px', color: 'var(--fail-text)' }}>{`Third-party notices could not be read: ${notices.error}`}</div>
              : <pre role="region" aria-label="Third-party notices" tabIndex={0} className="mono"
                  style={{ margin: '0 14px 8px', height: 180, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 10.5, color: 'var(--text-2)', background: 'var(--bg-deep)', border: '1px solid var(--line)', padding: 6 }}>{notices.text}</pre>
        )}
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '6px 14px 12px' }}>
          {loadNotices && <button type="button" className="btn" onClick={showNotices}>Third-party notices</button>}
          <button ref={close} type="button" className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}
