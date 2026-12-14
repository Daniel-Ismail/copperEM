import { useRef } from 'react'

/**
 * Horizontal splitter above the dock: dragging up grows the dock. `maxPx` is the rendered cap, read when the drag starts
 * and on every move, so a stored height above the cap never leaves a dead zone when dragging back.
 */
export function Splitter({ valuePx, maxPx, onChange }: { valuePx: number; maxPx: () => number; onChange: (px: number) => void }) {
  const drag = useRef<{ y: number; px: number } | null>(null)
  return (
    <div role="separator" aria-orientation="horizontal" aria-label="Drag to resize the dock"
      style={{ cursor: 'row-resize', background: 'var(--panel)', borderTop: '1px solid var(--line)', touchAction: 'none' }}
      onPointerDown={(e) => { drag.current = { y: e.clientY, px: Math.min(valuePx, maxPx()) }; e.currentTarget.setPointerCapture(e.pointerId) }}
      onPointerMove={(e) => { if (drag.current) onChange(Math.min(maxPx(), drag.current.px + (drag.current.y - e.clientY))) }}
      onPointerUp={() => { drag.current = null }} />
  )
}
