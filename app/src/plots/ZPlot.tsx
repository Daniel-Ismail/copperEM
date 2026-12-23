import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import { pdnModel, type PdnResult } from '../engine/types'
import { connectionText } from '../nets/connection'
import { useApp, useAppStore } from '../store/context'
import { MARGIN, fmtEng, logScale, logTicks, nearestIndex, yRange } from './axes'
import { BANK, LEGACY, SIGNOFF, mainLabel } from './curves'
import {
  drawFullwave, drawSignoffFw, fullwaveLegend, fullwavePoints, fullwaveRange, signoffFwLegend, useFullwaveCurve, useTwoDCurve, type FullwaveCurve,
} from './fullwave'
import { curvePoints, legendCorner, lineLabelBoxes, markerLabelBoxes, plotFrame, type Corner } from './placement'
import { useShownPort } from './port'

/** Muted, distinct colours of the per-bank curves and the matching swatches of the decap table (mockup bank colours). */
const BANK_COLOURS = ['#FFB86B', '#6BE3D2', '#C9A7FF', '#FF9ECF', '#9AA2AD', '#8FBF7F', '#D9A441', '#7FB0E8']
export const bankColour = (names: string[], name: string): string => BANK_COLOURS[Math.max(0, names.indexOf(name)) % BANK_COLOURS.length]

const pow10 = (k: number) => Number(`1e${k}`)
const MONO = "11px 'JetBrains Mono', ui-monospace, monospace"
const UI = "11px Inter, system-ui, sans-serif"

export interface DrawArgs {
  w: number; h: number; dpr: number
  result: PdnResult
  showBand: boolean; showBanks: boolean
  /** Sample index of the cursor, if any. */
  cursor?: number
  /** Provenance suffix of the readout (`STALE`, `UNVALIDATED`). */
  tags: string[]
  /**
   * |Z| of another load port (`other_loads`), drawn in place of the sign-off port's. The tolerance band, the markers and
   * the legacy and full-wave curves are the sign-off port's: they are left out.
   */
  port?: number[] | null
  /** The full-wave curve of this result (plots/fullwave.ts), if any. */
  fullwave?: FullwaveCurve | null
  /**
   * The 2D model's |Z| when `result` is the sign-off curve of a full check applied (the worse of 2D and full-wave from f_lo
   * up; plots/fullwave.ts `useTwoDCurve`): the main curve is then this one, and `result`'s is drawn as the sign-off curve.
   * Its markers, the over-target fill and the cursor stay on `result`, which signs off.
   */
  twoD?: { f: number[]; z: number[] } | null
}

/** The legacy model's |Z| beside a plane-model result (A/B); none on a legacy result, whose own curve is that model's. */
export function legacyCurve(r: PdnResult): number[] | null {
  return pdnModel(r) === '2d' && r.legacy_z && r.legacy_z.length === r.f.length ? r.legacy_z : null
}

