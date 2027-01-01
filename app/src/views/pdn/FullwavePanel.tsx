import { useEffect, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../../board/overlays/Tag'
import {
  FULLWAVE_DEFAULT_LIMIT_S, isRefused, pdnModel, type FullwaveEstimateRow, type FullwavePreset, type FullwavePresetRow, type FullwaveRefusedRow, type FullwaveResultWire, type PdnResult,
} from '../../engine/types'
import { eng } from '../../format'
import { isStale } from '../../nets/status'
import { fmtEng } from '../../plots/axes'
import { useApp, useAppStore } from '../../store/context'
import { appliedCheck, isPointless, selectedPreset, selectedRow, timeLimitOf, verdictOf, type FullwaveCancelled, type FullwaveRunning, type FullwaveState } from '../../store/fullwave'

const NAME: Record<FullwavePreset, string> = { fast: 'Fast', standard: 'Standard', fine: 'Fine' }

const TH: React.CSSProperties = {
  font: '600 10.5px var(--font-ui)', letterSpacing: '.06em', textTransform: 'uppercase', color: 'var(--muted)',
  padding: '0 8px', height: 22, boxSizing: 'border-box', borderBottom: '1px solid var(--line)', background: '#1D2025',
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 0, position: 'sticky', top: 0, zIndex: 1,
}
const TD: React.CSSProperties = {
  padding: '0 8px', height: 22, boxSizing: 'border-box', borderBottom: '1px solid var(--line-soft)', color: '#D4D8DE',
  whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 0,
}
const NUM: React.CSSProperties = { ...TD, textAlign: 'right' }
/** One line that never wraps: ellipsis, and its full text as the tooltip. */
const LINE: React.CSSProperties = { whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }
const DASH = '—'

/** Three significant digits, no exponent: `11.8`, `241`, `2.10`. */
function sig3(x: number): string {
  if (!Number.isFinite(x)) return DASH
  if (x === 0) return '0.00'
  return x.toFixed(Math.max(0, 2 - Math.floor(Math.log10(Math.abs(x)))))
}
const mhz = (f: number | null) => (f === null ? DASH : sig3(f / 1e6))
/** Wall time in minutes, one decimal: `21.8`; under 6 s `< 0.1` (never 0.0 for a check that takes time). */
const minutes = (s: number) => (s > 0 && s < 6 ? '< 0.1' : (s / 60).toFixed(1))
/** A limit in minutes as typed: `45`, `120`, `7.5`. */
const limitMin = (s: number) => String(Number((s / 60).toPrecision(4)))
/** An ETA in minutes: `< 1 min`, `8.5 min`, `11 min`. */
function etaText(s: number): string {
  if (s < 60) return '< 1 min'
  return s < 600 ? `${(s / 60).toFixed(1)} min` : `${Math.round(s / 60)} min`
}

/** A header cell: its label (uppercased like the other tables) and its unit, whose case is kept (MHz, min). */
function Th({ label, unit, keep, num, title }: { label: string; unit?: string; keep?: boolean; num?: boolean; title: string }) {
  return (
    <th scope="col" title={title} style={{ ...TH, textAlign: num ? 'right' : 'left' }}>
      {keep ? <span data-unit style={{ textTransform: 'none' }}>{label}</span> : label}
      {unit && <> <span data-unit style={{ textTransform: 'none' }}>{unit}</span></>}
    </th>
  )
}

/** Why the rail was solved on the lumped model instead: the engine's own notes on it (the last one names the outcome). */
function lumpedWhy(r: PdnResult): string[] {
  return r.warnings.map((w) => (typeof w === 'string' ? w : w.text)).filter((t) => /legacy lumped model used$|: lumped model$/.test(t))
}

/**
 * The PDN tab's full-wave check (spec §6.4-§6.7, §7.3; R23.3): left, openEMS, the mode, the time limit, the mesh presets'
 * estimates and Run / Cancel; right, the check's progress, then its comparison with the 2D model, verdict and sign-off.
 */
export function FullwavePanel({ r }: { r: PdnResult }) {
  const store = useAppStore()
  const plane = pdnModel(r) === '2d'
  // the engine is asked where openEMS is once per mount (when nothing is known yet); a failure is shown, and asked again
  // only by Locate…
  const asked = useRef(false)
  useEffect(() => {
    if (!plane || asked.current) return
    asked.current = true
    const f = store.getState().fullwave
    if (f.openems === undefined && !f.locating) void store.getState().locateOpenEms()
  }, [plane, store])
  if (!plane) {
    return (
      <div data-fullwave-panel style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', whiteSpace: 'nowrap' }}>
        <div style={{ maxWidth: 760, padding: '0 16px', whiteSpace: 'normal', lineHeight: '18px' }}>
          <div style={{ color: 'var(--text)' }}>Needs the plane model: the full-wave check compares with the 2D plane model</div>
          {lumpedWhy(r).map((t) => <div key={t}>{t}</div>)}
        </div>
      </div>
    )
  }
  return (
    <div data-fullwave-panel style={{ height: '100%', minHeight: 0, display: 'flex' }}>
      <section aria-label="Full-wave setup" style={{
        flex: '0 0 56%', minWidth: 0, minHeight: 0, overflow: 'auto', display: 'flex', flexDirection: 'column', borderRight: '1px solid var(--line)',
      }}>
        <OpenEmsStatus />
        <Controls />
        <Presets />
        <Message />
      </section>
      <section aria-label="Full-wave result" style={{ flex: '1 1 0', minWidth: 0, minHeight: 0, overflow: 'auto', display: 'flex', flexDirection: 'column' }}>
        <CheckPane />
      </section>
    </div>
  )
}

// ---- left: openEMS, controls, presets ---------------------------------------------------------------------------

const ROW: React.CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 8, padding: '0 10px', whiteSpace: 'nowrap', overflow: 'hidden', boxSizing: 'border-box',
}

