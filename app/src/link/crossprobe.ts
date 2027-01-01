// Cross-probing between the app's selection and KiCad's (docs/rpc.md `link.select`, `link.selection`). Pure mapping:
// the store owns the timing (debounce, echo, toggle).
import type { Footprint, LayerGeometry } from '../engine/types'
import type { Selection } from '../store/store'
import type { SelectionItem } from './types'

/** uuid -> app id maps of one geometry load. Build once per load (`indexFor` caches on the inputs). */
export interface GeometryIndex {
  /** footprint uuid -> part ref, and the reverse (parts without a uuid are absent) */
  partByUuid: Map<string, string>
  uuidByPart: Map<string, string>
  /** via uuid -> via id (position in the first layer that lists vias, as the board view numbers them), and the reverse */
  viaByUuid: Map<string, string>
  uuidByVia: Map<string, string>
  /** via id -> its net */
  netByVia: Map<string, string>
  /** `net\0layer` of every teardrop: a zone in KiCad, but no pour */
  teardrops: Set<string>
  /** pad, track and arc uuid -> net */
  netByUuid: Map<string, string>
  /** `net\0layer` -> zone ids `<layer>#<index>`, and zone id -> {net, layer} */
  zonesByNetLayer: Map<string, string[]>
  zoneById: Map<string, { net: string; layer: string }>
}

export interface KicadRequest { uuids: string[]; zones: { net: string; layer: string }[]; nets: string[] }

export function buildIndex(geometry: Record<string, LayerGeometry>, footprints: Footprint[]): GeometryIndex {
  const idx: GeometryIndex = {
    partByUuid: new Map(), uuidByPart: new Map(), viaByUuid: new Map(), uuidByVia: new Map(), netByVia: new Map(),
    netByUuid: new Map(), zonesByNetLayer: new Map(), zoneById: new Map(), teardrops: new Set(),
  }
  for (const f of footprints) if (f.uuid) { idx.partByUuid.set(f.uuid, f.ref); idx.uuidByPart.set(f.ref, f.uuid) }
  let viasDone = false
  for (const [layer, g] of Object.entries(geometry)) {
    for (const p of g.pads) if (p.uuid) idx.netByUuid.set(p.uuid, p.net)
    for (const t of g.tracks) if (t.uuid) idx.netByUuid.set(t.uuid, t.net)
    for (const a of g.arcs) if (a.uuid) idx.netByUuid.set(a.uuid, a.net)
    if (!viasDone && g.vias.length) {
      viasDone = true
      g.vias.forEach((v, i) => { if (v.uuid) { idx.viaByUuid.set(v.uuid, String(i)); idx.uuidByVia.set(String(i), v.uuid); idx.netByVia.set(String(i), v.net) } })
    }
    for (const z of g.teardrops ?? []) idx.teardrops.add(`${z.net}\0${layer}`)
    g.zones.forEach((z, i) => {
      const id = `${layer}#${i}`, key = `${z.net}\0${layer}`
      idx.zoneById.set(id, { net: z.net, layer })
      idx.zonesByNetLayer.set(key, [...(idx.zonesByNetLayer.get(key) ?? []), id])
    })
  }
  return idx
}

let cached: { geometry: Record<string, LayerGeometry>; footprints: Footprint[]; idx: GeometryIndex } | null = null
/** The index of this geometry load, rebuilt only when the geometry or the footprint list object changes. */
export function indexFor(geometry: Record<string, LayerGeometry>, footprints: Footprint[]): GeometryIndex {
  if (!cached || cached.geometry !== geometry || cached.footprints !== footprints) cached = { geometry, footprints, idx: buildIndex(geometry, footprints) }
  return cached.idx
}

/** The `link.select` content for an app selection: parts and vias as uuids, zones as (net, layer), nets as nets (except the net of a selected via). Unmapped items are dropped. */
export function toKicad(sel: Selection, idx: GeometryIndex): KicadRequest {
  const uuids: string[] = []
  // a via click selects the via and its net: KiCad gets just the via, or it would select and frame the whole net
  const viaNets = new Set<string>()
  for (const v of sel.vias) { const n = idx.netByVia.get(v); if (n !== undefined) viaNets.add(n) }
  for (const p of sel.parts) { const u = idx.uuidByPart.get(p); if (u) uuids.push(u) }
  for (const v of sel.vias) { const u = idx.uuidByVia.get(v); if (u) uuids.push(u) }
  const seen = new Set<string>(), zones: { net: string; layer: string }[] = []
  for (const id of sel.zones) {
    const z = idx.zoneById.get(id)
    if (!z || !z.net || seen.has(`${z.net}\0${z.layer}`)) continue
    seen.add(`${z.net}\0${z.layer}`); zones.push({ net: z.net, layer: z.layer })
  }
  return { uuids: [...new Set(uuids)], zones, nets: viaNets.size ? sel.nets.filter(n => !viaNets.has(n)) : [...sel.nets] }
}

/** The app selection for KiCad's items; unknown uuids are dropped. `isolate` is a view setting and comes back false. */
export function fromKicad(items: SelectionItem[], idx: GeometryIndex): Selection {
  const nets = new Set<string>(), parts = new Set<string>(), zones = new Set<string>(), vias = new Set<string>()
  for (const it of items) {
    if (it.kind === 'footprint') { const r = idx.partByUuid.get(it.uuid); if (r !== undefined) parts.add(r) }
    else if (it.kind === 'pad' || it.kind === 'track' || it.kind === 'arc') { const n = idx.netByUuid.get(it.uuid); if (n) nets.add(n) }
    else if (it.kind === 'via') { const v = idx.viaByUuid.get(it.uuid); if (v !== undefined) vias.add(v) }
    else if (it.kind === 'zone') for (const id of idx.zonesByNetLayer.get(`${it.net}\0${it.layer}`) ?? []) zones.add(id)
    // a teardrop is no pour: it stands for its net
    if (it.kind === 'zone' && it.net && !idx.zonesByNetLayer.has(`${it.net}\0${it.layer}`) && idx.teardrops.has(`${it.net}\0${it.layer}`)) nets.add(it.net)
  }
  return { nets: [...nets], parts: [...parts], zones: [...zones], vias: [...vias], isolate: false }
}

const sameSet = (a: string[], b: string[]) => a.length === b.length && new Set([...a, ...b]).size === new Set(a).size
/** Equal as sets of nets, parts, zones and vias; order and `isolate` ignored. */
export function sameSelection(a: Selection, b: Selection): boolean {
  return sameSet(a.nets, b.nets) && sameSet(a.parts, b.parts) && sameSet(a.zones, b.zones) && sameSet(a.vias, b.vias)
}
export const emptySelection = (s: Selection) => s.nets.length + s.parts.length + s.zones.length + s.vias.length === 0
export const emptyRequest = (r: KicadRequest) => r.uuids.length + r.zones.length + r.nets.length === 0
