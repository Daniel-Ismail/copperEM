export type ViewId = 'classification' | 'board' | 'pdn' | 'si' | 'view3d'

const TABS: { id: ViewId; label: string; withNet?: boolean; disabled?: boolean }[] = [
  { id: 'classification', label: 'Net classification' },
  { id: 'board', label: 'Board · DC IR drop', withNet: true },
  { id: 'pdn', label: 'PDN impedance', withNet: true },
  { id: 'si', label: 'Signal integrity' },
  { id: 'view3d', label: '3D view', withNet: true },
]

export function Tabs({ active, onChange, railNet }: { active: ViewId; onChange: (v: ViewId) => void; railNet?: string }) {
  return (
    <div role="tablist" aria-label="Views" data-nowrap className="nosb views" style={{ display: 'flex', height: '100%', background: 'var(--panel)', borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap' }}>
      {TABS.map((t) => (
        <button key={t.id} role="tab" className="tab" aria-selected={t.id === active}
          aria-disabled={t.disabled ? 'true' : undefined}
          style={t.id === active ? { background: '#131518' } : undefined}
          onClick={() => { if (!t.disabled) onChange(t.id) }}>
          {t.label}
          {t.withNet && railNet && <span className="mono tab-net" style={{ fontSize: 11, color: 'var(--muted)' }}>{railNet}</span>}
        </button>
      ))}
    </div>
  )
}
