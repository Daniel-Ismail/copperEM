import { useApp, useAppStore } from '../store/context'

/**
 * `Refill zones in KiCad`: a user's button press (the only way a refill starts). Enabled while linked to KiCad and nothing
 * runs; shows `Refilling…` while the one refill in flight runs.
 */
export function RefillButton({ style }: { style?: React.CSSProperties }) {
  const store = useAppStore()
  const linked = useApp((s) => s.link.state === 'linked')
  const busy = useApp((s) => s.running !== null || s.opening)
  const refilling = useApp((s) => s.refilling)
  return (
    <button type="button" className="btn" disabled={!linked || busy || refilling} aria-busy={refilling || undefined}
      title={linked ? 'Fill every zone of the board open in KiCad' : 'Needs the KiCad link'}
      style={{ height: 22, padding: '0 8px', ...style }}
      onClick={(e) => { e.stopPropagation(); void store.getState().refillZones() }}>
      {refilling ? 'Refilling…' : 'Refill zones in KiCad'}
    </button>
  )
}
