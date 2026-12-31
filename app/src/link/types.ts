// Wire types of the link process (`emsolver link`, docs/rpc.md "Link process"). The webview never sees the KiCad token:
// `link.connect` takes the socket only; the token goes from Rust to the link's environment.

export interface LinkBoard { name: string; path: string | null; project_dir: string | null }
export interface LinkConnect { kicad_version: string; api_version: string; board: LinkBoard | null }
export type LinkWireState = 'off' | 'linked' | 'lost'
export interface LinkStatus { state: LinkWireState; kicad_version?: string; board?: LinkBoard | null; unsupported: string[] }
export interface LinkStateNote { state: LinkWireState; kicad_version?: string; board?: LinkBoard | null; reason?: string }

export type SelectionKind = 'footprint' | 'pad' | 'track' | 'arc' | 'via' | 'zone' | 'other'
export interface SelectionItem { kind: SelectionKind; uuid: string; net: string; ref: string; layer: string }
export interface LinkSelectionNote { items: SelectionItem[] }

export interface SelectRequest { uuids?: string[]; zones?: { net: string; layer: string }[]; nets?: string[]; zoom?: boolean }
export interface LinkSnapshot { path: string; sha256: string; bytes: number; ms: number }
export interface LinkStackupLayer {
  name: string; type: 'copper' | 'dielectric' | 'other'; thickness_mm: number
  parts: { thickness_mm: number; epsilon_r: number; loss_tangent: number }[]
}
export interface Marker { label: string; at_mm: [number, number]; r_mm?: number }

/** A map for KiCad: `values` is base64 float32 (ny, nx), coloured from 0 to `top`, `sha256` the board it was solved on. */
export interface KicadMap {
  x0_mm: number; y0_mm: number; h_mm: number; nx: number; ny: number; values: string; top: number; sha256: string
  rings_mm: [number, number][]
  outlines_mm?: [number, number][][]
  zoom?: boolean
}

export interface LinkMethods {
  'link.connect': { params: { socket: string }; result: LinkConnect }
  'link.status': { params: Record<string, never>; result: LinkStatus }
  'link.select': { params: SelectRequest; result: { selected: number } }
  'link.clear_selection': { params: Record<string, never>; result: { selected: number } }
  'link.disconnect': { params: Record<string, never>; result: Record<string, never> }
  'link.snapshot': { params: { dir: string }; result: LinkSnapshot }
  'link.board_hash': { params: Record<string, never>; result: { sha256: string; ms: number; fresh: boolean } }
  'link.refill': { params: Record<string, never>; result: { ms: number } }
  'link.netclasses': { params: Record<string, never>; result: { classes: Record<string, string> } }
  'link.stackup': { params: Record<string, never>; result: { layers: LinkStackupLayer[] } }
  'link.markers.place': { params: { markers: Marker[] }; result: { placed: number } }
  'link.markers.clear': { params: Record<string, never>; result: { removed: number } }
  'link.map.show': { params: KicadMap; result: { shown: boolean } }
  'link.map.clear': { params: Record<string, never>; result: { removed: number } }
}

export type LinkState = 'off' | 'connecting' | 'linked' | 'other-board' | 'lost' | 'unsupported'
export interface LinkSlice {
  state: LinkState
  kicadVersion?: string
  /** KiCad's open board (name `""` and path `null` for one never saved). */
  board?: { name: string; path: string | null }
  unsupported: string[]
  error?: string
}
