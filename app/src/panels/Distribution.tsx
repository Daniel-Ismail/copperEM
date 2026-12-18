import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useApp } from '../store/context'
import { COLORMAPS } from '../board/colormaps'
import { eng } from '../format'
import { Provenance, Section, useDcView } from './common'

export const BINS = 24
const HEIGHT = 56 // CSS px, also the placeholder's, so nothing jumps when a result arrives

/** Equal-width bins from the finite minimum to the maximum; the maximum falls in the last bin. NaN cells are skipped. */
export function histogramBins(values: Float32Array, bins: number): { counts: number[]; min: number; max: number } {
  let min = Infinity, max = -Infinity
  for (const v of values) { if (!Number.isFinite(v)) continue; if (v < min) min = v; if (v > max) max = v }
  const counts = new Array<number>(bins).fill(0)
  if (min > max) return { counts, min: 0, max: 0 }
  const span = max - min
  for (const v of values) {
    if (!Number.isFinite(v)) continue
    counts[span === 0 ? 0 : Math.min(bins - 1, Math.floor(((v - min) / span) * bins))]++
  }
  return { counts, min, max }
}

interface Stats { counts: number[]; min: number; max: number; median: number; p95: number; share: number; n: number }

/** Every copper cell has the same area, so the share of area is the share of cells. Values are mV. */
function stats(values: Float32Array, budgetMv: number): Stats | null {
  const sorted = Float32Array.from(values.filter(Number.isFinite)).sort()
  const n = sorted.length
  if (n === 0) return null
  const { counts, min, max } = histogramBins(sorted, BINS)
  const median = n % 2 ? sorted[(n - 1) / 2] : (sorted[n / 2 - 1] + sorted[n / 2]) / 2
  const p95 = sorted[Math.ceil(0.95 * n) - 1]
  let above = 0
  for (let i = n - 1; i >= 0 && sorted[i] > budgetMv; i--) above++
  return { counts, min, max, median, p95, share: above / n, n }
}

const mv = (x: number) => eng(x / 1000, 'V')
const pct = (share: number) => {
  const p = share * 100
  if (p === 0) return '0'
  return p < 0.1 ? '< 0.1' : p < 10 ? p.toFixed(1) : p.toFixed(0)
}

/** DISTRIBUTION OVER PLANE AREA: histogram of the active layer's drop over its copper cells. */
export function Distribution() {
  const activeLayer = useApp((s) => s.view.activeLayer)
  const colormap = useApp((s) => s.view.colormap)
  const { result, stale, unvalidated, live } = useDcView()
  const li = result ? result.grid.layers.indexOf(activeLayer) : -1
  const budgetMv = result ? result.budget_v * 1000 : 0
  const st = useMemo(() => (result && li >= 0 ? stats(result.drop[li], budgetMv) : null), [result, li, budgetMv])

  const ref = useRef<HTMLCanvasElement>(null)
  const [w, setW] = useState(0)
  useLayoutEffect(() => {
    const c = ref.current
    if (!c) return
    const measure = () => setW(c.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(c)
    return () => ro.disconnect()
  }, [st !== null])

  const dpr = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  useEffect(() => {
    const c = ref.current
    if (!c || !st || w === 0) return
    c.width = Math.round(w * dpr)
    c.height = Math.round(HEIGHT * dpr)
    const g = c.getContext('2d')
    if (!g) return
    g.clearRect(0, 0, c.width, c.height)
    const lut = COLORMAPS[colormap]
    const top = Math.max(...st.counts, 1)
    const bw = c.width / BINS
    st.counts.forEach((n, i) => {
      const k = Math.round(((i + 0.5) / BINS) * 255) * 4 // colour at the bin centre, linear t
      g.fillStyle = `rgb(${lut[k]},${lut[k + 1]},${lut[k + 2]})`
      const h = Math.round((n / top) * (c.height - 2 * dpr))
      g.fillRect(Math.round(i * bw), c.height - h, Math.max(1, Math.round(bw) - Math.max(1, Math.round(dpr))), h)
    })
    if (budgetMv >= st.min && budgetMv <= st.max && st.max > st.min) {
      const x = Math.round(((budgetMv - st.min) / (st.max - st.min)) * c.width)
      g.strokeStyle = '#FFFFFF'
      g.lineWidth = Math.max(1, Math.round(dpr))
      g.setLineDash([3 * dpr, 2 * dpr])
      g.beginPath(); g.moveTo(x, 0); g.lineTo(x, c.height); g.stroke()
    }
  }, [st, w, dpr, colormap, budgetMv])

  return (
    <Section title="Distribution over plane area">
      <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 4 }}>
        <div style={{ position: 'relative', height: HEIGHT, borderBottom: '1px solid #343941' }}>
          {st ? (
            <canvas ref={ref} data-histogram="" data-bins={BINS} role="img" aria-label="Histogram of the drop over the plane area"
              style={{ position: 'absolute', inset: 0, width: '100%', height: HEIGHT, display: 'block' }} />
          ) : (
            <div style={{
              position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
              color: 'var(--muted)', fontSize: 11, border: '1px dashed var(--line)', boxSizing: 'border-box',
            }}>
              {result && li < 0 ? `No map on ${activeLayer}` : 'No result'}
            </div>
          )}
        </div>
        <div className="mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, color: 'var(--muted)', minHeight: 14 }}>
          <span>{st ? mv(st.min) : ''}</span><span>{st ? mv(st.max) : ''}</span>
        </div>
        {st && result && (
          <>
            <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{`median ${mv(st.median)} · p95 ${mv(st.p95)}`}</div>
            {/* R9: the rail's drop map; with the GND return in the budget the share is of the rail drop alone */}
            <div className="mono" style={{ fontSize: 11.5, color: 'var(--text-2)', whiteSpace: 'nowrap' }}>{`${pct(st.share)} % of plane area above ${eng(result.budget_v, 'V')}`}</div>
            {result.budget_mode === 'rail+return' && (
              <div style={{ fontSize: 10.5, color: 'var(--muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
                title="The budget applies to rail drop + GND rise per load (Loads); this map is the rail drop alone.">
                rail drop alone · the budget adds GND rise
              </div>
            )}
            <div data-solved="" style={{ marginLeft: -8 }}><Provenance converged={result.converged} stale={stale} unvalidated={unvalidated} live={live} /></div>
          </>
        )}
      </div>
    </Section>
  )
}