export function drawZPlot(ctx: CanvasRenderingContext2D, a: DrawArgs) {
  const { w, h, result: r } = a
  const L = MARGIN.l, R = w - MARGIN.r, T = MARGIN.t, B = h - MARGIN.b
  ctx.setTransform(a.dpr, 0, 0, a.dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  ctx.fillStyle = '#0F1114'
  ctx.fillRect(0, 0, w, h)
  if (r.f.length < 2 || R <= L || B <= T) return
  const signoff = !a.port || a.port.length !== r.f.length
  const z = signoff ? r.z : a.port!
  const legacy = signoff ? legacyCurve(r) : null
  const fw = signoff ? a.fullwave ?? null : null
  const twoD = signoff ? a.twoD ?? null : null
  const [x0, x1] = [r.f[0], r.f[r.f.length - 1]]
  const [y0, y1] = yRange(r, [...fullwaveRange(a.fullwave), ...(twoD?.z ?? [])])
  const sx = logScale(x0, x1, L, R), sy = logScale(y0, y1, B, T)
  const X = (f: number) => sx.toPx(f), Y = (z: number) => sy.toPx(z)
  const xt = logTicks(x0, x1), yt = logTicks(y0, y1)

  // grid: minor, then major, then the frame
  ctx.lineWidth = 1
  ctx.strokeStyle = '#1A1D22'
  ctx.beginPath()
  for (const f of xt.minor) { const x = Math.round(X(f)) + .5; ctx.moveTo(x, T); ctx.lineTo(x, B) }
  for (const z of yt.minor) { const y = Math.round(Y(z)) + .5; ctx.moveTo(L, y); ctx.lineTo(R, y) }
  ctx.stroke()
  ctx.strokeStyle = '#262A31'
  ctx.beginPath()
  for (const f of xt.major) { const x = Math.round(X(f)) + .5; ctx.moveTo(x, T); ctx.lineTo(x, B) }
  for (const z of yt.major) { const y = Math.round(Y(z)) + .5; ctx.moveTo(L, y); ctx.lineTo(R, y) }
  ctx.stroke()
  ctx.strokeStyle = '#343941'
  ctx.strokeRect(L + .5, T + .5, R - L - 1, B - T - 1)

  ctx.save()
  ctx.beginPath(); ctx.rect(L, T, R - L, B - T); ctx.clip()

  // where |Z| is over the target (up to f_max): red fill between the curve and the target
  const yT = Y(r.z_target)
  ctx.fillStyle = 'rgba(229,83,75,.16)'
  for (let i = 0; i < r.f.length; i++) {
    if (!(z[i] > r.z_target) || r.f[i] > r.f_max) continue
    let j = i
    while (j + 1 < r.f.length && z[j + 1] > r.z_target && r.f[j + 1] <= r.f_max) j++
    ctx.beginPath()
    ctx.moveTo(X(r.f[i]), yT)
    for (let k = i; k <= j; k++) ctx.lineTo(X(r.f[k]), Y(z[k]))
    ctx.lineTo(X(r.f[j]), yT)
    ctx.closePath(); ctx.fill()
    i = j
  }

  // tolerance band (the sign-off port's), only where z_lo and z_hi exist
  if (signoff && a.showBand && r.z_lo.length === r.f.length && r.z_hi.length === r.f.length) {
    ctx.fillStyle = 'rgba(108,182,255,.14)'
    ctx.beginPath()
    r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(r.z_hi[i])) : ctx.moveTo(X(f), Y(r.z_hi[i]))))
    for (let i = r.f.length - 1; i >= 0; i--) ctx.lineTo(X(r.f[i]), Y(r.z_lo[i]))
    ctx.closePath(); ctx.fill()
  }

  // per-bank curves
  if (a.showBanks) {
    const names = Object.keys(r.z_elem)
    ctx.lineWidth = BANK.width; ctx.globalAlpha = BANK.alpha; ctx.setLineDash([...BANK.dash])
    for (const n of names) {
      const ze = r.z_elem[n]
      if (ze.length !== r.f.length) continue
      ctx.strokeStyle = bankColour(names, n)
      ctx.beginPath()
      r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(ze[i])) : ctx.moveTo(X(f), Y(ze[i]))))
      ctx.stroke()
    }
    ctx.globalAlpha = 1; ctx.setLineDash([])
  }

  // the legacy model's curve (A/B), dashed
  if (legacy) {
    ctx.strokeStyle = LEGACY.colour; ctx.lineWidth = LEGACY.width; ctx.globalAlpha = LEGACY.alpha; ctx.setLineDash([...LEGACY.dash])
    ctx.beginPath()
    r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(legacy[i])) : ctx.moveTo(X(f), Y(legacy[i]))))
    ctx.stroke()
    ctx.globalAlpha = 1; ctx.setLineDash([])
  }

  // the sign-off curve of a full check applied, under the 2D and full-wave curves it follows (plots/fullwave.ts)
  if (twoD) drawSignoffFw(ctx, r.f, r.z, X, Y)

  // the full-wave curve over its band [f_lo, top] (plots/fullwave.ts)
  if (fw) drawFullwave(ctx, fw, X, Y, { L, R, T, B }, x0, x1)

  // Z target: solid up to f_max, dashed beyond; vertical f_max line
  const xm = Math.min(Math.max(X(r.f_max), L), R)
  ctx.strokeStyle = '#E3B341'; ctx.lineWidth = 1.5; ctx.setLineDash([])
  ctx.beginPath(); ctx.moveTo(L, yT); ctx.lineTo(xm, yT); ctx.stroke()
  if (xm < R) {
    ctx.globalAlpha = .45; ctx.lineWidth = 1; ctx.setLineDash([3, 5])
    ctx.beginPath(); ctx.moveTo(xm, yT); ctx.lineTo(R, yT); ctx.stroke()
    ctx.globalAlpha = 1; ctx.setLineDash([])
    ctx.strokeStyle = 'rgba(138,146,156,.7)'; ctx.setLineDash([2, 3])
    ctx.beginPath(); ctx.moveTo(Math.round(xm) + .5, T); ctx.lineTo(Math.round(xm) + .5, B); ctx.stroke()
    ctx.setLineDash([])
  }

  // |Z| at the port shown: the sign-off curve (the 2D model's beside a full check's sign-off curve), solid
  const main = twoD ?? { f: r.f, z }
  ctx.strokeStyle = SIGNOFF.colour; ctx.lineWidth = SIGNOFF.width; ctx.lineJoin = 'round'
  ctx.beginPath()
  main.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(main.z[i])) : ctx.moveTo(X(f), Y(main.z[i]))))
  ctx.stroke()
  ctx.restore()

  // labels on the target and f_max lines
  ctx.font = UI; ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = '#E3B341'; ctx.textAlign = 'left'
  ctx.fillText(`Z target ${fmtEng(r.z_target, 'Ω')}`, L + 6, yT - 5)
  if (xm < R) { ctx.fillStyle = '#8A929C'; ctx.textAlign = 'right'; ctx.fillText(`f_max ${fmtEng(r.f_max, 'Hz')}`, xm - 5, T + 12) }

  // markers (the sign-off port's): a triangle on the curve and the id above
  ctx.font = MONO; ctx.textAlign = 'center'
  for (const [id, m] of signoff ? Object.entries(r.markers) : []) {
    if (!m || m[0] < x0 || m[0] > x1) continue
    const x = X(m[0]), y = Y(m[1])
    ctx.fillStyle = '#EEF1F4'
    ctx.beginPath(); ctx.moveTo(x, y - 4); ctx.lineTo(x - 5, y - 13); ctx.lineTo(x + 5, y - 13); ctx.closePath(); ctx.fill()
    ctx.fillText(id, x, Math.max(T + 11, y - 17))
  }

  // axis labels
  ctx.fillStyle = '#8A929C'; ctx.font = MONO
  ctx.textAlign = 'center'
  for (const f of xt.major) ctx.fillText(fmtEng(f, 'Hz', 1), X(f), B + 15)
  ctx.textAlign = 'right'
  const mantissa = (v: number) => Math.round(v / pow10(Math.floor(Math.log10(v) + 1e-9)))
  const yLabels = yt.major.length >= 2 ? yt.major : [...yt.major, ...yt.minor.filter((v) => mantissa(v) === 2 || mantissa(v) === 5)]
  for (const z of yLabels) ctx.fillText(fmtEng(z, 'Ω', 1), L - 7, Y(z) + 4)
  ctx.font = UI; ctx.fillStyle = '#6A717B'; ctx.textAlign = 'center'
  ctx.fillText('Frequency · |Z| at port', (L + R) / 2, h - 6)

  // cursor
  if (a.cursor !== undefined && a.cursor >= 0 && a.cursor < r.f.length) {
    const f = r.f[a.cursor], zc = z[a.cursor], cx = X(f), cy = Y(zc)
    ctx.strokeStyle = 'rgba(255,255,255,.4)'; ctx.lineWidth = 1
    ctx.beginPath(); ctx.moveTo(Math.round(cx) + .5, T); ctx.lineTo(Math.round(cx) + .5, B); ctx.stroke()
    ctx.fillStyle = '#0F1114'; ctx.strokeStyle = '#FFFFFF'; ctx.lineWidth = 1.8
    ctx.beginPath(); ctx.arc(cx, cy, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke()
    const text = `${fmtEng(f, 'Hz')}  ${fmtEng(zc, 'Ω')}${a.tags.length ? `  ${a.tags.join(' ')}` : ''}`
    ctx.font = MONO
    const tw = ctx.measureText(text).width + 14, th = 20
    const bx = cx + 10 + tw > R ? cx - 10 - tw : cx + 10
    const by = Math.min(Math.max(cy - th - 8, T + 4), B - th - 4)
    ctx.fillStyle = 'rgba(27,29,33,.94)'; ctx.fillRect(bx, by, tw, th)
    ctx.strokeStyle = '#343941'; ctx.lineWidth = 1; ctx.strokeRect(bx + .5, by + .5, tw - 1, th - 1)
    ctx.fillStyle = a.tags.length ? '#E3B341' : '#EEF1F4'; ctx.textAlign = 'left'
    ctx.fillText(text, bx + 7, by + 14)
  }
}

