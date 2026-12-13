import { Tag } from '../board/overlays/Tag'
import { sampleGrid } from '../board/sample'
import { useDcView } from '../panels/common'
import { useApp, useAppStore } from '../store/context'
import type { DcResult } from '../store/store'

const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', color: 'var(--muted)', textAlign: 'left',
  padding: '6px 10px', borderBottom: '1px solid var(--line)', background: '#1D2025', position: 'sticky', top: 0, zIndex: 1, whiteSpace: 'nowrap',
}
const TD: React.CSSProperties = { padding: '5px 10px', borderBottom: '1px solid var(--line-soft)', color: '#D4D8DE', whiteSpace: 'nowrap' }
const COLS: [string, number | undefined][] = [['#', 48], ['Layer', 96], ['X', 84], ['Y', 84], ['Drop (mV)', undefined], ['|J| (A/mm)', undefined], ['', 40]]

type Cell = { text: string; solved: boolean }

/** Drop (mV) and |J| (A/mm) of the current DC result at a probe, sampled now: probes re-read every new result. */
function sample(r: DcResult | undefined, layer: string, x: number, y: number): [Cell, Cell] {
  if (!r) return [{ text: '—', solved: false }, { text: '—', solved: false }]
  const k = r.grid.layers.indexOf(layer)
  if (k < 0) return [{ text: 'no map', solved: false }, { text: 'no map', solved: false }]
  const d = sampleGrid(r.grid, r.drop[k], x, y), j = sampleGrid(r.grid, r.j[k], x, y)
  return [
    d === null ? { text: 'off Cu', solved: false } : { text: d.toFixed(1), solved: true },
    j === null ? { text: 'off Cu', solved: false } : { text: j.toFixed(2), solved: true },
  ]
}

/** The Probes dock tab: every probe's position and its values in the current DC result, with their provenance. */
export function Probes() {
  const store = useAppStore()
  const probes = useApp((s) => s.probes)
  const { result, stale, unvalidated } = useDcView()
  const tags = result ? [stale && 'STALE', !result.converged && 'NOT CONVERGED', unvalidated && 'UNVALIDATED'].filter(Boolean) as string[] : []
  const value = (c: Cell) => (
    <div style={{ display: 'flex', alignItems: 'center' }}>
      <span className="mono" style={{ color: c.solved ? '#EEF1F4' : 'var(--muted)', flexShrink: 0 }}>{c.text}</span>
      {c.solved && tags.map((t) => <Tag key={t} text={t} />)}
    </div>
  )
  return (
    <div style={{ flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto' }}>
        {probes.length === 0
          ? <div style={{ padding: '10px 12px', color: 'var(--muted)' }}>Click the board with the Probe tool (P) to place a probe. Its drop and |J| update after every DC run.</div>
          : (
            <table aria-label="Probes" style={{ width: '100%', borderCollapse: 'separate', borderSpacing: 0, tableLayout: 'fixed' }}>
              <colgroup>{COLS.map(([, w], i) => <col key={i} style={w ? { width: w } : undefined} />)}</colgroup>
              <thead><tr>{COLS.map(([h], i) => <th key={i} scope="col" style={TH}>{h}</th>)}</tr></thead>
              <tbody>
                {probes.map((p, i) => {
                  const [drop, j] = sample(result, p.layer, p.x, p.y)
                  return (
                    <tr key={p.id} className="nrow">
                      <td className="mono" style={TD}>P{i + 1}</td>
                      <td className="mono" style={TD}>{p.layer}</td>
                      <td className="mono" style={TD}>{p.x.toFixed(2)}</td>
                      <td className="mono" style={TD}>{p.y.toFixed(2)}</td>
                      <td style={TD}>{value(drop)}</td>
                      <td style={TD}>{value(j)}</td>
                      <td style={{ ...TD, padding: '2px 6px' }}>
                        <button type="button" className="ib" aria-label={`Delete probe P${i + 1}`} title="Delete probe" style={{ width: 22, height: 22, flex: '0 0 22px' }}
                          onClick={() => store.getState().removeProbe(p.id)}>
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
      </div>
      <div style={{ flex: '0 0 auto', display: 'flex', alignItems: 'center', gap: 10, padding: '5px 12px', borderTop: '1px solid var(--line-soft)', whiteSpace: 'nowrap' }}>
        <button type="button" className="btn" style={{ height: 22 }} disabled={probes.length === 0} onClick={() => store.getState().clearProbes()}>Clear probes</button>
        <span style={{ color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {result ? 'Values from the current DC result' : 'No DC result: run DC to read values'}
        </span>
      </div>
    </div>
  )
}
