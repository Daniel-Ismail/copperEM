import { useRef } from 'react'

/** Horizontal splitter above the dock: dragging up grows the dock. */
export function Splitter({ valuePx, onChange }: { valuePx: number; onChange: (px: number) => void }) {
  const drag = useRef<{ y: number; px: number } | null>(null)
  return (
    <div role="separator" aria-orientation="horizontal" aria-label="Drag to resize the dock"
      style={{ cursor: 'row-resize', background: 'var(--panel)', borderTop: '1px solid var(--line)', touchAction: 'none' }}
      onPointerDown={(e) => { drag.current = { y: e.clientY, px: valuePx }; e.currentTarget.setPointerCapture(e.pointerId) }}
      onPointerMove={(e) => { if (drag.current) onChange(drag.current.px + (drag.current.y - e.clientY)) }}
      onPointerUp={() => { drag.current = null }} />
  )
}
