const MENUS = ['File', 'Edit', 'View', 'Analysis', 'Models', 'Tools', 'Window', 'Help']

export function MenuBar({ caption }: { caption?: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 2, height: '100%', padding: '0 8px', background: 'var(--panel)', borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap' }}>
      <svg width="14" height="14" viewBox="0 0 26 26" aria-hidden="true" style={{ marginRight: 6 }}>
        <rect x="1" y="1" width="24" height="24" rx="4" fill="#1C2A38" stroke="#3B6E99" />
        <path d="M5 17 C9 6, 13 6, 13 13 S17 20, 21 9" fill="none" stroke="#6CB6FF" strokeWidth="2.2" strokeLinecap="round" />
      </svg>
      <span style={{ fontWeight: 600, color: '#E3E6EA', marginRight: 10, fontSize: 12 }}>EM Solver</span>
      {MENUS.map((m) => <button key={m} className="mb">{m}</button>)}
      <div style={{ flex: '1 1 auto' }} />
      {caption && <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>{caption}</span>}
    </div>
  )
}
