/** The mark of a load current that is a suggestion, and the one click that makes it the user's own. */
export function Assumed({ part, why, tag = 'assumed', disabled, onConfirm }: { part: string; why: string; tag?: string; disabled?: boolean; onConfirm: () => void }) {
  return (
    <button type="button" className="btn" aria-label={`Confirm ${part} current`} disabled={disabled} onClick={onConfirm}
      title={`${tag === 'datasheet' ? 'From a datasheet' : tag === 'assumed' ? 'Assumed' : 'Worked out from its loads'}: ${why}. Click when you have checked it; until then the rail is not signed off.`}
      style={{ flex: '0 0 auto', height: 20, padding: '0 6px', fontSize: 10.5, color: 'var(--warn)', borderColor: '#6B5A24' }}>Confirm</button>
  )
}
