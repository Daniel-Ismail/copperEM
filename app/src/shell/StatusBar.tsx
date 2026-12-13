import type { ReactNode } from 'react'

export function StatusBar({ left, right }: { left?: ReactNode; right?: ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 16, height: '100%', padding: '0 10px', background: '#1F4D7A', color: '#EAF4FF', fontSize: 11.5, whiteSpace: 'nowrap', overflow: 'hidden' }}>
      {left}
      <div style={{ flex: '1 1 auto' }} />
      {right}
    </div>
  )
}
