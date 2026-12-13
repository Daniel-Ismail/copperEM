import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { PdnResult } from '../engine/types'
import { useApp, useAppStore } from '../store/context'
import { MARGIN, fmtEng, logScale, logTicks, nearestIndex, yRange } from './axes'
import { curvePoints, legendCorner, lineLabelBoxes, markerLabelBoxes, plotFrame, type Corner } from './placement'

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
}


export function drawZPlot(ctx: CanvasRenderingContext2D, a: DrawArgs) {
  const { w, h, result: r } = a
  const L = MARGIN.l, R = w - MARGIN.r, T = MARGIN.t, B = h - MARGIN.b
  ctx.setTransform(a.dpr, 0, 0, a.dpr, 0, 0)
  ctx.clearRect(0, 0, w, h)
  ctx.fillStyle = '#0F1114'
  ctx.fillRect(0, 0, w, h)
  if (r.f.length < 2 || R <= L || B <= T) return
  const [x0, x1] = [r.f[0], r.f[r.f.length - 1]]
  const [y0, y1] = yRange(r)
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
    if (!(r.z[i] > r.z_target) || r.f[i] > r.f_max) continue
    let j = i
    while (j + 1 < r.f.length && r.z[j + 1] > r.z_target && r.f[j + 1] <= r.f_max) j++
    ctx.beginPath()
    ctx.moveTo(X(r.f[i]), yT)
    for (let k = i; k <= j; k++) ctx.lineTo(X(r.f[k]), Y(r.z[k]))
    ctx.lineTo(X(r.f[j]), yT)
    ctx.closePath(); ctx.fill()
    i = j
  }

  // tolerance band, only where z_lo and z_hi exist
  if (a.showBand && r.z_lo.length === r.f.length && r.z_hi.length === r.f.length) {
    ctx.fillStyle = 'rgba(108,182,255,.14)'
    ctx.beginPath()
    r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(r.z_hi[i])) : ctx.moveTo(X(f), Y(r.z_hi[i]))))
    for (let i = r.f.length - 1; i >= 0; i--) ctx.lineTo(X(r.f[i]), Y(r.z_lo[i]))
    ctx.closePath(); ctx.fill()
  }

  // per-bank curves
  if (a.showBanks) {
    const names = Object.keys(r.z_elem)
    ctx.lineWidth = 1; ctx.globalAlpha = .5; ctx.setLineDash([4, 3])
    for (const n of names) {
      const z = r.z_elem[n]
      if (z.length !== r.f.length) continue
      ctx.strokeStyle = bankColour(names, n)
      ctx.beginPath()
      r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(z[i])) : ctx.moveTo(X(f), Y(z[i]))))
      ctx.stroke()
    }
    ctx.globalAlpha = 1; ctx.setLineDash([])
  }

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

  // |Z|
  ctx.strokeStyle = '#6CB6FF'; ctx.lineWidth = 2.2; ctx.lineJoin = 'round'
  ctx.beginPath()
  r.f.forEach((f, i) => (i ? ctx.lineTo(X(f), Y(r.z[i])) : ctx.moveTo(X(f), Y(r.z[i]))))
  ctx.stroke()
  ctx.restore()

  // labels on the target and f_max lines
  ctx.font = UI; ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = '#E3B341'; ctx.textAlign = 'left'
  ctx.fillText(`Z target ${fmtEng(r.z_target, 'Ω')}`, L + 6, yT - 5)
  if (xm < R) { ctx.fillStyle = '#8A929C'; ctx.textAlign = 'right'; ctx.fillText(`f_max ${fmtEng(r.f_max, 'Hz')}`, xm - 5, T + 12) }

  // markers: a triangle on the curve and the id above
  ctx.font = MONO; ctx.textAlign = 'center'
  for (const [id, m] of Object.entries(r.markers)) {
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
    const f = r.f[a.cursor], z = r.z[a.cursor], cx = X(f), cy = Y(z)
    ctx.strokeStyle = 'rgba(255,255,255,.4)'; ctx.lineWidth = 1
    ctx.beginPath(); ctx.moveTo(Math.round(cx) + .5, T); ctx.lineTo(Math.round(cx) + .5, B); ctx.stroke()
    ctx.fillStyle = '#0F1114'; ctx.strokeStyle = '#FFFFFF'; ctx.lineWidth = 1.8
    ctx.beginPath(); ctx.arc(cx, cy, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke()
    const text = `${fmtEng(f, 'Hz')}  ${fmtEng(z, 'Ω')}${a.tags.length ? `  ${a.tags.join(' ')}` : ''}`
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

const checkbox: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', color: '#D4D8DE' }

/** The Z(f) plot with its header strip (port, target, the two toggles). Hover and Left/Right drive `cursorF`. */
export function ZPlot({ result, tags }: { result: PdnResult; tags: string[] }) {
  const store = useAppStore()
  const { cursorF, portRef } = useApp(useShallow((s) => ({ cursorF: s.cursorF, portRef: s.project?.rails[s.activeRail]?.port?.ref })))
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
  useEffect(() => {
    const c = canvas.current
    if (!c || size.w <= 0 || size.h <= 0) return
    const dpr = window.devicePixelRatio || 1
    c.width = Math.round(size.w * dpr); c.height = Math.round(size.h * dpr)
    const ctx = c.getContext('2d')
    if (ctx) drawZPlot(ctx, { w: size.w, h: size.h, dpr, result, showBand, showBanks, cursor: idx, tags: tagKey ? tagKey.split('|') : [] })
  }, [size, result, showBand, showBanks, idx, tagKey])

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

  const names = Object.keys(result.z_elem)
  const legendOn = showBanks && names.length > 0
  const nameKey = names.join('\n')
  useLayoutEffect(() => {
    const el = legend.current
    const next = el ? { w: el.offsetWidth, h: el.offsetHeight } : { w: 0, h: 0 }
    setLegendSize((s) => (s.w === next.w && s.h === next.h ? s : next))
  }, [legendOn, nameKey])
  // The legend goes to the plot corner with the fewest curve points under it and never over a marker or line label.
  const corner: Corner = useMemo(() => {
    if (!legendOn || size.w <= 0 || size.h <= 0 || legendSize.w <= 0) return 'tr'
    const yr = yRange(result)
    const labels = [...markerLabelBoxes(result, size.w, size.h, yr), ...lineLabelBoxes(result, size.w, size.h, yr)]
    return legendCorner(plotFrame(size.w, size.h), legendSize, curvePoints(result, size.w, size.h, yr, showBanks), labels)
  }, [legendOn, size, legendSize, result, showBanks])
  const at: React.CSSProperties = {
    [corner[0] === 't' ? 'top' : 'bottom']: corner[0] === 't' ? MARGIN.t + 6 : MARGIN.b + 6,
    [corner[1] === 'r' ? 'right' : 'left']: corner[1] === 'r' ? MARGIN.r + 8 : MARGIN.l + 8,
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: '1 1 auto', minHeight: 0, minWidth: 0 }}>
      <div role="toolbar" aria-label="Plot options" className="nosb" style={{
        display: 'flex', alignItems: 'center', gap: 10, flex: '0 0 37px', height: 37, boxSizing: 'border-box', padding: '0 10px',
        borderBottom: '1px solid var(--line-soft)', background: 'var(--panel-head)', whiteSpace: 'nowrap', overflow: 'hidden',
      }}>
        <span style={{ color: 'var(--muted)' }}>Port</span><span className="mono" style={{ color: 'var(--text)' }}>{portRef ?? '—'}</span>
        <span style={{ color: 'var(--muted)', marginLeft: 8 }}>Target</span>
        <span className="mono" style={{ color: 'var(--text)' }}>{fmtEng(result.z_target, 'Ω')} ≤ {fmtEng(result.f_max, 'Hz')}</span>
        <div style={{ flex: '1 1 auto' }} />
        <label style={checkbox}><input type="checkbox" checked={showBand} onChange={(e) => setBand(e.target.checked)} />Tolerance band</label>
        <label style={checkbox}><input type="checkbox" checked={showBanks} onChange={(e) => setBanks(e.target.checked)} />Per-bank curves</label>
      </div>
      <div style={{ flex: '1 1 auto', minHeight: 0, padding: 8, display: 'flex' }}>
        <div ref={box} style={{ position: 'relative', flex: '1 1 auto', minWidth: 0, minHeight: 0, overflow: 'hidden', background: '#0F1114', border: '1px solid var(--line-soft)' }}>
          <canvas ref={canvas} role="application" aria-label="Z(f) plot" tabIndex={0}
            onMouseMove={onMove} onKeyDown={onKey}
            style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block', cursor: 'crosshair', outline: 'none' }} />
          {legendOn && (
            <div ref={legend} data-legend data-corner={corner} style={{
              position: 'absolute', ...at, display: 'flex', flexDirection: 'column', gap: 3, padding: '5px 8px',
              background: 'rgba(15,17,20,.82)', border: '1px solid var(--line-soft)', borderRadius: 2, pointerEvents: 'none', maxWidth: 200,
            }}>
              {names.map((n) => (
                <span key={n} style={{ display: 'flex', alignItems: 'center', gap: 6, whiteSpace: 'nowrap', overflow: 'hidden', fontSize: 10.5, color: '#AEB5BF' }}>
                  <span style={{ flex: '0 0 12px', height: 0, borderTop: `2px dashed ${bankColour(names, n)}` }} />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{n}</span>
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
