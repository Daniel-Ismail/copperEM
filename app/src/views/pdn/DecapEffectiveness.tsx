import { useEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../../board/overlays/Tag'
import type { EffectivenessRow, PdnResult } from '../../engine/types'
import { eng } from '../../format'
import { connectionShort, connectionText } from '../../nets/connection'
import { pdnTags } from '../../nets/status'
import { fmtEng } from '../../plots/axes'
import { useShownPort } from '../../plots/port'
import { useApp, useAppStore } from '../../store/context'
import { signoffPdn } from '../../store/fullwave'

/** Wait after the last cursor move before asking the engine for the share at that frequency. */
export const SHARE_DEBOUNCE_MS = 120

type Key = 'ref' | 'value' | 'dist' | 'leff' | 'share' | 'dz' | 'conn'
const COLS: { key: Key; label: string; unit: string; num: boolean; width: number | string; title: string }[] = [
  { key: 'ref', label: 'Ref', unit: '', num: false, width: '10%', title: 'Reference designator of the decap' },
  { key: 'value', label: 'Value', unit: '', num: true, width: '12%', title: 'Capacitance of the decap\'s bank' },
  { key: 'dist', label: 'Distance', unit: '(mm)', num: true, width: '14%', title: 'Distance of the part\'s port from the sign-off load port' },
  { key: 'leff', label: 'L_eff to load', unit: '(pH)', num: true, width: '17%', title: 'Loop inductance between the part and the load through the planes' },
  { key: 'share', label: 'Share', unit: '(A/A)', num: true, width: '13%', title: '|Current through the part| per 1 A into the load; can sum past 1 when parts ring against each other' },
  { key: 'dz', label: 'ΔZ max if removed', unit: '(mΩ)', num: true, width: '19%', title: 'Change of the worst |Z| in band (up to f_max) with the part removed; positive: the part helps' },
  { key: 'conn', label: 'Connection', unit: '', num: false, width: '15%', title: 'How the part\'s port reaches the planes: through its vias, on its pad, or through a copper path' },
]

const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)',
  padding: '0 10px', height: 24, boxSizing: 'border-box', borderBottom: '1px solid var(--line)', background: '#1D2025',
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 0, position: 'sticky', top: 0, zIndex: 1, cursor: 'pointer', userSelect: 'none',
}
const TD: React.CSSProperties = {
  padding: '0 10px', height: 26, boxSizing: 'border-box', borderBottom: '1px solid var(--line-soft)', color: '#D4D8DE',
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 0,
}

/** Three significant digits, no exponent: `60.0`, `120`, `2.10`, `0.400`. */
export function sig3(x: number): string {
  if (!Number.isFinite(x)) return '—'
  if (x === 0) return '0.00'
  return x.toFixed(Math.max(0, 2 - Math.floor(Math.log10(Math.abs(x)))))
}
const shareText = (v: number) => (v >= 10 ? v.toFixed(1) : v.toFixed(2))
/** The L_eff cell's title where the row has none (`l_eff_h` null, docs/rpc.md). */
export const NO_PATH = 'no conductive path to the load in the plane model'
const ref = (a: string, b: string) => a.localeCompare(b, 'en', { numeric: true })

interface Live { f_hz: number; share: Map<string, number>; note: string | null }

