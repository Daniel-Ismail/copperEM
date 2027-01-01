import { useEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { Tag } from '../board/overlays/Tag'
import type { TreeCheck } from '../engine/types'
import { eng } from '../format'
import { currentFindings } from '../link/kicadItems'
import { dcTags, isStale } from '../nets/status'
import { draftOf, idleParts, partGaps, rowsOf, short, shortNets, TYPES } from '../panels/powerTree'
import { useApp, useAppStore } from '../store/context'
import { treeDc, treeFindings } from '../store/store'
import { ALL } from '../store/compare'
import { Changes, Fixes } from './KicadFixes'
import { FindingRows, MapPicker } from './KicadMap'

const body = { padding: '10px 14px', borderBottom: '1px solid var(--line)', whiteSpace: 'normal' } as const
const help = { color: 'var(--muted)', fontSize: 11, lineHeight: '15px', whiteSpace: 'normal' } as const
const cut = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } as const
const primary = { background: '#1F5E96', borderColor: '#2C77B8', color: '#EAF4FF' } as const
const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** What is on the power tree and what it still needs. It is edited in its own window, which has the room. */
export function TreeSetupPage({ busy, onBlocked }: { busy: boolean; onBlocked: (why: string | null) => void }) {
  const store = useAppStore()
  const { tree, rails, boardId, overrides } = useApp(useShallow((s) => ({ tree: s.project?.tree, rails: s.project?.rails, boardId: s.project?.board.board_id, overrides: s.project?.overrides })))
  const [check, setCheck] = useState<TreeCheck | null>(null)
  useEffect(() => {
    if (busy || !tree || !rails) return
    let gone = false
    store.getState().checkTree(tree, rails).then((c) => { if (!gone) setCheck(c) },
      (e: unknown) => { if (!gone) setCheck({ error: msg(e), missing: [], idle: [], open: [], fingerprints: {}, changed: [] }) })
    return () => { gone = true }
  }, [store, tree, rails, boardId, overrides, busy])
  const why = !tree ? null : check?.error ?? (check?.missing.length ? `Still to be entered: ${shortNets(check.missing[0])}${check.missing.length > 1 ? ` and ${check.missing.length - 1} more` : ''}` : null)
  const report = useRef(onBlocked)
  report.current = onBlocked
  useEffect(() => { report.current(why) }, [why])
  useEffect(() => () => report.current(null), [])
  const draft = useMemo(() => (tree && rails ? draftOf(tree, rails) : null), [tree, rails])

  if (!draft) {
    return (
      <section aria-label="Power tree" style={{ ...body, border: 0, padding: 14 }}>
        <div style={{ fontWeight: 600, marginBottom: 4 }}>Check every rail together</div>
        <div style={{ ...help, marginBottom: 10 }}>Rails that share a ground lift each other’s ground voltage. A rail checked alone does not see that. CopperEM reads the converters from your board; you check them and enter their efficiency.</div>
        <button type="button" className="btn" disabled={busy} style={{ ...primary, height: 30 }} onClick={() => store.getState().setTreeOpen(true)}>Set up power tree</button>
      </section>
    )
  }
  const idle = idleParts(draft), changed = new Set(check?.changed.map((c) => `${c.ref}|${c.net}`))
  const todo = draft.parts.filter((p) => !idle.has(p.id) && (!p.confirmed || changed.has(`${p.ref}|${p.to}`))).length
  const open = check?.open.length ?? 0
  const loads = Object.values(draft.loads).flat().length
  return (
    <>
      <section aria-label="Power tree" style={body}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ ...cut, flex: '1 1 0' }}>{`${draft.supply.ref} · ${short(draft.supply.net)}${draft.supply.voltage ? ` · ${draft.supply.voltage} V` : ''}`}</span>
          <button type="button" className="btn" disabled={busy} style={why || todo || open ? primary : undefined} onClick={() => store.getState().setTreeOpen(true)}>Edit power tree…</button>
        </div>
        <div style={{ ...help, marginTop: 6 }}>{`${draft.parts.length} converters and series parts, ${loads} loads, one ground (${short(draft.ground)}).`}</div>
        {(todo > 0 || open > 0) && (
          <div role="status" aria-label="Open points" style={{ ...help, color: 'var(--warn)', marginTop: 4 }}>
            {[todo ? `${todo} part${todo === 1 ? '' : 's'} to confirm` : '', open ? `${open} part${open === 1 ? '' : 's'} on this ground without a current` : ''].filter(Boolean).join(', ')}. The result is not signed off until these are done.
          </div>
        )}
      </section>
      <ul aria-label="Parts of the power tree" style={{ listStyle: 'none', margin: 0, padding: '6px 0' }}>
        {rowsOf(draft).map(({ part: p, depth }) => {
          const gaps = partGaps(p), off = idle.has(p.id), was = changed.has(`${p.ref}|${p.to}`)
          const state = off ? 'no load' : gaps.length ? `enter ${gaps[0]}` : was ? 'changed on the board' : p.confirmed ? '' : 'to confirm'
          return (
            <li key={p.id} style={{ display: 'flex', gap: 8, alignItems: 'center', height: 22, padding: `0 14px 0 ${14 + Math.min(depth - 1, 6) * 12}px`, color: off ? 'var(--muted)' : 'var(--text)' }}>
              <span className="mono" style={{ flex: '0 0 auto' }}>{p.ref}</span>
              <span style={{ ...cut, flex: '1 1 0', minWidth: 0, color: 'var(--text-2)' }} title={p.to}>{`${TYPES.find((t) => t.value === p.type)?.label} to ${short(p.to)}`}</span>
              <span style={{ flex: '0 0 auto', fontSize: 11, color: off ? 'var(--muted)' : 'var(--warn)' }}>{state}</span>
            </li>
          )
        })}
      </ul>
    </>
  )
}

