export type MenuItem = { label: string; disabled?: boolean; onSelect: () => void }

const ITEM_H = 24
const MENU_W = 168

/** In-app context menu for the board (styled like the mockup's tooltip panel); kept inside the view. */
export function ContextMenu({ sx, sy, w, h, items, onClose }: {
  sx: number; sy: number; w: number; h: number; items: MenuItem[]; onClose: () => void
}) {
  const left = Math.max(0, Math.min(sx, w - MENU_W - 4))
  const top = Math.max(0, Math.min(sy, h - items.length * ITEM_H - 10))
  return (
    <div data-ui role="menu" aria-label="Board" style={{
      position: 'absolute', left, top, width: MENU_W, padding: '4px 0', background: 'rgba(14,16,19,.97)',
      border: '1px solid #3A4048', borderRadius: 3, boxShadow: '0 4px 14px rgba(0,0,0,.45)', zIndex: 2,
    }}
    onContextMenu={(e) => e.preventDefault()}>
      {items.map((it) => (
        <button key={it.label} role="menuitem" className="cm-item" disabled={it.disabled}
          onClick={() => { onClose(); if (!it.disabled) it.onSelect() }}>
          {it.label}
        </button>
      ))}
    </div>
  )
}
