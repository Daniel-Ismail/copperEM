import type { Rail } from '../engine/types'

export type FieldKey = 'net' | 'voltage' | 'source' | 'returnSource' | 'sinks' | 'budget' | 'ripple' | 'load' | 'fmax' | 'temp' | 'port' | 'refNet'
export interface FieldHit { key: FieldKey; /** sink row, when the message names one */ sink?: number }

const BY_WORD: [RegExp, FieldKey][] = [
  [/^voltage\b/i, 'voltage'], [/^budget\b/i, 'budget'], [/^ripple\b/i, 'ripple'], [/^load[ _]step\b/i, 'load'],
  [/^f_?max\b/i, 'fmax'], [/^temp(erature)?\b/i, 'temp'],
]
const BY_KEY: Record<string, FieldKey> = {
  voltage: 'voltage', ripple_pct: 'ripple', budget_pct: 'budget', load_step_a: 'load', fmax_hz: 'fmax', temp_c: 'temp',
  ref_net: 'refNet', source: 'source', return_source: 'returnSource', sinks: 'sinks', port: 'port',
}

/**
 * The setup field an engine 1001 message is about, or null when it names none (it then shows above the Run buttons).
 * Messages come from engine/src/emsolver/{rpc.py, dc/run.py, dc/network.py, pdn/run.py, project.py}: they lead with
 * a keyword (`net 'X' ...`, `source U3 ...`, `sink U1 ...`, `port U1 ...`, `ref_net ...`) or with a ref designator
 * (`U9 not found on the board; ...`, `U1 has no pad on net ...`), which is matched against the rail's source, sinks and port.
 */
export function setupErrorField(message: string, rail: Rail | undefined): FieldHit | null {
  const m = message.trim()
  const net = m.match(/^net (['"])(.*?)\1/)
  if (net) return { key: net[2] === (rail?.ref_net ?? 'GND') && net[2] !== rail?.net ? 'refNet' : 'net' }
  if (/^ref_net\b/.test(m)) return { key: 'refNet' }
  if (/^return source\b/.test(m)) return { key: 'returnSource' }
  if (/^source\b/.test(m)) return { key: 'source' }
  const sink = m.match(/^sink (\S+)/)
  if (sink) return { key: 'sinks', sink: rail?.sinks.findIndex((s) => s.ref === sink[1]) }
  if (/^port\b/.test(m)) return { key: 'port' }
  if (/^every sink current\b/.test(m)) return { key: 'sinks' }
  for (const [re, key] of BY_WORD) if (re.test(m)) return { key }
  const ref = m.match(/^(\S+) (not found|has no pad)\b/)
  if (ref && rail) {
    if (ref[1] === rail.source.ref) return { key: 'source' }
    const i = rail.sinks.findIndex((s) => s.ref === ref[1])
    if (i >= 0) return { key: 'sinks', sink: i }
    if (ref[1] === rail.port?.ref) return { key: 'port' }
  }
  const quoted = m.match(/'(voltage|ripple_pct|budget_pct|load_step_a|fmax_hz|temp_c|ref_net|return_source|source|sinks|port)'/)
  return quoted ? { key: BY_KEY[quoted[1]] } : null
}
