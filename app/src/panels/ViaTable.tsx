import { useApp, useAppStore } from '../store/context'
import { eng } from '../format'
import { topVias } from '../link/kicadItems'
import { Section, muted, useDcView } from './common'

/** The vias carrying the most current in the shown DC result, with `Select top vias in KiCad` (enabled while linked). */
export function ViaTable() {
  const store = useAppStore()
  const { result } = useDcView()
  const linked = useApp((s) => s.link.state === 'linked')
  const top = result ? topVias(result.vias) : []
  if (!result || result.vias.length === 0) return null
  return (
    <Section title="Vias" right={`${top.length} of ${result.vias.length}`}>
      <table aria-label="Vias by current" className="mono" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
        <tbody>
          {top.map((v) => (
            <tr key={v.uuid}>
              <td style={{ padding: '1px 12px', color: 'var(--text)' }}>{v.name}</td>
              <td style={{ padding: '1px 12px', ...muted, textAlign: 'right' }}>{eng(Math.abs(v.current_a), 'A')}</td>
            </tr>
          ))}
          {top.length === 0 && <tr><td style={{ padding: '4px 12px', ...muted }}>No vias with a KiCad item</td></tr>}
        </tbody>
      </table>
      <div style={{ padding: '6px 12px' }}>
        <button type="button" className="btn" disabled={!linked || top.length === 0} style={{ height: 22 }}
          title={linked ? 'Select the vias with the most current in KiCad' : 'Needs the KiCad link'}
          onClick={() => { void store.getState().selectTopVias() }}>Select top vias in KiCad</button>
      </div>
    </Section>
  )
}
