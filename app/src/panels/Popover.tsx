import { useEffect } from 'react'
import { createPortal } from 'react-dom'

export type PopItem = { label: string; swatch?: string; checked?: boolean; disabled?: boolean; onSelect: () => void }

const ITEM_H = 24
const W = 176

/** In-app popup menu at a window position (no browser menu or prompt); closes on Escape or a press outside. */
export function Popover({ x, y, label, items, onClose }: {
  x: number; y: number; label: string; items: PopItem[]; onClose: () => void
}) {
  useEffect(() => {
    const down = (e: PointerEvent) => { if (!(e.target as Element | null)?.closest?.('[data-popover]')) onClose() }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('pointerdown', down, true)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', down, true); document.removeEventListener('keydown', key) }
  }, [onClose])
  const left = Math.max(0, Math.min(x, window.innerWidth - W - 4))
  const top = Math.max(0, Math.min(y, window.innerHeight - items.length * ITEM_H - 10))
  return createPortal(
    <div data-popover role="menu" aria-label={label} onContextMenu={(e) => e.preventDefault()} style={{
      position: 'fixed', left, top, width: W, padding: '4px 0', background: 'rgba(14,16,19,.97)', border: '1px solid #3A4048',
      borderRadius: 3, boxShadow: '0 4px 14px rgba(0,0,0,.45)', zIndex: 50,
    }}>
      {items.map((it) => (
        <button key={it.label} role="menuitem" className="cm-item" disabled={it.disabled} style={{ gap: 8, ...(it.checked ? { color: 'var(--accent)', fontWeight: 600 } : null) }} aria-current={it.checked || undefined}
          onClick={() => { onClose(); if (!it.disabled) it.onSelect() }}>
          {it.swatch && <span style={{ width: 3, height: 12, flex: '0 0 3px', background: it.swatch }} />}
          <span>{it.label}</span>
        </button>
      ))}
    </div>,
    document.body,
  )
}
