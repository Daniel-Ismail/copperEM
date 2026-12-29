import { useApp } from '../store/context'
import { eng } from '../format'
import { Provenance, ReturnProvenance, Section, muted, useDcView } from './common'

const TH: React.CSSProperties = { font: '600 10px var(--font-ui)', color: 'var(--muted)', textAlign: 'right', padding: '0 0 0 8px', height: 18, whiteSpace: 'nowrap' }
const TD: React.CSSProperties = { textAlign: 'right', padding: '0 0 0 8px', height: 18, whiteSpace: 'nowrap', color: '#D4D8DE' }

/**
 * LOADS: per load of the DC result, its current and rail drop; with the GND return solved, its own GND rise; with the
 * return in the budget (`"rail+return"`), the engine's total (`load_total_v`), which is what the budget applies to.
 */
export function Loads() {
  const { result, stale, unvalidated } = useDcView()
  const sinks = useApp((s) => s.dc.forRail?.sinks)
  if (!result) {
    return <Section title="Loads"><div style={{ padding: '8px 12px', ...muted }}>no DC result</div></Section>
  }
  const refs = Object.keys(result.load_drops)
  const order = sinks ? [...sinks.map((s) => s.ref).filter((r) => refs.includes(r)), ...refs.filter((r) => !sinks.some((s) => s.ref === r))] : refs
  const rise = result.return?.load_rise_v
  const total = result.load_total_v
  const inBudget = result.budget_mode === 'rail+return'
  const budget = result.budget_v
  const over = (v: number | undefined) => (v !== undefined && v > budget ? { color: 'var(--fail-text)', fontWeight: 600 } : undefined)
  const heads = ['Load', 'I', 'Rail drop', ...(rise ? ['GND rise'] : []), ...(total ? ['Total'] : [])]
  return (
    <Section title="Loads">
      <div style={{ padding: '6px 12px 8px' }}>
        <table aria-label="Loads" className="mono" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
          <thead><tr>{heads.map((h, i) => <th key={h} scope="col" style={{ ...TH, ...(i === 0 ? { textAlign: 'left', padding: 0 } : {}) }}>{h}</th>)}</tr></thead>
          <tbody>
            {order.map((ref) => {
              const amps = sinks?.find((s) => s.ref === ref)?.current_a
              const drop = result.load_drops[ref]
              return (
                <tr key={ref}>
                  <td style={{ ...TD, textAlign: 'left', padding: 0 }}>{ref}</td>
                  <td style={TD}>{amps === undefined ? '—' : eng(amps, 'A')}</td>
                  <td style={{ ...TD, ...over(drop) }}>{eng(drop, 'V')}</td>
                  {rise && <td style={TD}>{rise[ref] === undefined ? '—' : eng(rise[ref], 'V')}</td>}
                  {total && <td style={{ ...TD, ...over(total[ref]) }}>{total[ref] === undefined ? '—' : eng(total[ref], 'V')}</td>}
                </tr>
              )
            })}
          </tbody>
        </table>
        <div style={{ display: 'flex', alignItems: 'center', marginTop: 4, fontSize: 10.5, color: 'var(--muted)', whiteSpace: 'nowrap' }}>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>
            {`budget ${eng(budget, 'V')} · ${inBudget ? 'rail drop + GND rise' : 'rail drop only'}`}
          </span>
          <Provenance converged={result.converged} stale={stale} unvalidated={unvalidated} />
        </div>
        {rise && result.return && (
          <div aria-label="GND rise provenance" style={{ display: 'flex', alignItems: 'center', fontSize: 10.5, color: 'var(--muted)', whiteSpace: 'nowrap' }}>
            <span>{`GND rise: ${result.return.net} own return${result.return.source_ref ? ` to ${result.return.source_ref}` : ''}`}</span>
            <ReturnProvenance ret={result.return} stale={stale} />
          </div>
        )}
        {inBudget && !total && (
          <div style={{ color: 'var(--warn)', fontSize: 10.5, whiteSpace: 'normal' }}>
            {`GND return not solved${result.return_error ? `: ${result.return_error}` : ''}: the budget is not evaluated`}
          </div>
        )}
      </div>
    </Section>
  )
}