const checkbox: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', color: '#D4D8DE', flex: '0 0 auto' }

/** Legend line pitch and vertical padding (px): the legend takes at most half the plot frame's height. */
const LEGEND_ROW = 16
const LEGEND_PAD = 12

/** One legend line: its swatch, its name, and the STALE tag of a curve that is hidden because it is stale. */
interface Entry { key: string; label: string; swatch: ReactNode; stale?: boolean }
const line = (style: string, colour: string): ReactNode => <span style={{ flex: '0 0 12px', height: 0, borderTop: `2px ${style} ${colour}` }} />

/**
 * The Z(f) plot with its header strip (port selector, target, the two toggles, Export Touchstone…). Hover and
 * Left/Right drive `cursorF`; the port selector drives `pdnPort`.
 */
export function ZPlot({ result, tags }: { result: PdnResult; tags: string[] }) {
  const store = useAppStore()
  const { cursorF, canExport } = useApp(useShallow((s) => ({ cursorF: s.cursorF, canExport: !!s.pdn.jobId && s.running === null })))
  const port = useShownPort(result)
  const shownPort = result.ports?.find((p) => p.kind === 'load' && p.ref === port.ref)
  const fullwave = useFullwaveCurve()
  const twoDCurve = useTwoDCurve()
  const [showBand, setBand] = useState(true)
  const [showBanks, setBanks] = useState(true)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const box = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const legend = useRef<HTMLDivElement>(null)
  const [legendSize, setLegendSize] = useState({ w: 0, h: 0 })

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setSize((s) => (s.w === el.clientWidth && s.h === el.clientHeight ? s : { w: el.clientWidth, h: el.clientHeight }))
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const idx = cursorF === undefined ? undefined : nearestIndex(result.f, cursorF)
  const tagKey = tags.join('|')
  const portZ = port.signoff ? null : port.z
  const twoD = port.signoff ? twoDCurve : null
  useEffect(() => {
    const c = canvas.current
    if (!c || size.w <= 0 || size.h <= 0) return
    const dpr = window.devicePixelRatio || 1
    c.width = Math.round(size.w * dpr); c.height = Math.round(size.h * dpr)
    const ctx = c.getContext('2d')
    if (ctx) drawZPlot(ctx, { w: size.w, h: size.h, dpr, result, showBand, showBanks, cursor: idx, tags: tagKey ? tagKey.split('|') : [], port: portZ, fullwave, twoD })
  }, [size, result, showBand, showBanks, idx, tagKey, portZ, fullwave, twoD])

  const setIndex = (i: number) => {
    const f = result.f[i]
    if (f !== undefined && store.getState().cursorF !== f) store.getState().setCursorF(f)
  }
  const onMove = (e: React.MouseEvent) => {
    const rect = canvas.current!.getBoundingClientRect()
    const x = e.clientX - rect.left
    if (x < MARGIN.l || x > size.w - MARGIN.r || result.f.length < 2) return
    setIndex(nearestIndex(result.f, logScale(result.f[0], result.f[result.f.length - 1], MARGIN.l, size.w - MARGIN.r).fromPx(x)))
  }
  const onKey = (e: React.KeyboardEvent) => {
    const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
    if (!d) return
    e.preventDefault()
    const cur = store.getState().cursorF
    const i = cur === undefined ? (d > 0 ? 0 : result.f.length - 1) : nearestIndex(result.f, cur) + d
    setIndex(Math.min(result.f.length - 1, Math.max(0, i)))
  }

  // the legend: the curve shown, then the legacy and full-wave curves of the sign-off port and the sign-off curve of a full
  // check applied, then the per-bank curves
  const names = Object.keys(result.z_elem)
  const legacy = port.signoff ? legacyCurve(result) : null
  const fw = port.signoff ? fullwave : null
  const entries: Entry[] = [{ key: 'main', label: mainLabel(port.ref, pdnModel(result)), swatch: line('solid', SIGNOFF.colour) }]
  if (legacy) entries.push({ key: 'legacy', label: LEGACY.label, swatch: line('dashed', LEGACY.colour) })
  if (fw) entries.push(fullwaveLegend(fw))
  if (twoD) entries.push(signoffFwLegend())
  if (showBanks) for (const n of names) entries.push({ key: `bank:${n}`, label: n, swatch: line('dashed', bankColour(names, n)) })
  const legendOn = entries.length > 1
  // at most half the plot's height: a short plot (a small window, banners above it) gets the legend in columns
  const rows = Math.min(entries.length, Math.max(2, Math.floor(((size.h - MARGIN.t - MARGIN.b) / 2 - LEGEND_PAD) / LEGEND_ROW)))
  const entryKey = `${rows}\n${entries.map((e) => `${e.label}${e.stale ? '!' : ''}`).join('\n')}`
  useLayoutEffect(() => {
    const el = legend.current
    const next = el ? { w: el.offsetWidth, h: el.offsetHeight } : { w: 0, h: 0 }
    setLegendSize((s) => (s.w === next.w && s.h === next.h ? s : next))
  }, [legendOn, entryKey])
  // The legend goes to the plot corner with the fewest curve points under it and never over a marker or line label.
  const corner: Corner = useMemo(() => {
    if (!legendOn || size.w <= 0 || size.h <= 0 || legendSize.w <= 0) return 'tr'
    const yr = yRange(result, [...fullwaveRange(fullwave), ...(twoD?.z ?? [])])
    const labels = [...(portZ ? [] : markerLabelBoxes(result, size.w, size.h, yr)), ...lineLabelBoxes(result, size.w, size.h, yr)]
    const extra = [
      ...(legacy ? [{ f: result.f, z: legacy }] : []),
      ...(fw && !fw.stale ? [fullwavePoints(fw)] : []),
      ...(twoD ? [twoD] : []),
    ]
    return legendCorner(plotFrame(size.w, size.h), legendSize, curvePoints(result, size.w, size.h, yr, showBanks, extra, portZ ?? result.z), labels)
  }, [legendOn, size, legendSize, result, showBanks, portZ, legacy, fw, fullwave, twoD])
  const at: React.CSSProperties = {
    [corner[0] === 't' ? 'top' : 'bottom']: corner[0] === 't' ? MARGIN.t + 6 : MARGIN.b + 6,
    [corner[1] === 'r' ? 'right' : 'left']: corner[1] === 'r' ? MARGIN.r + 8 : MARGIN.l + 8,
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: '1 1 auto', minHeight: 0, minWidth: 0 }}>
      <div role="toolbar" aria-label="Plot options" className="nosb" style={{
        display: 'flex', alignItems: 'center', gap: 8, flex: '0 0 37px', height: 37, boxSizing: 'border-box', padding: '0 10px',
        borderBottom: '1px solid var(--line-soft)', background: 'var(--panel-head)', whiteSpace: 'nowrap', overflow: 'hidden',
      }}>
        {/* fits a 1280 px window; were it ever too narrow, the target value is cut (its tooltip says it), never a control */}
        <label style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--muted)', flex: '0 0 auto' }}>Port
          <select aria-label="Port" className="sel mono" value={port.ref} title={shownPort ? connectionText(shownPort) : 'The load port whose |Z| is shown; the sign-off port first'}
            onChange={(e) => store.getState().setPdnPort(e.target.value === port.signoffRef ? null : e.target.value)}>
            <option value={port.signoffRef}>{`${port.signoffRef} · sign-off`}</option>
            {port.others.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </label>
        <span style={{ color: 'var(--muted)', marginLeft: 2, flex: '0 0 auto' }}>Target</span>
        <span className="mono" style={{ color: 'var(--text)', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}
          title={`Z target ${fmtEng(result.z_target, 'Ω')} up to f_max ${fmtEng(result.f_max, 'Hz')}`}>{fmtEng(result.z_target, 'Ω')} ≤ {fmtEng(result.f_max, 'Hz')}</span>
        <div style={{ flex: '1 1 auto' }} />
        <label style={checkbox}><input type="checkbox" checked={showBand} onChange={(e) => setBand(e.target.checked)} />Tolerance band</label>
        <label style={checkbox}><input type="checkbox" checked={showBanks} onChange={(e) => setBanks(e.target.checked)} />Per-bank curves</label>
        <button type="button" className="btn" style={{ height: 22, padding: '0 8px', marginLeft: 2, flex: '0 0 auto' }} disabled={!canExport}
          title="Write the plane model's port matrix Z_board on the run's frequencies as a Touchstone file (.sNp)"
          onClick={() => { void store.getState().saveTouchstone() }}>Export Touchstone…</button>
      </div>
      <div style={{ flex: '1 1 auto', minHeight: 0, padding: 8, display: 'flex' }}>
        <div ref={box} style={{ position: 'relative', flex: '1 1 auto', minWidth: 0, minHeight: 0, overflow: 'hidden', background: '#0F1114', border: '1px solid var(--line-soft)' }}>
          <canvas ref={canvas} role="application" aria-label="Z(f) plot" tabIndex={0}
            onMouseMove={onMove} onKeyDown={onKey}
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block', cursor: 'crosshair', outline: 'none' }} />
          {legendOn && (
            <div ref={legend} data-legend data-corner={corner} style={{
              position: 'absolute', ...at, display: 'grid', gridAutoFlow: 'column', gridTemplateRows: `repeat(${rows}, auto)`, rowGap: 3, columnGap: 14,
              padding: '5px 8px', background: 'rgba(15,17,20,.82)', border: '1px solid var(--line-soft)', borderRadius: 2, pointerEvents: 'none',
            }}>
              {entries.map((e) => (
                <span key={e.key} data-entry={e.key} style={{ display: 'flex', alignItems: 'center', gap: 6, whiteSpace: 'nowrap', overflow: 'hidden', maxWidth: 230, fontSize: 10.5, color: e.stale ? '#6A717B' : '#AEB5BF' }}>
                  {e.swatch}
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{e.label}</span>
                  {e.stale && <Tag text="STALE" title="the board or the rail changed since the full-wave check: not shown" />}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
