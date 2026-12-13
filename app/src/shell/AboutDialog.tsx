import { useEffect, useRef } from 'react'
import { BRAND, Logo } from '../brand/Logo'
import { useApp } from '../store/context'

const KEYS: [string, string][] = [
  ['Wheel', 'zoom about the cursor'], ['Drag', 'pan'], ['Home / F', 'zoom to fit'], ['+ / −', 'zoom in / out'],
  ['Z', 'zoom to selection'], ['S / P / M', 'select, probe, measure'], ['Shift+click', 'add to the selection'],
  ['Double-click', 'select a track’s bus'], ['Esc', 'clear the selection'],
]

/** Help > About: the CopperEM mark and wordmark, engine version, KiCad link state and the board view keys. */
export function AboutDialog({ onClose }: { onClose: () => void }) {
  const version = useApp((s) => s.engine.version)
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => { close.current?.focus() }, [])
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
          <span style={{ color: 'var(--muted)' }}>KiCad link</span><span>off</span>
          <span style={{ color: 'var(--muted)', gridColumn: '1 / -1', marginTop: 6, textTransform: 'uppercase', letterSpacing: '.06em', fontSize: 10.5, fontWeight: 600 }}>Board view</span>
          {KEYS.flatMap(([k, v]) => [<span key={k} className="mono" style={{ color: '#D4D8DE' }}>{k}</span>, <span key={`${k}-v`} style={{ color: 'var(--text-2)' }}>{v}</span>])}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', padding: '6px 14px 12px' }}>
          <button ref={close} type="button" className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  )
}
