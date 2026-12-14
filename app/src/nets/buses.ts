export interface Bus { name: string; nets: string[] }

const AUTO = /^(Net-\(|unconnected-\()/
const INDEXED = /^(.*?)(?:\[(\d+)\]|(\d+))$/
/** Voltage-rail notation (`+1V2`, `3V3`, `0V85`, `P3V3`) as the last path/underscore token. */
const VOLTAGE_TOKEN = /^[A-Z]?[+-]?\d+V\d+$/i
const isVoltageName = (n: string) => VOLTAGE_TOKEN.test(n.split(/[/_]/).pop() ?? '')
const PAIR_SUFFIXES: [string, string][] = [['_P', '_N'], ['P', 'N'], ['+', '-']]

/** Differential pairs (`_P/_N`, `P/N`, `+/-`) become `<stem>±`; indexed nets sharing a stem become `<stem>[lo..hi]`. */
export function groupBuses(nets: string[]): Bus[] {
  const names = nets.filter(n => !AUTO.test(n))
  const present = new Set(names)
  const used = new Set<string>()
  const out: { order: number; bus: Bus }[] = []

  names.forEach((n, order) => {
    if (used.has(n)) return
    for (const [pos, neg] of PAIR_SUFFIXES) {
      if (!n.endsWith(pos)) continue
      const stem = n.slice(0, -pos.length)
      const mate = stem + neg
      if (stem === '' || !present.has(mate) || used.has(mate)) continue
      used.add(n); used.add(mate)
      out.push({ order, bus: { name: `${stem}±`, nets: [n, mate] } })
      return
    }
  })

  const groups = new Map<string, { order: number; stem: string; members: { net: string; idx: number }[] }>()
  names.forEach((n, order) => {
    if (used.has(n)) return
    const m = INDEXED.exec(n)
    if (!m || m[1] === '' || isVoltageName(n)) return
    const key = `${m[2] !== undefined ? 'b' : 'p'}|${m[1]}`
    let g = groups.get(key)
    if (!g) { g = { order, stem: m[1], members: [] }; groups.set(key, g) }
    g.members.push({ net: n, idx: Number(m[2] ?? m[3]) })
  })
  for (const g of groups.values()) {
    if (g.members.length < 2) continue
    g.members.sort((a, b) => a.idx - b.idx)
    const lo = g.members[0].idx, hi = g.members[g.members.length - 1].idx
    out.push({ order: g.order, bus: { name: `${g.stem}[${lo}..${hi}]`, nets: g.members.map(x => x.net) } })
  }
  return out.sort((a, b) => a.order - b.order).map(x => x.bus)
}