function OpenEmsStatus() {
  const store = useAppStore()
  const { exe, locating, error } = useApp(useShallow((s) => ({ exe: s.fullwave.openems, locating: !!s.fullwave.locating, error: s.fullwave.locateError })))
  const found = !!exe?.found
  return (
    <>
      <div aria-label="openEMS status" data-nowrap style={{ ...ROW, flex: '0 0 26px', height: 26, borderBottom: '1px solid var(--line-soft)' }}>
        <span aria-hidden="true" style={{ width: 7, height: 7, borderRadius: 4, flex: '0 0 7px', background: locating || !exe ? '#4E555E' : found ? 'var(--ok)' : 'var(--warn)' }} />
        {locating || (!exe && !error) ? <span style={{ color: 'var(--muted)', flexShrink: 0 }}>Locating openEMS…</span>
          : !exe ? <span style={{ color: 'var(--muted)', flexShrink: 0 }}>openEMS not located</span>
          : found ? (
            <>
              <span style={{ color: '#D4D8DE', flexShrink: 0 }}>openEMS</span>
              <span className="mono" style={{ color: 'var(--ok)', flexShrink: 0 }}>{exe.version ?? 'unknown version'}</span>
              {exe.builtin ? <span title={exe.path ?? ''} style={{ color: 'var(--muted)', flexShrink: 0 }}>built in</span>
                : <span className="mono" title={exe.path ?? ''} style={{ ...LINE, color: 'var(--muted)' }}>{exe.path}</span>}
            </>
          ) : <span style={{ color: 'var(--warn)', flexShrink: 0 }}>openEMS not found</span>}
        {error && <span title={error} style={{ ...LINE, color: 'var(--fail-text)' }}>{error}</span>}
        <span style={{ flex: '1 1 auto' }} />
        {exe?.builtin_available && found && !exe.builtin && (
          <button type="button" className="btn" disabled={locating} style={{ height: 20, padding: '0 8px', flexShrink: 0 }}
            title="Go back to the openEMS that comes with CopperEM" onClick={() => void store.getState().useBuiltinOpenEms()}>Use built-in</button>
        )}
        <button type="button" className="btn" disabled={locating} style={{ height: 20, padding: '0 8px', flexShrink: 0 }}
          title={exe?.builtin ? 'Optional: run another openEMS instead of the built-in one; the engine checks it and remembers it'
            : 'Pick the openEMS executable; the engine checks it and remembers it'}
          onClick={() => void store.getState().locateOpenEmsDialog()}>{exe?.builtin ? 'Change…' : 'Locate…'}</button>
      </div>
      {exe && !exe.found && !locating && (
        <div aria-label="openEMS help" style={{ flex: '0 0 auto', padding: '3px 10px 4px', borderBottom: '1px solid var(--line-soft)', color: 'var(--text-2)', fontSize: 11, lineHeight: '17px' }}>
          {[
            'openEMS comes with CopperEM, but it is missing here or cannot start (an antivirus may have removed it): install CopperEM again',
            'To use another openEMS, Locate… it. Running CopperEM from its source: tools/openems/README.md says how to build one',
          ].map((t) => <div key={t} data-nowrap title={t} style={LINE}>{t}</div>)}
        </div>
      )}
    </>
  )
}

/** The selected preset's row when the limit would stop it with nothing to compare. */
function pointlessRow(f: FullwaveState) {
  const row = selectedRow(f)
  return row && f.estimate && isPointless(row, f.estimate) ? row : undefined
}

/** The time limit (s) the selected preset needs, when it does not fit the one set. */
function limitFor(f: FullwaveState): number | undefined {
  const row = selectedRow(f)
  return row && !row.fits ? row.limit_s : undefined
}

