const BTN: React.CSSProperties = { width: 24, height: 24, flex: '0 0 24px' }

function Glyph({ d }: { d: string }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d={d} />
    </svg>
  )
}

/** Bottom-right zoom control (mockup): minus, zoom % relative to fit, plus, fit. */
export function ZoomControl({ pct, onOut, onIn, onFit }: { pct: number; onOut: () => void; onIn: () => void; onFit: () => void }) {
  return (
    <div data-ui style={{
      position: 'absolute', right: 10, bottom: 10, display: 'flex', alignItems: 'center', gap: 1, padding: 2,
      background: 'rgba(27,29,33,.92)', border: '1px solid #2B2F36', borderRadius: 4, whiteSpace: 'nowrap',
    }}>
      <button className="ib" aria-label="Zoom out" title="Zoom out (−)" style={BTN} onClick={onOut}><Glyph d="M6 12h12" /></button>
      <span className="mono" style={{ minWidth: 50, textAlign: 'center', fontSize: 11, color: '#C5CAD1' }}>{pct} %</span>
      <button className="ib" aria-label="Zoom in" title="Zoom in (+)" style={BTN} onClick={onIn}><Glyph d="M6 12h12M12 6v12" /></button>
      <div style={{ width: 1, height: 16, background: '#2E333A', margin: '0 3px' }} />
      <button className="ib" aria-label="Zoom to fit" title="Zoom to fit (Home)" style={BTN} onClick={onFit}><Glyph d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" /></button>
    </div>
  )
}
