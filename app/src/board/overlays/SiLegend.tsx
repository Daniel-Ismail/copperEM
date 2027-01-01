import type { SiLegend as Keys } from '../siDraw'
import { lutGradient } from './Legend'
import { Tag } from './Tag'

const num = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1))

/** What the trace colours of the Signal integrity tab mean, at the top right of the board. */
export function SiLegend({ legend, lut, stale, live }: { legend: Keys; lut: Uint8Array; stale: boolean; live: boolean }) {
  return (
    <div role="note" aria-label="Trace colours" style={{
      position: 'absolute', right: 10, top: 28, padding: '8px 10px', background: 'rgba(19,21,24,.86)', border: '1px solid #2B2F36', borderRadius: 4,
      pointerEvents: 'none', fontSize: 11, color: '#B8BEC7', display: 'flex', flexDirection: 'column', gap: 5, whiteSpace: 'nowrap',
    }}>
      <div style={{ color: '#9AA2AD' }}>{legend.title}{stale ? <Tag text="STALE" /> : live && <Tag text="LIVE" />}</div>
      {legend.bar && (
        <div>
          <div style={{ width: 150, height: 9, border: '1px solid #2B2F36', background: lutGradient(lut).replace('to top', 'to right') }} />
          <div className="mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5 }}>
            <span>{num(legend.bar.lo)}</span><span>{`${num(legend.bar.hi)} ${legend.bar.unit}`}</span>
          </div>
        </div>
      )}
      {legend.keys.map((k) => (
        <div key={k.label} style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
          <span aria-hidden="true" style={{ width: 16, height: 4, borderRadius: 2, background: k.colour }} />{k.label}
        </div>
      ))}
    </div>
  )
}
