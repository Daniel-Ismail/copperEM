import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

/**
 * One menu entry. An item with no M1 feature behind it carries `hint` (`M2` / `M3`) and is disabled, never inert; an M1
 * item may be `disabled` for the moment (e.g. while a run is in progress). `checked` makes it a checkbox, `radio` a
 * radio item.
 */
export interface MenuItem { label: string; onSelect?: () => void; disabled?: boolean; hint?: string; shortcut?: string; checked?: boolean; radio?: boolean }
export type MenuEntry = MenuItem | 'separator'
export interface Menu { label: string; items: MenuEntry[] }

const isOff = (it: MenuItem) => !!it.disabled || !!it.hint || !it.onSelect

function Logo() {
  return (
    <svg width="14" height="14" viewBox="0 0 26 26" aria-hidden="true" style={{ marginRight: 6, flex: '0 0 14px' }}>
      <rect x="1" y="1" width="24" height="24" rx="4" fill="#1C2A38" stroke="#3B6E99" />
      <path d="M5 17 C9 6, 13 6, 13 13 S17 20, 21 9" fill="none" stroke="#6CB6FF" strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  )
}

/** The menu bar: desktop-style menus (click opens, hover switches while one is open, Esc or a click outside closes). */
export function MenuBar({ caption, menus = [] }: { caption?: string; menus?: Menu[] }) {
  const [open, setOpen] = useState<{ label: string; x: number; y: number } | null>(null)
  const bar = useRef<HTMLDivElement>(null)
  const drop = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(null) }
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node
      if (!bar.current?.contains(t) && !drop.current?.contains(t)) setOpen(null)
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onDown)
    return () => { document.removeEventListener('keydown', onKey); document.removeEventListener('pointerdown', onDown) }
  }, [open])

  const show = (label: string, el: HTMLElement) => {
    const r = el.getBoundingClientRect()
    setOpen({ label, x: r.left, y: r.bottom })
  }
  const menu = open ? menus.find((m) => m.label === open.label) : undefined

  return (
    <div ref={bar} role="menubar" data-nowrap style={{
      display: 'flex', alignItems: 'center', gap: 2, height: '100%', padding: '0 8px', background: 'var(--panel)',
      borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap', boxSizing: 'border-box',
    }}>
      <Logo />
      <span style={{ fontWeight: 600, color: '#E3E6EA', marginRight: 10, fontSize: 12, flex: '0 0 auto' }}>EM Solver</span>
      {menus.map((m) => (
        <button key={m.label} role="menuitem" aria-haspopup="menu" aria-expanded={open?.label === m.label} className="mb"
          style={{ flex: '0 0 auto', ...(open?.label === m.label ? { background: '#2A2E35' } : {}) }}
          onClick={(e) => (open?.label === m.label ? setOpen(null) : show(m.label, e.currentTarget))}
          onMouseEnter={(e) => { if (open && open.label !== m.label) show(m.label, e.currentTarget) }}>
          {m.label}
        </button>
      ))}
      <div style={{ flex: '1 1 auto', minWidth: 8 }} />
      {caption && <span className="mono" style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{caption}</span>}
      {menu && open && createPortal(
        <div ref={drop} role="menu" aria-label={menu.label} style={{
          position: 'fixed', left: open.x, top: open.y, zIndex: 1500, minWidth: 240, padding: '4px 0', background: '#1F2227',
          border: '1px solid #343941', borderRadius: 3, boxShadow: '0 8px 24px rgba(0,0,0,.45)', font: '12px var(--font-ui)',
        }}>
          {menu.items.map((it, i) => (it === 'separator'
            ? <div key={`s${i}`} role="separator" style={{ height: 1, margin: '4px 0', background: '#2E333A' }} />
            : <Item key={it.label} it={it} onDone={() => setOpen(null)} />))}
        </div>,
        document.body,
      )}
    </div>
  )
}

function Item({ it, onDone }: { it: MenuItem; onDone: () => void }) {
  const off = isOff(it)
  const role = it.radio ? 'menuitemradio' : it.checked !== undefined ? 'menuitemcheckbox' : 'menuitem'
  return (
    <button type="button" role={role} aria-disabled={off ? 'true' : undefined}
      aria-checked={role === 'menuitem' ? undefined : !!it.checked} className="cm-item"
      style={{ gap: 8, paddingLeft: 8, ...(off ? { color: '#6A717B', cursor: 'default' } : {}) }}
      onClick={() => { if (off) return; onDone(); it.onSelect!() }}>
      <span aria-hidden="true" style={{ width: 14, flex: '0 0 14px', color: 'var(--accent)', textAlign: 'center' }}>
        {it.checked ? (it.radio ? '•' : '✓') : ''}
      </span>
      <span style={{ flex: '1 1 auto' }}>{it.label}</span>
      {it.hint
        ? <span style={{ font: '600 9.5px var(--font-ui)', letterSpacing: '.04em', color: '#9AA2AD', border: '1px solid #3A3F47', borderRadius: 2, padding: '0 4px', marginLeft: 16 }}>{it.hint}</span>
        : it.shortcut ? <span className="mono" style={{ fontSize: 11, color: 'var(--muted)', marginLeft: 16 }}>{it.shortcut}</span> : null}
    </button>
  )
}
