import { useShallow } from 'zustand/react/shallow'
import type { Finding, LayerPeak } from '../engine/types'
import { eng } from '../format'
import { isShare, mapId, mapLayers, mapOf, ofTree, type MapKind } from '../link/kicadItems'
import { signoffPdn } from '../store/fullwave'
import { useApp, useAppStore } from '../store/context'
import { PLANE_Z, TRACE_MAP, worstF } from '../store/store'

const body = { padding: '10px 14px', borderBottom: '1px solid var(--line)', whiteSpace: 'normal' } as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const

const percent = (x: number) => `${x >= 0.0995 ? Math.round(x * 100) : (x * 100).toFixed(1)} %`

/** Which map is on the layout. `whole`: the maps of the whole power tree, else the active rail's. */
export function MapPicker({ busy, linked, stale, whole }: { busy: boolean; linked: boolean; stale: boolean; whole?: boolean }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({ map: a.kicadMap, cursorF: a.cursorF, dc: a.dc.result, tree: a.treeRun.result, geometry: a.geometry })))
  const pdn = useApp(signoffPdn)
  const p = !whole && pdn.forGeometry === s.geometry ? pdn.result : undefined
  const id = s.map.layer !== null && s.map.layer !== TRACE_MAP && (whole ? ofTree(s.map.layer) : !ofTree(s.map.layer)) ? s.map.layer : null
  const share = (title: string, kind: MapKind, list: LayerPeak[] | undefined) => (list?.length
    ? { title, options: list.map((l) => ({ id: mapId(kind, l.layer), text: `${title} · ${l.layer} · ${percent(l.max_share)}` })) } : null)
  const ground = s.dc?.return?.net ?? s.tree?.tree.ground ?? 'GND'
  const rise = (kind: MapKind, names: string[]) => (names.length ? { title: `${ground} rise`, options: names.map((l) => ({ id: mapId(kind, l), text: `${ground} rise · ${l}` })) } : null)
  const groups = whole ? [
    share('Current limit', 'tree', s.tree?.layers), rise('tree-rise', s.dc?.tree ? s.dc.return?.grid.layers ?? [] : []),
  ] : [
    s.dc ? { title: 'Voltage drop', options: mapLayers(s.dc).map((l) => ({ id: l, text: `Voltage drop on ${l}` })) } : null,
    share('Current limit', 'current', s.dc?.current_layers?.rail),
    share(`${ground} current limit`, 'return', s.dc?.current_layers?.return),
    rise('rise', s.dc?.return?.grid.layers ?? []),
    p ? { title: 'Impedance', options: [{ id: PLANE_Z, text: `Plane impedance at ${eng(s.cursorF ?? worstF(p), 'Hz')}` }] } : null,
  ]
  const kind = id === null || id === PLANE_Z ? null : mapOf(id).kind
  const about = id === PLANE_Z ? 'The ring marks the port. Move the cursor on the curve below to choose the frequency.'
    : kind === 'drop' ? 'Rings mark the findings.'
      : id !== null && isShare(id) ? 'Copper and vias against their IPC-2221 current for a 10 K rise. Dark red is at the limit or over it, and has a ring.'
        : `The voltage of ${ground} above ${kind === 'tree-rise' ? 'the supply\u2019s ground pads' : 'the ground of this rail\u2019s source'}.`
  return (
    <section aria-label="Map on the layout" style={body}>
      <div style={{ display: 'flex', gap: 8 }}>
        <select className="sel" aria-label="Layer of the map" value={id ?? ''} disabled={busy || !linked || stale} style={{ flex: '1 1 0', minWidth: 0 }} onChange={(e) => { void store.getState().showKicadMap(e.target.value) }}>
          {id === null && <option value="" disabled>Show the map of…</option>}
          {groups.map((g) => g && <optgroup key={g.title} label={g.title}>{g.options.map((o) => <option key={o.id} value={o.id}>{o.text}</option>)}</optgroup>)}
        </select>
        <button type="button" className="btn" disabled={busy || !linked} onClick={() => { void store.getState().clearKicadMap() }}>Clear</button>
      </div>
      {id !== null && s.map.top !== undefined && <Scale top={isShare(id) ? 'limit' : eng(s.map.top, id === PLANE_Z ? 'Ω' : 'V')} />}
      {id !== null && <div style={help}>{`The copper layers are hidden while the map is shown. Clear brings them back. ${about}`}</div>}
    </section>
  )
}

/** The findings; a click selects a finding's parts and vias in KiCad. */
export function FindingRows({ findings, linked }: { findings: Finding[]; linked: boolean }) {
  const store = useAppStore()
  if (!findings.length) return null
  return (
    <section aria-label="Findings">
      <div className="ph">Findings</div>
      {findings.map((f, i) => (
        <button key={`${i}|${f.id}`} type="button" disabled={!linked || !f.items.length} title={f.fix} onClick={() => { void store.getState().selectInKicad(f.items) }} style={{
          display: 'block', width: '100%', padding: '7px 14px', border: 0, borderBottom: '1px solid var(--line-soft)', background: 'transparent', textAlign: 'left', whiteSpace: 'normal', cursor: f.items.length ? 'pointer' : 'default',
        }}>
          <div style={{ color: f.severity === 'fail' ? 'var(--fail-text)' : 'var(--warn)' }}>{f.title}</div>
          {f.limit && f.value && <div className="mono" style={{ ...help, color: 'var(--text-2)' }}>{`${f.value}, limit ${f.limit}`}</div>}
          <div style={help}>{f.fix}</div>
        </button>
      ))}
    </section>
  )
}

/** The map's colour scale: Turbo, as the link draws it. */
function Scale({ top }: { top: string }) {
  return (
    <div role="img" aria-label={`Colour scale from 0 to ${top}`} style={{ margin: '8px 0 4px' }}>
      <div style={{ height: 8, borderRadius: 2, background: 'linear-gradient(90deg, #23171b, #4076f5, #26d0cd, #5ffc73, #d1e834, #ff9b21, #d83706, #900c00)' }} />
      <div className="mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, color: 'var(--muted)' }}><span>0</span><span>{top}</span></div>
    </div>
  )
}