/** Mode, time limit, Estimate, Run and Cancel. */
function Controls() {
  const store = useAppStore()
  const st = useApp(useShallow((s) => ({
    found: !!s.fullwave.openems?.found, mode: s.fullwave.mode, limit: timeLimitOf(s.fullwave) ?? FULLWAVE_DEFAULT_LIMIT_S,
    estimating: !!s.fullwave.estimating, busy: !!s.fullwave.running || !!s.fullwave.starting,
    cancelling: !!s.fullwave.running?.cancelling, canCancel: !!s.fullwave.running && !s.fullwave.running.cancelling, ending: !!s.fullwave.ending,
    current: !!s.pdn.result && !!s.pdn.jobId && !s.pdn.stale, estimated: !!s.fullwave.estimate, preset: selectedPreset(s.fullwave),
    pointless: pointlessRow(s.fullwave) !== undefined, needs: limitFor(s.fullwave),
  })))
  const [draft, setDraft] = useState<string | null>(null)
  const shown = limitMin(st.limit)
  const text = draft ?? shown
  const v = Number(text.trim())
  const bad = text.trim() === '' || !Number.isFinite(v) || v <= 0
  const commit = () => {
    if (draft === null || bad) return
    if (draft.trim() !== shown) store.getState().setFullwaveTimeLimit(v * 60)
    setDraft(null)
  }
  // the engine runs one check at a time and holds it until the check has ended: a cancelled or dropped check still running
  // there keeps Run and Estimate off
  const canEstimate = st.found && st.current && !st.busy && !st.ending
  const runWhy = !st.found ? 'openEMS not found: Locate… it'
    : !st.current ? 'run the PDN analysis first: the check runs on a current PDN result'
      : st.cancelling ? 'cancelling: the engine is ending the check'
        : st.busy ? 'a check is running' : st.ending ? 'the check stopped before is still ending in the engine'
          : st.estimating ? 'estimating' : !st.estimated ? 'estimate the check first'
            : !st.preset ? 'pick a mesh preset' : st.pointless ? 'the time limit is too short: nothing would be left to compare' : `run the ${st.mode} check on the ${NAME[st.preset]} mesh`
  const canRun = st.found && st.current && !st.busy && !st.ending && !st.estimating && st.estimated && !!st.preset && !st.pointless
  return (
    <div role="toolbar" aria-label="Full-wave controls" data-nowrap style={{ ...ROW, flex: '0 0 30px', height: 30, borderBottom: '1px solid var(--line-soft)', background: 'var(--panel-head)' }}>
      <span style={{ color: 'var(--muted)' }}>Mode</span>
      <div role="radiogroup" aria-label="Check mode" style={{ display: 'flex', flex: '0 0 auto', gap: 1, padding: 1, background: '#111316', border: '1px solid var(--line)', borderRadius: 3 }}>
        {(['quick', 'full'] as const).map((m) => (
          <button key={m} type="button" role="radio" className="seg" aria-checked={st.mode === m} disabled={st.busy}
            title={m === 'quick' ? 'One run: the sign-off load excited, every other port terminated' : 'One run per port: the full-wave Z_in, which signs off; usually over the limit'}
            onClick={() => store.getState().setFullwaveMode(m)}>{m === 'quick' ? 'Quick' : 'Full'}</button>
        ))}
      </div>
      <label style={{ display: 'flex', alignItems: 'center', gap: 5, color: 'var(--muted)', flexShrink: 0 }} title="Hard wall-clock limit of the whole check: no check runs past it">
        <span>Limit</span>
        <input aria-label="Time limit (min)" aria-invalid={draft !== null && bad ? true : undefined} value={text} inputMode="decimal" spellCheck={false}
          disabled={st.busy}
          style={{
            width: 44, height: 20, padding: '0 4px', boxSizing: 'border-box', textAlign: 'right', background: '#141619', border: '1px solid',
            borderColor: draft !== null && bad ? 'var(--fail)' : '#343941', borderRadius: 3, color: 'var(--text)', font: '11px var(--font-mono)',
          }}
          onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setDraft(null) }} />
        <span>min</span>
      </label>
      <button type="button" className="btn" disabled={!canEstimate} style={{ height: 22, flexShrink: 0 }}
        title={canEstimate ? 'Estimate each mesh preset: cells, runs, wall time and the lowest frequency within the limit' : runWhy}
        onClick={() => void store.getState().estimateFullwave()}>Estimate</button>
      {st.needs !== undefined && !st.estimating && st.preset && (
        <button type="button" className="btn" disabled={!canEstimate} style={{ height: 22, flexShrink: 0 }}
          title={`Set the limit to what the whole ${NAME[st.preset]} check needs, with a margin. openEMS uses every processor core until it ends; Cancel stops it at any time`}
          onClick={() => store.getState().setFullwaveTimeLimit(st.needs!)}>Use {limitMin(st.needs)} min</button>
      )}
      <span style={{ flex: '1 1 auto' }} />
      <button type="button" className="btn" disabled={!canRun} title={runWhy} style={{
        height: 22, flexShrink: 0, ...(canRun ? { background: '#1F4E7A', borderColor: '#2E6CA6', color: '#EAF4FF' } : {}),
      }} onClick={() => void store.getState().runFullwave()}>Run</button>
      <button type="button" className="btn" disabled={!st.canCancel} style={{ height: 22, flexShrink: 0 }}
        title={st.cancelling ? 'cancelling: the engine is ending the check' : 'Stop the check now; its finished runs stay cached'}
        onClick={() => void store.getState().cancelFullwave()}>Cancel</button>
    </div>
  )
}

