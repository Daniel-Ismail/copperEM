import { useEffect, useRef, useState } from 'react'
import { Icon } from '../shell/Icon'
import { useApp, useAppStore } from '../store/context'
import { Findings, findingCount } from './Findings'
import { Probes } from './Probes'
import { SiResults } from './SiResults'
import { SolverLog } from './SolverLog'

type DockTab = 'signals' | 'findings' | 'probes' | 'log'

/**
 * The bottom dock: Findings, Probes and Solver log tabs and a collapse chevron. Collapsed, it shows only its tab strip;
 * clicking a tab there opens it on that tab. Each tab's body scrolls inside the dock.
 */
export function Dock() {
  const store = useAppStore()
  const open = useApp((s) => s.layout.dockOpen)
  const si = useApp((s) => s.tab === 'si')
  const nFindings = useApp(findingCount)
  const nChecks = useApp((s) => s.siRun.result?.checks.length ?? 0)
  const nProbes = useApp((s) => s.probes.length)
  const [picked, setTab] = useState<DockTab>('findings')
  const tab = !si && picked === 'signals' ? 'findings' : picked
  // the Signal integrity tab opens on its table
  useEffect(() => { if (si) setTab('signals') }, [si])

  // A newly placed probe brings the Probes tab forward (mockup).
  const seen = useRef(nProbes)
  useEffect(() => {
    if (nProbes > seen.current) setTab('probes')
    seen.current = nProbes
  }, [nProbes])

  const setOpen = (dockOpen: boolean) => store.getState().setLayout({ ...store.getState().layout, dockOpen })
  const pick = (t: DockTab) => { setTab(t); if (!open) setOpen(true) }
  const tabs: [DockTab, string][] = [...(si ? [['signals', `Signals (${nChecks})`] as [DockTab, string]] : []), ['findings', `Findings (${nFindings})`], ['probes', `Probes (${nProbes})`], ['log', 'Solver log']]

  return (
    <>
      <div role="tablist" aria-label="Dock" data-nowrap className="nosb" style={{
        display: 'flex', flex: '0 0 26px', height: 26, boxSizing: 'border-box', borderBottom: open ? '1px solid var(--line)' : 0,
        overflow: 'hidden', whiteSpace: 'nowrap',
      }}>
        {tabs.map(([id, label]) => {
          const on = open && id === tab
          return (
            <button key={id} role="tab" className="tab" aria-selected={id === tab} onClick={() => pick(id)}
              style={{ height: 26, ...(on ? { background: '#16181C' } : { boxShadow: 'none', ...(id === tab ? { color: '#C5CAD1' } : {}) }) }}>{label}</button>
          )
        })}
        <div style={{ flex: '1 1 auto' }} />
        <button className="ib" style={{ height: 26, borderRadius: 0 }} aria-label={open ? 'Collapse the dock' : 'Expand the dock'}
          onClick={() => setOpen(!open)}>
          <Icon name={open ? 'chevDown' : 'chevUp'} size={14} />
        </button>
      </div>
      {open && (
        <div data-dock-body style={{ flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
          {tab === 'signals' ? <SiResults /> : tab === 'findings' ? <Findings /> : tab === 'probes' ? <Probes /> : <SolverLog />}
        </div>
      )}
    </>
  )
}
