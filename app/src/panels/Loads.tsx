import { useApp } from '../store/context'
import { eng } from '../format'
import type { TreeRail } from '../engine/types'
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
  if (result.tree) return <TreeLoads tree={result.tree} converged={result.converged} stale={stale} unvalidated={unvalidated} />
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
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{`GND rise: ${result.return.net} own return${result.return.source_ref ? ` to ${result.return.source_ref}` : ''}`}</span>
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

/** The loads of a rail solved in the power tree, each at its own worst load combination on the shared ground. */
function TreeLoads({ tree, converged, stale, unvalidated }: { tree: TreeRail; converged: boolean; stale: boolean; unvalidated: boolean }) {
  const offset = tree.loads.some((l) => l.offset_v !== 0)
  const heads = ['Load', 'Copper', 'Series', 'GND rise', ...(offset ? ['Set point'] : []), 'Total']
  return (
    <Section title="Loads">
      <div style={{ padding: '6px 12px 8px' }}>
        <table aria-label="Loads" className="mono" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
          <thead><tr>{heads.map((h, i) => <th key={h} scope="col" style={{ ...TH, ...(i === 0 ? { textAlign: 'left', padding: 0 } : {}) }}>{h}</th>)}</tr></thead>
          <tbody>
            {tree.loads.map((l) => (
              <tr key={l.ref} title={`${l.calculated ? 'Converter: its current is calculated from its own loads. ' : ''}${l.at_min.length ? `Worst with ${l.at_min.join(', ')} at the lowest current.` : 'Worst with every load at its highest current.'}`}>
                <td style={{ ...TD, textAlign: 'left', padding: 0 }}>{l.ref}</td>
                {[l.copper_v, l.links_v, l.ground_v, ...(offset ? [l.offset_v] : [])].map((v, i) => <td key={i} style={TD}>{eng(v, 'V')}</td>)}
                <td style={{ ...TD, ...(l.total_v > tree.budget_v ? { color: 'var(--fail-text)', fontWeight: 600 } : {}) }}>{eng(l.total_v, 'V')}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div style={{ display: 'flex', alignItems: 'center', marginTop: 4, fontSize: 10.5, color: 'var(--muted)', whiteSpace: 'nowrap' }}>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }}>{`budget ${eng(tree.budget_v, 'V')} · worst load combination`}</span>
          <Provenance converged={converged} stale={stale} unvalidated={unvalidated} />
        </div>
        <div style={{ fontSize: 10.5, color: 'var(--muted)', whiteSpace: 'normal' }}>{`Power tree: fed by ${tree.feeder}, GND measured from ${tree.reference}. A GND fall is shown but not credited to the total.`}</div>
        {tree.problems.map((p) => <div key={p} style={{ color: 'var(--fail-text)', fontSize: 10.5, whiteSpace: 'normal' }}>{p}</div>)}
      </div>
    </Section>
  )
}
