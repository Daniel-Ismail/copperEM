import type { Rail } from '../engine/types'
import type { FieldKey } from './setupErrors'

// The fields of one rail: how each is read, checked and written. Analysis setup and KiCad's small window share them.

export const POSITIVE = 'must be a positive number'
// Engine defaults for a rail that does not give them (engine/src/emsolver/project.py rail_spec_from_dict).
export const DEFAULT = { ripple_pct: 3, budget_pct: 3, fmax_hz: 100e6, temp_c: 20 }

const num = (t: string): number | null => (t.trim() === '' ? null : Number(t.trim()))
export const positive = (t: string): number | null => { const v = num(t); return v !== null && Number.isFinite(v) && v > 0 ? v : null }
export const finite = (t: string): number | null => { const v = num(t); return v !== null && Number.isFinite(v) ? v : null }
export const str = (v: number) => String(Number(v.toPrecision(6)))

export interface Spec {
  key: FieldKey
  label: string
  aria: string
  unit?: string
  read: (r: Rail) => string
  check: (t: string) => string | null
  write: (t: string) => Partial<Rail>
}
export const total = (r: Rail) => r.sinks.reduce((s, k) => s + (Number.isFinite(k.current_a) ? k.current_a : 0), 0)
const numField = (key: FieldKey, label: string, aria: string, unit: string, read: (r: Rail) => number, patch: (v: number) => Partial<Rail>, ok = positive): Spec => ({
  key, label, aria, unit, read: (r) => str(read(r)), check: (t) => (ok(t) === null ? (ok === finite ? 'must be a number' : POSITIVE) : null), write: (t) => patch(ok(t)!),
})
const refField = (key: FieldKey, label: string, aria: string, read: (r: Rail) => string, patch: (t: string) => Partial<Rail>): Spec => ({
  key, label, aria, read, check: (t) => (t.trim() === '' ? 'required' : null), write: (t) => patch(t.trim()),
})

export const SPECS: Spec[] = [
  numField('voltage', 'Voltage', 'Voltage', 'V', (r) => r.voltage, (voltage) => ({ voltage })),
  // another source has another return: one given for the old source must not stay behind
  refField('source', 'Source', 'Source ref', (r) => r.source.ref, (ref) => ({ source: { ref }, return_source: undefined })),
  { key: 'returnSource', label: 'Return source', aria: 'Return source ref', read: (r) => r.return_source?.ref ?? '', check: () => null,
    write: (t) => ({ return_source: t.trim() ? { ref: t.trim() } : undefined }) },
  numField('budget', 'Budget', 'Budget %', '%', (r) => r.budget_pct ?? DEFAULT.budget_pct, (budget_pct) => ({ budget_pct })),
  numField('ripple', 'Ripple', 'Ripple %', '%', (r) => r.ripple_pct ?? DEFAULT.ripple_pct, (ripple_pct) => ({ ripple_pct })),
  numField('load', 'Load step', 'Load step A', 'A', (r) => r.load_step_a ?? 0.5 * total(r), (load_step_a) => ({ load_step_a })),
  { ...numField('fmax', 'f_max', 'f_max MHz', 'MHz', (r) => (r.fmax_hz ?? DEFAULT.fmax_hz) / 1e6, (mhz) => ({ fmax_hz: mhz * 1e6 })),
    write: (t) => ({ fmax_hz: positive(t)! * 1e6 }) },
  numField('temp', 'Temp', 'Temperature °C', '°C', (r) => r.temp_c ?? DEFAULT.temp_c, (temp_c) => ({ temp_c }), finite),
  refField('port', 'Port', 'Port ref', (r) => r.port?.ref ?? r.sinks[0]?.ref ?? '', (ref) => ({ port: { ref } })),
  refField('refNet', 'Return net', 'Return net', (r) => r.ref_net ?? 'GND', (ref_net) => ({ ref_net })),
]
/** What an empty field expects, by example. */
export const PLACEHOLDER: Partial<Record<FieldKey, string>> = { voltage: 'e.g. 3.3', source: 'e.g. J1 or L1', returnSource: 'the source', load: 'e.g. 0.5', port: 'e.g. U1' }
export const SPEC = Object.fromEntries(SPECS.map((s) => [s.key, s])) as Record<string, Spec>
