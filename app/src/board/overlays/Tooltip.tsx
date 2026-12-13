/** Hover tooltip (mockup): title with a colour tick, then mono detail lines; flips left/up near the view edges. */
export function Tooltip({ sx, sy, w, h, title, colour, lines }: {
  sx: number; sy: number; w: number; h: number; title: string; colour: string; lines: string[]
}) {
  const left = sx + 236 > w ? sx - 226 : sx + 16
  const top = sy + 70 > h ? sy - 54 : sy + 18
  return (
    <div role="tooltip" style={{
      position: 'absolute', left: Math.max(0, Math.round(left)), top: Math.max(0, Math.round(top)), pointerEvents: 'none',
      background: 'rgba(14,16,19,.95)', border: '1px solid #3A4048', borderRadius: 3, padding: '5px 8px',
      boxShadow: '0 4px 14px rgba(0,0,0,.45)', whiteSpace: 'nowrap',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: '#EEF1F4', fontWeight: 600, fontSize: 11.5 }}>
        <span style={{ width: 3, height: 11, flex: '0 0 3px', background: colour }} />
        <span className="mono">{title}</span>
      </div>
      {lines.map((l, i) => <div key={i} className="mono" style={{ color: '#AEB5BF', fontSize: 11, marginTop: 2 }}>{l}</div>)}
    </div>
  )
}