/** The share rows at the plot cursor: debounced, only the latest request applies, a failure keeps the last good values. */
function useLiveShare(r: PdnResult, enabled: boolean): { live: Live | null; failed: boolean } {
  const store = useAppStore()
  const cursorF = useApp((s) => s.cursorF)
  const [live, setLive] = useState<Live | null>(null)
  const [failed, setFailed] = useState(false)
  const seq = useRef(0)
  const logged = useRef<string | null>(null)
  useEffect(() => { seq.current++; setLive(null); setFailed(false); logged.current = null }, [r])
  useEffect(() => {
    if (!enabled || cursorF === undefined) { seq.current++; setLive(null); setFailed(false); logged.current = null; return } // no cursor: the rows' own share
    const my = ++seq.current
    const t = setTimeout(() => {
      store.getState().pdnEffectiveness(cursorF).then((a) => {
        if (my !== seq.current) return // an older answer than the latest request
        setLive({ f_hz: a.f_hz, share: new Map(a.effectiveness.map((e) => [e.ref, e.share])), note: a.note })
        setFailed(false); logged.current = null
      }, (e) => {
        if (my !== seq.current) return
        setFailed(true)
        const text = `decap effectiveness: ${e instanceof Error ? e.message : String(e)}`
        if (logged.current !== text) { logged.current = text; store.getState().logLine('warn', text) } // once per distinct failure
      })
    }, SHARE_DEBOUNCE_MS)
    return () => clearTimeout(t)
  }, [store, cursorF, enabled, r])
  return { live, failed }
}

/**
 * The PDN tab's decap effectiveness table (R23): one row per decap port of the plane-model result, sortable, a row click
 * selects the part (the board and KiCad follow), and the Share column follows the plot cursor through `pdn.effectiveness`.
 */
