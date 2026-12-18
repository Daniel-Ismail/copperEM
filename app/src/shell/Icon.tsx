const PATHS = {
  open: ['M12 3v12M7 10l5 5 5-5', 'M4 17v3h16v-3'],
  stackup: ['M3 6h18M3 10h18M3 14h18M3 18h18'],
  library: ['M9 4v16M4 9h5M4 14h5'],
  select: ['M5 3l14 8-6 2-2 6z'],
  probe: ['M12 2v5M12 17v5M2 12h5M17 12h5'],
  measure: ['M3 17L17 3l4 4L7 21z', 'M7 13l2 2M10 10l2 2M13 7l2 2'],
  region: ['M20 14v6h-6M10 4H4v6'],
  fit: ['M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'],
  zoomIn: ['M20.5 20.5l-4.9-4.9M8 11h6M11 8v6'],
  zoomOut: ['M20.5 20.5l-4.9-4.9M8 11h6'],
  zoomSel: ['M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4'],
  left: ['M9 4.5v15'],
  bottom: ['M3 14h18'],
  right: ['M15 4.5v15'],
  focus: ['M14 4h6v6M10 20H4v-6M20 4l-6.5 6.5M4 20l6.5-6.5'],
  report: ['M6 3h9l3 3v15H6z', 'M9 12h6M9 16h6'],
  live: ['M3 12a9 9 0 0 1 18 0', 'M7 12a5 5 0 0 1 10 0', 'M12 12v8'],
  chevDown: ['M6 9l6 6 6-6'],
  chevUp: ['M6 15l6-6 6 6'],
} as const

export type IconName = keyof typeof PATHS

// Shapes that accompany the paths (circles / rects), as in the mockup.
function Extra({ name }: { name: IconName }) {
  switch (name) {
    case 'library': return <rect x="4" y="4" width="16" height="16" rx="1" />
    case 'region': return <rect x="4" y="4" width="16" height="16" rx="1" strokeDasharray="3 3" />
    case 'probe': return <circle cx="12" cy="12" r="3" />
    case 'zoomIn': case 'zoomOut': return <circle cx="11" cy="11" r="6.5" />
    case 'zoomSel': return <rect x="8.5" y="8.5" width="7" height="7" rx="1" />
    case 'left': case 'bottom': case 'right': return <rect x="3" y="4.5" width="18" height="15" rx="1.5" />
    default: return null
  }
}

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth={name.startsWith('chev') ? 2 : 1.8} aria-hidden="true">
      <Extra name={name} />
      {PATHS[name].map((d) => <path key={d} d={d} />)}
    </svg>
  )
}