/** Every rail of the tree at its worst load combination, and what is over a current limit anywhere on it. */
export function TreeResultPage({ busy, linked }: { busy: boolean; linked: boolean }) {
  const store = useAppStore()
  const s = useApp(useShallow((a) => ({ run: a.treeRun, dc: treeDc(a), rails: a.project?.rails, note: a.kicadMap.note, geometry: a.geometry, all: a.railResults, active: a.dc })))
  const findings = useMemo(() => treeFindings(store.getState()), [store, s.run, s.all, s.active])
  const r = s.run.result
  if (!r || s.dc?.forGeometry !== s.geometry) {
    return <div style={{ ...body, ...help, border: 0, ...(s.run.error && !busy ? { color: 'var(--fail-text)' } : {}) }}>{busy ? s.run.progress ? `Step ${s.run.progress.step} of ${s.run.progress.steps}: ${s.run.progress.text}` : 'The result appears here.' : s.run.error ?? 'Not run yet. Press Run: every rail is solved together on one ground.'}</div>
  }
  const stale = s.run.stale || isStale(s.dc)
  const rows = Object.entries(r.rails).map(([net, x]) => ({ net, x, w: x.loads.reduce((a, b) => (b.total_v > a.total_v ? b : a), x.loads[0]) }))
    .sort((a, b) => Number(a.x.passed) - Number(b.x.passed) || (b.w?.total_v ?? 0) / b.x.budget_v - (a.w?.total_v ?? 0) / a.x.budget_v)
  const bad = rows.filter(({ x }) => !x.passed).length
  const held = r.warnings.filter((w) => w.severity === 'unvalidated')
  const live = !!s.dc!.live, over = currentFindings(findings), ignored = r.tree.ignored.length
  const tone = !stale && bad ? 'var(--fail-text)' : stale || live || ignored || held.length || over.length ? 'var(--warn)' : 'var(--ok)'
  const why = [live ? 'solved live from KiCad (board not saved)' : '', ignored ? `${ignored} ignored part${ignored === 1 ? '' : 's'}, whose current is missing` : '',
    held.length ? `${held.length} open point${held.length === 1 ? '' : 's'}` : ''].filter(Boolean)
  const others = findings.filter((f) => f.severity === 'fail' && f.rule !== 'DC-DROP')
  return (
    <>
      <section aria-label="Result" style={{ ...body, borderLeft: `3px solid ${tone}` }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ fontSize: 16, fontWeight: 700, color: tone }}>{stale ? 'Out of date' : bad ? `${bad} of ${rows.length} rails over budget` : `All ${rows.length} rails within budget`}</span>
          <span style={{ marginLeft: 'auto', whiteSpace: 'nowrap' }}>{dcTags(s.dc!).map((t) => <Tag key={t} text={t} />)}</span>
        </div>
        <div style={help}>{stale ? 'The board or the setup changed since this run. Run again.' : 'DC only, at the worst load combination of each rail. Choose one rail for its impedance.'}</div>
        {!stale && why.length > 0 && <div style={{ ...help, color: 'var(--warn)', marginTop: 4 }}>{`Not signed off: ${why.join('; ')}.`}</div>}
        {!stale && over.length > 0 && <div style={{ ...help, color: 'var(--warn)', marginTop: 4 }}>{`${over.length} place${over.length === 1 ? '' : 's'} over the IPC-2221 current limit: see the findings.`}</div>}
        {!stale && held.length > 0 && <details style={{ ...help, color: 'var(--warn)', marginTop: 4 }}><summary style={{ cursor: 'pointer' }}>Open points</summary>{held.map((w) => <div key={w.text} style={{ marginTop: 3 }}>{shortNets(w.text)}</div>)}</details>}
      </section>
      <section aria-label="Rails" style={{ borderBottom: '1px solid var(--line)', opacity: stale ? 0.6 : 1 }}>
        {rows.map(({ net, x, w }) => {
          const part = w ? w.total_v / x.budget_v : 0, c = x.passed ? 'var(--ok)' : 'var(--fail-text)'
          return (
            <button key={net} type="button" title={`${net}: open this rail`} onClick={() => {
              store.getState().setKicadWhole(false)
              store.getState().setActiveRail(s.rails!.findIndex((q) => q.net === net))
            }} style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', gap: '1px 8px', width: '100%', padding: '6px 14px', border: 0, borderTop: '1px solid var(--line-soft)', background: 'transparent', textAlign: 'left', cursor: 'pointer', color: 'var(--text)' }}>
              <span style={cut}>{short(net)}{w && <span style={{ color: 'var(--muted)' }}>{` · ${w.ref}`}</span>}</span>
              <span className="mono" style={{ color: c }}>{w ? `${eng(w.total_v, 'V')} of ${eng(x.budget_v, 'V')}` : '—'}</span>
              <span style={{ gridColumn: '1 / -1', height: 3, borderRadius: 2, background: 'var(--line)' }}><span style={{ display: 'block', height: 3, borderRadius: 2, width: `${Math.min(100, 100 * part)}%`, background: c }} /></span>
              {w && <span className="mono" style={{ gridColumn: '1 / -1', color: 'var(--muted)', fontSize: 10.5 }}>{`copper ${eng(w.copper_v, 'V')}${w.links_v ? ` · series ${eng(w.links_v, 'V')}` : ''} · ground ${eng(w.ground_v, 'V')}`}</span>}
              {x.problems.map((t) => <span key={t} style={{ ...help, gridColumn: '1 / -1', color: 'var(--fail-text)' }}>{t}</span>)}
            </button>
          )
        })}
      </section>
      <MapPicker busy={busy} linked={linked} stale={stale} whole />
      {s.note && <div role="alert" style={{ ...body, color: 'var(--warn)' }}>{s.note}</div>}
      <Changes of={ALL} stale={stale} />
      <FindingRows findings={[...others, ...over]} linked={linked} />
      {over.length > 0 && <Fixes busy={busy} linked={linked} />}
    </>
  )
}
