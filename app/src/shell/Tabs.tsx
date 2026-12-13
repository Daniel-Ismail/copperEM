export type ViewId = 'classification' | 'board' | 'pdn'

const TABS: { id: ViewId | 'fields'; label: string; net?: string; disabled?: boolean }[] = [
  { id: 'classification', label: 'Net classification' },
  { id: 'board', label: 'Board · DC IR drop', net: '+0V85_CORE' },
  { id: 'pdn', label: 'PDN impedance', net: '+0V85_CORE' },
  { id: 'fields', label: '3D fields · M3', disabled: true },
]

export function Tabs({ active, onChange }: { active: ViewId; onChange: (v: ViewId) => void }) {
  return (
    <div role="tablist" className="nosb" style={{ display: 'flex', height: '100%', background: 'var(--panel)', borderBottom: '1px solid var(--line)', overflow: 'hidden', whiteSpace: 'nowrap' }}>
      {TABS.map((t) => (
        <button key={t.id} role="tab" className="tab" aria-selected={t.id === active}
          aria-disabled={t.disabled ? 'true' : undefined}
          style={t.id === active ? { background: '#131518' } : undefined}
          onClick={() => { if (!t.disabled) onChange(t.id as ViewId) }}>
          {t.label}
          {t.net && <span className="mono" style={{ fontSize: 11, color: 'var(--muted)' }}>{t.net}</span>}
        </button>
      ))}
    </div>
  )
}