export function DecapEffectiveness({ r }: { r: PdnResult }) {
  const store = useAppStore()
  const rows = r.effectiveness ?? []
  const signoff = useShownPort(r).signoffRef
  const selected = useApp((s) => s.selection.parts)
  const tags = useApp(useShallow((s) => pdnTags(signoffPdn(s))))
  const { live, failed } = useLiveShare(r, rows.length > 0)
  const [sort, setSort] = useState<{ key: Key; dir: 1 | -1 }>({ key: 'leff', dir: 1 })

  const cap = useMemo(() => {
    const m = new Map<string, number>()
    for (const g of r.decaps) for (const x of g.refs) m.set(x, g.c)
    return m
  }, [r.decaps])
  const ports = useMemo(() => new Map((r.ports ?? []).filter((p) => p.kind === 'decap').map((p) => [p.ref, p])), [r.ports])
  const shareOf = (e: EffectivenessRow) => live?.share.get(e.ref) ?? e.share
  const sorted = useMemo(() => {
    const val = (e: EffectivenessRow): number | string => {
      switch (sort.key) {
        case 'ref': return e.ref
        case 'value': return cap.get(e.ref) ?? NaN
        case 'dist': return e.dist_mm
        case 'leff': return e.l_eff_h ?? NaN // no conductive path: last either way
        case 'share': return shareOf(e)
        case 'conn': { // vias, on plate, then paths by length
          const p = ports.get(e.ref)
          return !p ? NaN : p.connection === 'vias' ? 0 : p.connection === 'on_plate' ? 1 : 2 + p.path_mm!
        }
        default: return e.dz_removed_ohm ?? NaN
      }
    }
    return [...rows].sort((a, b) => {
      const x = val(a), y = val(b)
      if (typeof x === 'string' && typeof y === 'string') return sort.dir * ref(x, y) || ref(a.ref, b.ref)
      const nx = Number.isNaN(x as number), ny = Number.isNaN(y as number)
      if (nx || ny) return nx === ny ? ref(a.ref, b.ref) : nx ? 1 : -1 // missing values last either way
      return sort.dir * ((x as number) - (y as number)) || ref(a.ref, b.ref)
    })
  }, [rows, sort, cap, ports, live])

  if (!rows.length) {
    return (
      <div data-decap-eff style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', whiteSpace: 'nowrap' }}>
        {r.model === '2d' ? 'No decap ports on this rail' : 'Needs the plane model'}
      </div>
    )
  }

  const own = r.markers.M1 ? `at M1 ${fmtEng(r.markers.M1[0], 'Hz')}` : `at f_max ${fmtEng(r.f_max, 'Hz')}`
  const where = live ? `at ${fmtEng(live.f_hz, 'Hz')}` : own
  const note = live?.note ?? null
  const click = (e: React.MouseEvent, id: string) => store.getState().select('part', id, { add: e.ctrlKey || e.metaKey })
  return (
    <div data-decap-eff style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div data-testid="decap-eff-caption" data-nowrap style={{
        flex: '0 0 22px', display: 'flex', alignItems: 'center', gap: 10, padding: '0 10px', borderBottom: '1px solid var(--line-soft)',
        whiteSpace: 'nowrap', overflow: 'hidden', fontSize: 10.5, color: 'var(--muted)',
      }}>
        <span className="mono" style={{ flexShrink: 0 }} title="Current per A of load: |I part| per 1 A at the sign-off port">A/A at {signoff} · share {where}</span>
        {failed && <span style={{ color: 'var(--warn)', flexShrink: 0 }} title="The engine did not answer for the cursor frequency: the shares are the last good ones">update failed, last good values</span>}
        {note && <span className="mono" title={note} style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{note}</span>}
        <span style={{ flex: '1 1 auto' }} />
        {tags.map((t) => <Tag key={t} text={t} />)}
      </div>
      <div style={{ flex: '1 1 auto', minHeight: 0, overflow: 'auto' }}>
        <table aria-label="Decap effectiveness" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
          <colgroup>{COLS.map((c) => <col key={c.key} style={{ width: c.width }} />)}</colgroup>
          <thead>
            <tr>
              {COLS.map((c) => {
                const on = sort.key === c.key
                return (
                  <th key={c.key} scope="col" title={c.title} aria-sort={on ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'}
                    style={{ ...TH, textAlign: c.num ? 'right' : 'left', ...(on ? { color: 'var(--text)' } : {}) }}
                    onClick={() => setSort((s) => (s.key === c.key ? { key: c.key, dir: s.dir === 1 ? -1 : 1 } : { key: c.key, dir: 1 }))}>
                    {c.label}{c.unit && <> <span data-unit style={{ textTransform: 'none' }}>{c.unit}</span></>}{on && <span aria-hidden="true" style={{ marginLeft: 4 }}>{sort.dir === 1 ? '▲' : '▼'}</span>}
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {sorted.map((e) => {
              const sel = selected.includes(e.ref)
              const c = cap.get(e.ref)
              const dz = e.dz_removed_ohm
              const port = ports.get(e.ref)
              const connT = port ? connectionShort(port) : '—'
              const valT = c === undefined ? '—' : eng(c, 'F'), distT = sig3(e.dist_mm), shareT = shareText(shareOf(e))
              const leffT = e.l_eff_h === null ? '—' : sig3(e.l_eff_h * 1e12)
              const dzT = dz === null ? '—' : `${dz > 0 ? '+' : ''}${sig3(dz * 1e3)}`
              return (
                <tr key={e.ref} data-ref={e.ref} aria-selected={sel} onClick={(ev) => click(ev, e.ref)}
                  style={{ cursor: 'pointer', background: sel ? 'rgba(78,161,255,.16)' : undefined }}>
                  <td style={TD} title={e.ref}>{e.ref}</td>
                  <td className="mono" style={{ ...TD, textAlign: 'right' }} title={valT}>{valT}</td>
                  <td className="mono" style={{ ...TD, textAlign: 'right' }} title={distT}>{distT}</td>
                  <td className="mono" style={{ ...TD, textAlign: 'right' }} title={e.l_eff_h === null ? NO_PATH : leffT}>{leffT}</td>
                  <td className="mono" style={{ ...TD, textAlign: 'right' }} title={shareT}>{shareT}</td>
                  <td className="mono" style={{ ...TD, textAlign: 'right' }} title={dz === null ? 'Not computed: the run kept no Z_board up to f_max' : dzT}>{dzT}</td>
                  <td className="mono" style={TD} title={port ? connectionText(port) : connT}>{connT}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