/** The labels of a preset row (R23.4): UNVALIDATED with its reason, over limit, the refusal, the note, the default. */
function labelsOf(row: FullwavePresetRow, isDefault: boolean): { text: string; title?: string; tone: 'tag' | 'warn' | 'muted' }[] {
  if (isRefused(row)) return [{ text: row.refused, title: row.refused, tone: 'warn' }]
  const out: { text: string; title?: string; tone: 'tag' | 'warn' | 'muted' }[] = []
  if (!row.validated[0]) out.push({ text: 'UNVALIDATED', title: row.validated[1], tone: 'tag' })
  if (!row.fits) out.push({ text: 'over limit', title: 'its estimate does not fit the time limit: it stops at the limit, valid only above its f_lo', tone: 'warn' })
  if (isDefault) out.push({ text: 'default', title: 'the finest validated preset that fits the time limit', tone: 'muted' })
  if (row.note) out.push({ text: row.note, title: row.note, tone: 'muted' })
  return out
}

/** A preset's row before an estimate: its name only; nothing is known of it and it cannot be picked. */
interface PlaceholderRow { preset: FullwavePreset; placeholder: true }
const PLACEHOLDERS: PlaceholderRow[] = (['fast', 'standard', 'fine'] as const).map((p) => ({ preset: p, placeholder: true }))
const isPlaceholder = (r: FullwavePresetRow | PlaceholderRow): r is PlaceholderRow => 'placeholder' in r

