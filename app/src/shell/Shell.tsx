import { useRef, type ReactNode } from 'react'
import { Splitter } from './Splitter'

export interface Layout { leftOpen: boolean; rightOpen: boolean; dockOpen: boolean; dockPx: number }

export const LEFT_PX = 264
export const RIGHT_PX = 300
export const DOCK_MIN_PX = 96
export const DOCK_COLLAPSED_PX = 26
export const DOCK_MAX_FRACTION = 0.4
export const DOCK_MAX_PX = 4000

const region = (extra: React.CSSProperties): React.CSSProperties => ({ minWidth: 0, minHeight: 0, overflow: 'hidden', ...extra })
const panel = (side: 'left' | 'right', open: boolean): React.CSSProperties => region({
  display: 'flex', flexDirection: 'column', background: 'var(--panel)',
  [side === 'left' ? 'borderRight' : 'borderLeft']: open ? '1px solid var(--line)' : 0,
})

/** Fixed docked shell: slots for menu, toolbar, left, centre (tabs, view, dock), right and status. */
export function Shell({ menu, toolbar, left, right, tabs, center, dock, status, layout, onLayout, rightWidth }: {
  menu: ReactNode; toolbar: ReactNode; left: ReactNode; right: ReactNode; tabs?: ReactNode
  center: ReactNode; dock: ReactNode; status: ReactNode
  layout: Layout; onLayout: (l: Layout) => void
  /** a CSS width for what is in `right` in place of the panel's own; the panel is then open whatever `layout` says */
  rightWidth?: string
}) {
  const rightOpen = layout.rightOpen || !!rightWidth
  const centre = useRef<HTMLElement>(null)
  // The rendered cap of the dock row (40 % of the centre); the hard limit before the centre is laid out.
  const capPx = () => {
    const h = centre.current?.clientHeight ?? 0
    return h > 0 ? Math.max(DOCK_MIN_PX, Math.floor(h * DOCK_MAX_FRACTION)) : DOCK_MAX_PX
  }
  // Open dock: at least 96px, at most 40% of the centre, so the board row keeps the larger share at any window size.
  const dockRow = layout.dockOpen ? `minmax(${DOCK_MIN_PX}px, min(${Math.max(DOCK_MIN_PX, layout.dockPx)}px, ${DOCK_MAX_FRACTION * 100}%))` : `${DOCK_COLLAPSED_PX}px`
  return (
    <div data-region="shell" style={{ display: 'grid', height: '100%', gridTemplateRows: '24px 30px minmax(0, 1fr) 22px', background: 'var(--bg)' }}>
      <div style={region({})}>{menu}</div>
      <div style={region({})}>{toolbar}</div>
      <div data-region="main" style={{ display: 'grid', minHeight: 0, gridTemplateColumns: `${layout.leftOpen ? LEFT_PX : 0}px minmax(0, 1fr) ${rightWidth ?? `${layout.rightOpen ? RIGHT_PX : 0}px`}` }}>
        <aside data-region="left" inert={!layout.leftOpen} style={panel('left', layout.leftOpen)}>{left}</aside>
        <section ref={centre} data-region="centre" style={region({ display: 'grid', background: '#131518', gridTemplateRows: `26px minmax(0, 1fr) ${layout.dockOpen ? 5 : 0}px ${dockRow}` })}>
          <div style={region({})}>{tabs}</div>
          <div style={region({ position: 'relative' })}>{center}</div>
          {layout.dockOpen
            ? <Splitter valuePx={layout.dockPx} maxPx={capPx} onChange={(px) => onLayout({ ...layout, dockPx: Math.min(DOCK_MAX_PX, Math.max(DOCK_MIN_PX, Math.round(px))) })} />
            : <div />}
          <div data-region="dock" style={region({ background: 'var(--panel)', display: 'flex', flexDirection: 'column' })}>{dock}</div>
        </section>
        <aside data-region="right" inert={!rightOpen} style={panel('right', rightOpen)}>{right}</aside>
      </div>
      <div style={region({})}>{status}</div>
    </div>
  )
}
