import { useEffect, useId, useRef, useState } from 'react'
import type { KicadPlatform } from '../platform/platform'

const DONE = 'Restart KiCad, then press Open in CopperEM on the PCB Editor toolbar. In KiCad, Preferences > Plugins > Enable KiCad API must be on.'
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** Tools > Install KiCad plugin…: the folders the add-on goes to (installed ones marked), and the Install button. */
export function KicadPluginDialog({ kicad, onClose, onChanged }: { kicad: KicadPlatform; onClose: () => void; onChanged?: () => void }) {
  const [status, setStatus] = useState<{ installed: string[]; targets: string[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const titleId = useId()
  const close = useRef<HTMLButtonElement>(null)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const read = () => kicad.pluginStatus().then(
    (s) => { if (alive.current) setStatus(s) },
    (e) => { if (alive.current) setError(errText(e)) })
  useEffect(() => { void read() }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { close.current?.focus() }, [])

  const install = async () => {
    setBusy(true); setError(null); setDone(false)
    try {
      await kicad.installPlugin()
      if (!alive.current) return
      setDone(true)
      await read()
    } catch (e) { if (alive.current) setError(errText(e)) } finally {
      if (alive.current) setBusy(false)
      onChanged?.() // whatever the outcome (also after the dialog is closed): the plugin status is read again
    }
  }
  const finish = () => { onClose(); onChanged?.() }
  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 2000, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(8,9,11,.55)' }}
      onPointerDown={(e) => { if (e.target === e.currentTarget) finish() }}>
      <div role="dialog" aria-modal="true" aria-labelledby={titleId} onKeyDown={(e) => { if (e.key === 'Escape') finish() }}
        style={{ width: 560, maxWidth: 'calc(100vw - 40px)', background: 'var(--panel)', border: '1px solid var(--line)', borderRadius: 4, boxShadow: '0 12px 32px rgba(0,0,0,.5)' }}>
        <div id={titleId} className="ph" style={{ height: 30 }}>Install KiCad plugin</div>
        <div style={{ padding: '10px 14px', fontSize: 12, lineHeight: 1.5, color: 'var(--text)' }}>
          <div style={{ color: 'var(--muted)', marginBottom: 6 }}>The add-on goes into these KiCad plugin folders:</div>
          {status === null && !error && <div style={{ color: 'var(--muted)' }}>Looking for KiCad folders…</div>}
          {status?.targets.length === 0 && <div style={{ color: 'var(--muted)' }}>No KiCad plugin folder was found.</div>}
          {status?.targets.map((t) => (
            <div key={t} style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
              <span className="mono" style={{ overflowWrap: 'anywhere', flex: '1 1 auto' }}>{t}</span>
              {status.installed.includes(t) && <span style={{ color: '#7EC88A', fontWeight: 600, flex: '0 0 auto' }}>installed</span>}
            </div>
          ))}
          {error && <div role="alert" style={{ marginTop: 8, color: 'var(--fail-text)', overflowWrap: 'anywhere' }}>{error}</div>}
          {done && <div style={{ marginTop: 8 }}>{DONE}</div>}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '6px 14px 12px' }}>
          <button type="button" className="btn" disabled={busy || status === null || status.targets.length === 0} onClick={() => void install()}
            style={{ background: '#1F4D7A', borderColor: '#2F6FAE', color: '#EAF4FF', fontWeight: 600 }}>{busy ? 'Installing…' : 'Install'}</button>
          <button ref={close} type="button" className="btn" onClick={finish}>Close</button>
        </div>
      </div>
    </div>
  )
}