function Presets() {
  const store = useAppStore()
  const { estimate, preset, estimating, busy } = useApp(useShallow((s) => ({
    estimate: s.fullwave.estimate, preset: selectedPreset(s.fullwave), estimating: !!s.fullwave.estimating, busy: !!s.fullwave.running || !!s.fullwave.starting,
  })))
  const rows: (FullwavePresetRow | PlaceholderRow)[] = estimate?.presets ?? PLACEHOLDERS
  return (
    <div style={{ flex: '0 0 auto', opacity: estimating ? 0.55 : 1 }}>
      <table aria-label="Mesh presets" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
        <colgroup>
          <col style={{ width: 92 }} /><col style={{ width: 120 }} /><col style={{ width: 64 }} /><col style={{ width: 48 }} />
          <col style={{ width: 68 }} /><col style={{ width: 84 }} /><col />
        </colgroup>
        <thead>
          <tr>
            <Th label="Preset" title="Mesh preset, coarse to fine (Fine: ≥ 3 cells across each cavity dielectric, λ/20)" />
            <Th label="Wall time" unit="(min)" num title="Estimated wall time of the runs not cached, openEMS set-ups included" />
            <Th label="Cells" num title="Cells of the preset's mesh" />
            <Th label="Runs" num title="Runs of the check: 1 quick, one per port full" />
            <Th label="Cached" num title="Runs already in the engine's run cache: free" />
            <Th label="f_lo" unit="(MHz)" keep num title="The lowest frequency the check can reach within the time limit" />
            <Th label="Status" title="UNVALIDATED, over limit, refused, the preset's note" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const none = isPlaceholder(row)
            const refused = !none && isRefused(row)
            const e: FullwaveEstimateRow | null = isPlaceholder(row) || isRefused(row) ? null : row
            const on = !none && preset === row.preset
            const labels = none ? [] : labelsOf(row, estimate?.default === row.preset)
            const vals = e ? [minutes(e.seconds), eng(e.cells, ''), String(e.runs), String(e.cached_runs), mhz(e.f_lo_hz)] : [DASH, DASH, DASH, DASH, DASH]
            const statusT = labels.map((l) => l.text).join(' · ')
            return (
              <tr key={row.preset} data-preset={row.preset} aria-selected={on}
                style={{ background: on ? 'rgba(78,161,255,.16)' : undefined, cursor: none || refused || busy ? 'default' : 'pointer' }}
                onClick={() => { if (!none && !refused && !busy) store.getState().pickFullwavePreset(row.preset) }}>
                <td style={TD} title={NAME[row.preset]}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'inherit' }}>
                    <input type="radio" name="fullwave-preset" checked={on} disabled={none || refused || busy} style={{ margin: 0, accentColor: '#6CB6FF' }}
                      onChange={() => store.getState().pickFullwavePreset(row.preset)} />
                    {NAME[row.preset]}
                  </label>
                </td>
                {vals.map((t, i) => (
                  <td key={i} className="mono" style={{ ...NUM, ...(i === 0 && e && !e.fits ? { color: 'var(--warn)' } : {}) }} title={t}>{t}</td>
                ))}
                <td style={TD} title={statusT}>
                  {labels.map((l, i) => (
                    <span key={i}>
                      {i > 0 && <span style={{ color: '#6A717B' }}> · </span>}
                      {l.tone === 'tag' ? <Tag text={l.text} title={l.title} />
                        : <span title={l.title} style={{ color: l.tone === 'warn' ? 'var(--warn)' : 'var(--muted)' }}>{l.text}</span>}
                    </span>
                  ))}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** One line under the presets: the estimate's error or state, where an over-limit pick stops, or why there is no default. */
function Message() {
  const m = useApp(useShallow((s) => {
    const f = s.fullwave, e = f.estimate, sel = selectedPreset(f)
    const row = e?.presets.find((x) => x.preset === sel)
    if (f.estimateError) return { text: f.estimateError, tone: 'fail' as const }
    if (f.estimating) return { text: 'Estimating each preset: openEMS is timed on this machine the first time, about a minute', tone: 'muted' as const }
    if (s.pdn.stale && s.pdn.result) return { text: 'The board or rail changed: run the PDN analysis again, then estimate', tone: 'warn' as const }
    if (e?.presets.every(isRefused)) return { text: 'openEMS cannot check this rail: the reason is on the right', tone: 'warn' as const }
    if (!e) return { text: 'Estimate the check to see each mesh preset\'s wall time within the limit', tone: 'muted' as const }
    if (row && !isRefused(row) && !row.fits) {
      const lim = `${limitMin(e.time_limit_s)} min`
      return {
        text: isPointless(row, e)
          ? `${NAME[row.preset]} cannot finish within ${lim}: nothing would be left to compare. It needs about ${hours(row.limit_s)}`
          : `${NAME[row.preset]} does not fit the ${lim} limit: the check will stop at the limit and be valid only above ${fmtEng(row.f_lo_hz!, 'Hz')}`,
        tone: 'warn' as const,
      }
    }
    return { text: e.why, tone: e.default === null && !sel ? 'warn' as const : 'muted' as const }
  }))
  const color = m.tone === 'fail' ? 'var(--fail-text)' : m.tone === 'warn' ? 'var(--warn)' : 'var(--muted)'
  return (
    <div data-testid="fullwave-message" data-nowrap title={m.text} style={{
      flex: '0 0 22px', height: 22, lineHeight: '22px', padding: '0 10px', fontSize: 11, color, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
    }}>{m.text}</div>
  )
}

/** Minutes, and hours once they say more: `52 min`, `13 h`. */
const hours = (s: number) => (s < 7200 ? `${Math.ceil(s / 60)} min` : `${(s / 3600).toFixed(s < 36_000 ? 1 : 0)} h`)

// ---- right: progress, comparison, verdict ------------------------------------------------------------------------

/** How the check stands in the sign-off (spec §7.3): applied, being applied, or why not. */
interface SignoffState { stale: boolean; applying: boolean; applied: boolean; notApplied?: string }

/** Every mesh preset refused: why, in full (a preset's row cuts it off), once when it is the same for all of them. */
function Refused({ rows }: { rows: FullwaveRefusedRow[] }) {
  const same = rows.every((r) => r.refused === rows[0].refused)
  const lines = same ? rows[0].refused.split('; ') : rows.map((r) => `${NAME[r.preset]}: ${r.refused}`)
  return (
    <div role="note" aria-label="Why this rail cannot be checked" style={{ padding: '8px 12px', whiteSpace: 'normal', lineHeight: '18px', color: 'var(--text-2)' }}>
      <div style={{ color: 'var(--warn)' }}>openEMS cannot check this rail on any mesh. Another mode or time limit does not change that.</div>
      {lines.map((t) => <div key={t}>{t}</div>)}
    </div>
  )
}

function CheckPane() {
  const { running, starting, error, failed, cancelled, result, mine, ending, estimate, ...so } = useApp(useShallow((s) => ({
    running: s.fullwave.running, starting: !!s.fullwave.starting, error: s.fullwave.error, failed: !!s.fullwave.failed, cancelled: s.fullwave.cancelled,
    result: s.fullwave.result, mine: s.fullwave.forPdnJob === s.pdn.jobId, ending: !!s.fullwave.ending, estimate: s.fullwave.estimate,
    // a check is stale with its PDN result: the board or rail changed (or the live board moved on)
    stale: s.fullwave.stale || isStale(s.pdn), applying: !!s.fullwave.applying, applied: !!appliedCheck(s), notApplied: s.fullwave.notApplied,
  })))
  const shown = result && mine ? result : undefined
  const busy = !!running || starting
  const idle = !busy && !error && !cancelled && !shown
  const refused = estimate?.presets.filter(isRefused) ?? []
  const blocked = refused.length > 0 && refused.length === estimate?.presets.length
  return (
    <>
      {busy && <Progress running={running} />}
      {error && (
        <div data-testid="fullwave-error" data-nowrap title={error} style={{
          flex: '0 0 24px', height: 24, lineHeight: '24px', padding: '0 10px', color: 'var(--fail-text)', borderBottom: '1px solid var(--line-soft)', ...LINE,
        }}>{error}</div>
      )}
      {error && failed && !busy && <SignoffLine text="2D signs off: a check that failed is never applied" />}
      {cancelled && !busy && <Cancelled c={cancelled} />}
      {shown && !busy && <Result r={shown} so={so} />}
      {idle && blocked && <Refused rows={refused} />}
      {idle && !blocked && (
        <div style={{ flex: '1 1 auto', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', padding: '0 12px', whiteSpace: 'nowrap', overflow: 'hidden' }}>
          {ending ? <span title="The engine runs one check at a time: Run waits until it has ended" style={LINE}>Ending the check stopped before…</span>
            : <span title="Until a check is run the 2D plane model signs off" style={LINE}>No full-wave check yet: estimate, pick a mesh preset, run</span>}
        </div>
      )}
    </>
  )
}

/** The line that says what signs off. */
function SignoffLine({ text, warn }: { text: string; warn?: boolean }) {
  return (
    <div data-testid="fullwave-signoff" data-nowrap title={text} style={{
      ...LINE, flex: '0 0 22px', padding: '0 10px', height: 22, lineHeight: '22px', borderBottom: '1px solid var(--line-soft)', color: warn ? 'var(--warn)' : '#D4D8DE',
    }}>{text}</div>
  )
}

/** How far the check is (0-100): the runs done, the current run by its steps against the check's own estimate. */
function fraction(p: FullwaveRunning): number {
  if (p.phase === 'compare') return 100
  if (p.run === null || p.runs === null || p.runs < 1 || p.run < 1) return 0
  const done = p.run - 1
  const part = p.phase === 'run' ? (p.cached ? 1 : p.step !== null && p.planSteps ? Math.min(1, p.step / p.planSteps) : 0) : 0
  return Math.round(((done + part) / p.runs) * 1000) / 10
}

function phaseText(p: FullwaveRunning): string {
  const run = p.run !== null && p.runs !== null ? `Run ${p.run} of ${p.runs}` : ''
  switch (p.phase) {
    case 'estimate': return 'Preparing: the model, then timing openEMS on this board'
    case 'setup': return `${run} · ${p.excite ?? 'a port'} excited · setting up`
    case 'run': return p.cached ? `${run} · ${p.excite ?? 'a port'} · from the run cache` : `${run} · ${p.excite ?? 'a port'} excited`
    case 'compare': return 'Comparing with the 2D model'
    default: return 'Starting…'
  }
}

function Progress({ running }: { running: FullwaveRunning | undefined }) {
  const p = running
  const pct = p ? fraction(p) : 0
  // no ETA while cancelling; "past the estimate" only for a run openEMS is stepping past the estimate's steps (a run the
  // cache serves, or a set-up, has no ETA of its own)
  const eta = !p || p.cancelling || p.phase === 'compare' ? null
    : p.etaS !== null ? { text: `ETA ${etaText(p.etaS)}`, title: 'Time to the end of the runs at openEMS\'s own pace, never past the limit' }
      : p.phase === 'run' && !p.cached
        ? { text: 'past the estimate', title: 'This run is past the estimate\'s steps: it runs on to its ring-down, its bound or its share of the time limit' }
        : null
  const head = !p ? 'Starting…' : p.cancelling ? 'Cancelling…' : phaseText(p)
  const headTitle = p?.cancelling ? 'The engine is stopping openEMS; Run is available again when the check has ended' : head
  const detail = p ? [
    p.preset ? `${NAME[p.preset]} mesh` : null, `${p.mode === 'quick' ? 'Quick' : 'Full'} check`,
    p.timeLimitS !== null ? `limit ${limitMin(p.timeLimitS)} min` : null,
    p.phase === 'run' && !p.cached && p.step !== null ? `step ${eng(p.step, '')}${p.planSteps ? ` of ~${eng(p.planSteps, '')}` : ''}` : null,
  ].filter(Boolean).join(' · ') : ''
  return (
    <div data-testid="fullwave-progress" style={{ flex: '0 0 auto', padding: '5px 10px 6px', borderBottom: '1px solid var(--line-soft)' }}>
      <div data-nowrap style={{ display: 'flex', alignItems: 'baseline', gap: 10, height: 18, whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <span title={headTitle} style={{ ...LINE, color: p?.cancelling ? 'var(--warn)' : 'var(--text)' }}>{head}</span>
        <span style={{ flex: '1 1 auto' }} />
        {eta && <span className="mono" title={eta.title} style={{ flexShrink: 0, color: p?.etaS === null ? 'var(--warn)' : 'var(--text-2)' }}>{eta.text}</span>}
      </div>
      <div role="progressbar" aria-label="Full-wave check progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}
        style={{ height: 4, margin: '4px 0 5px', background: '#24282E', borderRadius: 1 }}>
        <div style={{ width: `${pct}%`, height: 4, background: 'var(--accent)', borderRadius: 1 }} />
      </div>
      <div className="mono" data-nowrap title={detail} style={{ ...LINE, height: 16, fontSize: 10.5, color: 'var(--muted)' }}>{detail}</div>
    </div>
  )
}

/** The verdict pill: PASS, FLAG, NOT COMPARED, STALE or Cancelled. */
function Pill({ text, tone, title }: { text: string; tone: 'ok' | 'warn' | 'muted'; title?: string }) {
  const bg = tone === 'ok' ? 'var(--ok)' : tone === 'warn' ? 'var(--warn)' : 'transparent'
  return (
    <span data-testid="fullwave-verdict" title={title} style={{
      font: '700 10.5px var(--font-ui)', letterSpacing: '.05em', padding: '1px 6px', borderRadius: 2, flexShrink: 0, whiteSpace: 'nowrap',
      background: bg, color: tone === 'muted' ? 'var(--text-2)' : '#0E1620', border: tone === 'muted' ? '1px solid #4A5059' : '1px solid transparent',
    }}>{text}</span>
  )
}

function Cancelled({ c }: { c: FullwaveCancelled }) {
  const count = c.finished !== null && c.runs !== null ? `${c.finished} of ${c.runs} runs had finished. ` : ''
  const note = `${count}Runs finished before the cancel stay cached: the next check of the same model runs only the others`
  return (
    <>
      <div style={{ flex: '0 0 auto', padding: '4px 10px', borderBottom: '1px solid var(--line-soft)' }}>
        <div data-nowrap style={{ display: 'flex', alignItems: 'center', gap: 8, height: 20, whiteSpace: 'nowrap', overflow: 'hidden' }}>
          <Pill text="Cancelled" tone="muted" title={c.message} />
          {c.message !== 'cancelled' && <span title={c.message} style={{ ...LINE, color: 'var(--text-2)' }}>{c.message}</span>}
        </div>
        <div data-nowrap title={note} style={{ ...LINE, color: 'var(--muted)', fontSize: 11, height: 18, lineHeight: '18px' }}>{note}</div>
      </div>
      <SignoffLine text="2D signs off: a cancelled check is never applied" />
    </>
  )
}

/** The sign-off note (§7.3) from the result and whether it is applied: never hard-coded, never from a stale check. */
function signoffNote(r: FullwaveResultWire, so: SignoffState): string {
  if (so.stale) return 'Stale: the board or rail changed since this check; not applied: the 2D model signs off'
  if (so.notApplied) return `Not applied: ${so.notApplied}; the 2D model signs off`
  if (so.applying) return 'Applying the check to the sign-off…'
  if (r.mode === 'quick') return '2D signs off; a disagreement is a warning'
  if (!r.used) return '2D signs off: the full check was not compared'
  return so.applied ? `Sign-off uses the worse of 2D and full-wave above ${fmtEng(r.f_lo_hz, 'Hz')}` : 'Not applied: the 2D model signs off'
}

function Result({ r, so }: { r: FullwaveResultWire; so: SignoffState }) {
  const { stale } = so
  const v = verdictOf(r)
  const c = r.comparison
  const shift = (rel: number | null) => (rel === null ? 'no partner' : `${rel >= 0 ? '+' : ''}${(rel * 100).toFixed(2)}`)
  const note = signoffNote(r, so)
  const head = `${r.mode === 'quick' ? 'Quick' : 'Full'} check · ${NAME[r.preset]} mesh`
  // on the line: cells and wall time; the runs, the ports and the limit in its tooltip (the line has no room for them)
  const facts = ` · ${eng(r.cells, '')} cells · ${etaText(r.seconds)}`
  const factsTitle = `${eng(r.cells, '')} cells · ${r.runs} run${r.runs === 1 ? '' : 's'} · ${r.ports.length} full-wave port${r.ports.length === 1 ? '' : 's'}`
    + `${r.ports.length ? ` (${r.ports.join(', ')})` : ''} · ${minutes(r.seconds)} min of the ${limitMin(r.time_limit_s)} min limit`
  return (
    <div style={{ flex: '0 0 auto', display: 'flex', flexDirection: 'column' }}>
      <div data-testid="fullwave-head" data-nowrap style={{ ...ROW, gap: 6, height: 26, flex: '0 0 26px', borderBottom: '1px solid var(--line-soft)' }}>
        {stale ? <Pill text="STALE" tone="warn" title="The board or rail changed since this check: run the PDN analysis and the check again" />
          : <Pill text={v} tone={v === 'PASS' ? 'ok' : v === 'FLAG' ? 'warn' : 'muted'}
            title={v === 'NOT COMPARED' ? (c?.reason || r.notes.join('\n') || 'the check could not be compared') : v === 'PASS' ? 'resonances and |Z| within the limits' : 'outside the limits: a warning finding'} />}
        <span style={{ color: 'var(--text)', flexShrink: 0, marginLeft: 2 }}>{head}</span>
        {r.validated[0] ? <span title={r.validated[1]} style={{ color: 'var(--ok)', flexShrink: 0, fontSize: 11 }}>validated</span>
          : <Tag text="UNVALIDATED" title={r.validated[1]} />}
        <span data-testid="fullwave-facts" className="mono" title={factsTitle} style={{ ...LINE, color: 'var(--muted)', fontSize: 11 }}>{facts}</span>
      </div>
      {(r.capped || !r.rung_down) && (
        <div data-nowrap style={{ ...ROW, height: 20, flex: '0 0 20px', fontSize: 11 }}>
          {r.capped && <span title="A run was stopped at its share of the time limit: the full-wave is trusted only above the f_lo its simulated time reached" style={{ color: 'var(--warn)', flexShrink: 0 }}>
            {`stopped at the time limit: valid above ${fmtEng(r.f_lo_hz, 'Hz')}`}</span>}
          {r.capped && !r.rung_down && <span style={{ color: '#6A717B' }}>·</span>}
          {!r.rung_down && <span title="A run's record ends less than 10 dB below its peak: it did not ring down" style={{ color: 'var(--warn)', flexShrink: 0 }}>not rung down</span>}
        </div>
      )}
      <SignoffLine text={note} warn={stale || !!so.notApplied} />
      <div style={{ opacity: stale ? 0.5 : 1 }}>
        {c && c.compared ? (
          <>
            <table aria-label="Full-wave comparison" style={{ width: '100%', borderCollapse: 'collapse', tableLayout: 'fixed' }}>
              <colgroup><col style={{ width: 92 }} /><col style={{ width: '25%' }} /><col style={{ width: '30%' }} /><col /></colgroup>
              <thead>
                <tr>
                  <Th label="Resonance" title="Resonances (peaks) of |Z| at the sign-off load, paired 2D with full-wave" />
                  <Th label="2D" unit="(MHz)" num title="The 2D plane model's resonance" />
                  <Th label="Full-wave" unit="(MHz)" num title="The full-wave check's resonance" />
                  <Th label="Shift" unit="(%)" num title={`Full-wave against 2D; the limit is ±${(c.peak_tol * 100).toFixed(0)} %`} />
                </tr>
              </thead>
              <tbody>
                {c.peaks.length === 0 && (
                  <tr>
                    <td colSpan={4} style={{ ...TD, color: 'var(--muted)' }} title="No resonance of either model lies in the band: the check compares |Z| off the peaks only">
                      No resonance in the band: |Z| compared alone</td>
                  </tr>
                )}
                {c.peaks.map(([a, b, rel], i) => {
                  const off = rel === null || Math.abs(rel) > c.peak_tol
                  const cells = [mhz(a), mhz(b), shift(rel)]
                  return (
                    <tr key={i}>
                      <td className="mono" style={TD} title={String(i + 1)}>{i + 1}</td>
                      {cells.map((t, k) => <td key={k} className="mono" style={{ ...NUM, ...(k === 2 && off ? { color: 'var(--warn)' } : {}) }} title={t}>{t}</td>)}
                    </tr>
                  )
                })}
                {(() => {
                  const t = `${c.max_db.toFixed(2)} dB at ${fmtEng(c.at_hz, 'Hz')}${c.worst ? ` · ${c.worst}` : ''}`
                  return (
                    <tr>
                      <td style={{ ...TD, color: 'var(--muted)' }} title="The largest |Z| difference off the peaks">Max |ΔZ|</td>
                      <td colSpan={3} className="mono" title={t} style={{ ...NUM, ...(c.max_db > c.db_tol ? { color: 'var(--warn)' } : {}) }}>{t}</td>
                    </tr>
                  )
                })()}
              </tbody>
            </table>
            {(() => {
              const t = `limits ${Number((c.peak_tol * 100).toPrecision(3))} % · ${Number(c.db_tol.toPrecision(3))} dB over ${fmtEng(c.band[0], 'Hz')} – ${fmtEng(c.band[1], 'Hz')}`
              return <div className="mono" data-nowrap title={t} style={{ ...LINE, padding: '0 10px', height: 20, lineHeight: '20px', fontSize: 10.5, color: 'var(--muted)' }}>{t}</div>
            })()}
          </>
        ) : (
          <div data-nowrap title={c?.reason || r.notes.join('\n')} style={{ ...LINE, padding: '0 10px', height: 22, lineHeight: '22px', color: 'var(--text-2)' }}>
            {`Not compared: ${c?.reason || r.notes[0] || 'the notes say why'}`}
          </div>
        )}
        {c && !c.passed && c.compared && c.causes.length > 0 && (
          <ol aria-label="Likely causes" style={{ listStyle: 'none', margin: 0, padding: '2px 10px 4px' }}>
            {c.causes.map((x, i) => {
              const t = `${i + 1}. ${x}`
              return <li key={i} data-nowrap title={t} style={{ ...LINE, height: 18, lineHeight: '18px', fontSize: 11, color: 'var(--text-2)' }}>{t}</li>
            })}
          </ol>
        )}
      </div>
      {r.notes.map((n, i) => <div key={i} data-nowrap title={n} style={{ ...LINE, padding: '0 10px', height: 18, lineHeight: '18px', fontSize: 11, color: 'var(--muted)' }}>{n}</div>)}
    </div>
  )
}
