import { useApp } from '../store/context'
import { sampleGrid } from '../board/sample'
import { Provenance, Section, useDcView, useRail } from './common'

const HELP = {
  select: 'Click a trace, pour or part to select it.\nShift+click adds. Double-click a trace for its bus.',
  probe: 'Click on copper to place a probe (max 4).',
  measure: 'Click two points to measure.',
  region: 'Drag a box, then Open in 3D on its tag.',
} as const

/** CURSOR: the drop under the pointer in the active map layer, its share of the rail and the convergence state. */
export function CursorPanel() {
  const cursor = useApp((s) => s.cursor)
  const tool = useApp((s) => s.tool)
  const rail = useRail()
  const { result, stale, unvalidated, live } = useDcView()

  let body
  const li = result && cursor ? result.grid.layers.indexOf(cursor.layer) : -1
  if (!result || !cursor) {
    body = <><Main text="Hover the board" /><Sub text={HELP[tool]} /></>
  } else if (li < 0) {
    body = <><Main text="No map" muted /><Sub text={`No DC map on ${cursor.layer}.`} /></>
  } else {
    const drop = sampleGrid(result.grid, result.drop[li], cursor.x, cursor.y)
    const j = sampleGrid(result.grid, result.j[li], cursor.x, cursor.y)
    if (drop === null) {
      body = <><Main text="Off copper" muted /><Sub text={`Antipad, cutout or other net on ${cursor.layer}.`} /></>
    } else {
      const v = rail?.voltage ?? 0
      // R9: this is the rail's own drop map. With the GND return in the budget a point over the budget on the rail drop
      // alone is over (the rise only adds), but one under it is not a pass: the line below says so.
      const over = drop > result.budget_v * 1000
      const railPart = result.budget_mode === 'rail+return'
      body = (
        <>
          <div style={{ display: 'flex', alignItems: 'baseline', whiteSpace: 'nowrap' }}>
            <span className="mono" style={{ font: '500 20px var(--font-mono)', color: over ? 'var(--fail-text)' : 'var(--text)' }}>{drop.toFixed(2)} mV</span>
            <Provenance converged={result.converged} stale={stale} unvalidated={unvalidated} live={live} />
          </div>
          <Sub text={`${v > 0 ? (drop / (v * 10)).toFixed(2) : '—'} % of rail · V ${v > 0 ? (v - drop / 1000).toFixed(4) : '—'} V`} />
          <Sub text={`J ${j === null ? '—' : j.toFixed(2)} A/mm · ${cursor.layer} ${rail?.net ?? ''}`.trimEnd()} />
          {railPart && <Sub text="rail drop only · budget adds GND rise" />}
        </>
      )
    }
  }
  return <Section title="Cursor" first><div style={{ padding: '10px 12px', minHeight: 62 }}>{body}</div></Section>
}

function Main({ text, muted }: { text: string; muted?: boolean }) {
  return <div className="mono" style={{ font: '500 20px var(--font-mono)', color: muted ? 'var(--muted)' : 'var(--text)', whiteSpace: 'nowrap' }}>{text}</div>
}
function Sub({ text }: { text: string }) {
  return <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-2)', marginTop: 3, whiteSpace: 'pre', overflow: 'hidden', textOverflow: 'ellipsis' }}>{text}</div>
}
