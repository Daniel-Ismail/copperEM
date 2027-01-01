import { useMemo, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import { eng } from '../format'
import { useApp } from '../store/context'
import { linkText } from '../link/format'
import { liveTag } from '../nets/status'
import { progressText } from '../store/si'
import { fmtMm, type DcResult, type Tab } from '../store/store'

const TAB_HINTS: Record<Exclude<Tab, 'board'>, string> = {
  classification: 'Filter, confirm or override classes · Highlight shows a net on the board',
  si: 'Click a trace to see its cross-section · Shift-click adds a net',
  pdn: 'Hover the plot to read |Z| and map the plane · ← → step one sample',
  view3d: 'Drag to orbit · Shift-drag pan · wheel zoom · double-click selects',
}
const DOT = { ready: '#7EC88A', busy: '#E3B341', stopped: '#FF8F87' } as const

// Field layout: numbers and the engine state never shrink; free text shrinks first (hint long before the run summary).
const FIXED: React.CSSProperties = { flexGrow: 0, flexShrink: 0, flexBasis: 'auto' }
const TEXT = (shrink: number): React.CSSProperties => ({
  flexGrow: 0, flexShrink: shrink, flexBasis: 'auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis',
})

/** Solver cells with copper (finite in the drop maps) over every layer: the result carries no node count. */
function copperCells(r: DcResult): number {
  let n = 0
  for (const m of r.drop) for (let i = 0; i < m.length; i++) if (!Number.isNaN(m[i])) n++
  return n
}

/**
 * The status bar, left to right, never wrapping: engine state (`Engine stopped` with Restart; Stop & restart while a run
 * is in progress), last run summary,
 * copper cells, net · layer, cursor, hint, zoom, grid step and `KiCad link: off`.
 */
export function StatusBar({ onRestart }: { onRestart: () => void | Promise<void> }) {
  const s = useApp(useShallow((st) => ({
    engine: st.engine, phase: st.phase, running: st.running, opening: st.opening, progress: st.dc.progress, tree: st.treeRun.progress, si: st.siRun, dc: st.dc, pdn: st.pdn, cursor: st.cursor, cursorF: st.cursorF,
    tab: st.tab, hint: st.hint, zoom: st.camera?.zoom, fitZoom: st.fitZoom, layers: st.project?.board.layers,
    selNet: st.selection.nets[0], activeLayer: st.view.activeLayer, link: st.link, stackupDiffers: st.stackupDiffers,
  })))
  const [restarting, setRestarting] = useState(false)
  const cells = useMemo(() => (s.dc.result ? copperCells(s.dc.result) : 0), [s.dc.result])

  const restart = async () => {
    setRestarting(true)
    try { await onRestart() } catch { /* the store logged it; the bar still says Engine stopped */ } finally { setRestarting(false) }
  }

  let state: string, dot: string
  if (s.engine.status === 'stopped') { state = 'Engine stopped'; dot = DOT.stopped }
  else if (s.opening) { state = 'Opening board…'; dot = DOT.busy }
  else if (s.phase === 'dc') {
    // R3c: the GND return solve counts its own steps beside the rail's, so the rail count never jumps back
    const rp = s.dc.returnProgress
    state = (s.tree ? `Solving power tree ${s.tree.step}/${s.tree.steps} · ${s.tree.text}` : s.progress ? `Solving ${s.progress.step}/${s.progress.steps} · h ${fmtMm(s.progress.h * 1e3)} mm` : 'Solving DC…')
      + (rp ? ` · GND return ${rp.step}/${rp.steps}` : '')
    dot = DOT.busy
  }
  else if (s.phase === 'pdn') { state = 'Solving PDN…'; dot = DOT.busy }
  else if (s.phase === 'si') { state = progressText(s.si.progress); dot = DOT.busy }
  else if (s.phase === 'report') { state = 'Exporting report…'; dot = DOT.busy }
  else if (s.phase === 'compare') { state = 'Comparing rail switches…'; dot = DOT.busy }
  else if (s.engine.status === 'starting') { state = 'Starting engine…'; dot = DOT.busy }
  else { state = `Ready${s.engine.version ? ` · engine ${s.engine.version}` : ''}`; dot = DOT.ready }

  const d = s.dc.result, p = s.pdn.result
  const runTags = [...new Set([...(d ? [liveTag(s.dc)] : []), ...(p ? [liveTag(s.pdn)] : []), ...(s.si.result ? [liveTag(s.si)] : [])].filter(Boolean) as string[])]
  const runText = [
    d ? `DC solve ${d.converged ? 'converged' : 'did not converge'}${s.dc.durationMs !== undefined ? ` in ${s.dc.durationMs} ms` : ''}` : s.dc.error ? 'DC run failed' : null,
    s.si.result ? `SI ${s.si.durationMs !== undefined ? `run in ${eng(s.si.durationMs / 1e3, 's')}` : 'run done'}` : s.si.error ? 'SI run failed' : null,
    p ? `PDN sweep${s.pdn.durationMs !== undefined ? ` in ${s.pdn.durationMs} ms` : ''}` : s.pdn.error ? 'PDN run failed' : null,
  ].filter(Boolean).join(' · ') || 'No results yet'

  const layer = s.cursor?.netLayer ?? s.cursor?.layer ?? s.activeLayer
  const li = s.layers ? s.layers.indexOf(layer) : -1
  const net = s.cursor?.net ?? s.selNet
  const netText = s.layers ? [net, li >= 0 ? `L${li + 1} ${layer}` : layer].filter(Boolean).join(' · ') : ''
  const cursorText = s.tab === 'pdn'
    ? `f ${s.cursorF !== undefined ? eng(s.cursorF, 'Hz') : '—'}`
    : s.cursor ? `x ${s.cursor.x.toFixed(2)} y ${s.cursor.y.toFixed(2)} mm` : 'x — y — mm'
  const hint = s.tab === 'board' ? s.hint : TAB_HINTS[s.tab]
  const pct = s.zoom && s.fitZoom ? Math.round((s.zoom / s.fitZoom) * 100) : null

  return (
    <div role="status" aria-label="Status bar" aria-live="off" data-nowrap style={{
      display: 'flex', alignItems: 'center', gap: 16, height: '100%', padding: '0 10px', boxSizing: 'border-box', background: '#1F4D7A',
      color: '#EAF4FF', fontSize: 11.5, whiteSpace: 'nowrap', overflow: 'hidden',
    }}>
      <span style={{ ...FIXED, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <span data-field="engine" style={{ ...FIXED, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span aria-hidden="true" style={{ width: 7, height: 7, borderRadius: '50%', background: dot, flex: '0 0 7px' }} />
          <span>{state}</span>
        </span>
        {(s.engine.status === 'stopped' || s.running !== null) && (
          // I6: while a run is in progress the restart also stops it (a hung or very long run has no other way out)
          <button type="button" disabled={restarting} onClick={() => void restart()}
            title={s.engine.status === 'stopped' ? undefined : 'Stop the run in progress and restart the engine'} style={{
              height: 16, padding: '0 8px', border: '1px solid rgba(234,244,255,.55)', borderRadius: 2, background: 'rgba(0,0,0,.18)',
              color: '#FFFFFF', font: '600 10.5px var(--font-ui)', cursor: restarting ? 'default' : 'pointer', flex: '0 0 auto',
            }}>{restarting ? 'Restarting…' : s.engine.status === 'stopped' ? 'Restart' : 'Stop & restart'}</button>
        )}
      </span>
      <span data-field="run" style={TEXT(1)}>{runTags.map((t) => <Tag key={t} text={t} />)}{runTags.length ? ' ' : ''}{runText}</span>
      <span data-field="nodes" className="mono" style={FIXED}>{d ? `${cells} copper cells` : 'copper cells —'}</span>
      <div style={{ flex: '1 1 0', minWidth: 0 }} />
      {netText && <span data-field="net" className="mono" style={{ ...TEXT(0.01), maxWidth: 280 }}>{netText}</span>}
      <span data-field="cursor" className="mono" style={FIXED}>{cursorText}</span>
      <span data-field="hint" style={{ ...TEXT(1000), color: '#BFD9F2' }}>{hint}</span>
      <span data-field="zoom" className="mono" style={FIXED}>{pct === null ? 'zoom —' : `zoom ${pct} %`}</span>
      <span data-field="grid" className="mono" style={FIXED}>{d ? `grid ${fmtMm(d.h_mm)} mm` : 'grid —'}</span>
      {s.stackupDiffers && <span data-field="stackup" style={FIXED}>Stackup differs from KiCad</span>}
      <span data-field="kicad" style={FIXED} title={s.link.error}>{`KiCad link: ${linkText(s.link)}`}</span>
    </div>
  )
}
