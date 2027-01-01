import { FakeClient } from './fakeClient'
import { createAppStore, PLANE_Z } from './store'
import { FakeLink } from '../link/fakeLink'
import { decodeF32 } from '../engine/decode'
import type { Platform } from '../platform/platform'
import type { Rail } from '../engine/types'

// The small window beside KiCad's layout: the hand-off, Run, the map on the layout and when it goes.
const rail: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const LAYERS = ['F.Cu', 'In1.Cu', 'B.Cu']
const board = { board_id: 'b1', layers: LAYERS, nets: ['GND', 'VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] }
const SOCK = 'ipc:///tmp/kicad/api.sock', SHA = 'a'.repeat(64)
const live = { ...board, board_id: 'live-a', live: true, sha256: SHA }
const b64 = (a: number[]) => btoa(String.fromCharCode(...new Uint8Array(new Float32Array(a).buffer)))
const X = NaN
const dc = {
  converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.004, band_v: [0.03, 0.04], budget_v: 0.03, passed: true, load_drops: {}, pad_drops: {},
  grid: { x0_mm: 3, y0_mm: 4, h_mm: 1, nx: 2, ny: 2, layers: LAYERS }, drop_mv: [b64([X, X, X, 1]), b64([X, 2, 3, 4]), b64([X, X, X, X])],
  j_a_per_mm: LAYERS.map(() => b64([0, 0, 0, 0])), warnings: [], via_current_max_a: 0, vias: [],
  findings: [
    { id: 'a', severity: 'fail', layer: 'In1.Cu', at_mm: [3.5, 4.5] }, { id: 'b', severity: 'fail', layer: 'F.Cu', at_mm: [1, 1] },
    { id: 'c', severity: 'info', layer: null, at_mm: [2, 2] }, { id: 'd', severity: 'warn', layer: null, at_mm: null },
  ],
}
const pdn = { f: [1], z: [1], z_lo: [1], z_hi: [1], z_target: 1, f_max: 1, markers: { M1: null, M2: [1, 1], M3: null }, unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [] }

let client: FakeClient, link: FakeLink, s: ReturnType<typeof createAppStore>
const flush = () => new Promise((r) => setTimeout(r, 5))
const maps = () => link.sent.filter((m) => m.method === 'link.map.show').map((m) => m.params)
const calls = (m: string) => client.calls.filter((c: any) => c.method === m).map((c: any) => c.params)

beforeEach(() => {
  client = new FakeClient(); link = new FakeLink()
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('project.save', (p: any) => ({ path: p.path, sha256: 'x' }))
  client.on('board.open', (p: any) => (p.live ? live : board))
  client.on('board.geometry', (p: any) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  client.on('nets.classify', () => [])
  client.on('dc.run', (_p: any, n: number) => ({ job_id: `j${n}` }))
  client.on('dc.result', dc)
  client.onPdn(pdn)
  client.on('board.close', { closed: true })
  client.on('board.compare_stackup', { same: true, differences: [] })
  link.on('link.snapshot', { path: '/tmp/snap/a.kicad_pcb.zst', sha256: SHA, bytes: 1, ms: 1 })
  link.on('link.board_hash', { sha256: SHA, ms: 1, fresh: true })
  link.on('link.netclasses', { classes: {} })
  link.on('link.stackup', { layers: [] })
  link.on('link.select', { selected: 1 })
  link.on('link.map.show', { shown: true })
  link.on('link.map.clear', { removed: 1 })
  const p: Platform = {
    openFileDialog: async () => null, saveFileDialog: async () => { throw new Error('no dialog in the small window') }, watchFile: async () => () => {}, printReport: async () => {},
    kicad: {
      startLink: async () => link, stopLink: async () => {}, onHandoff: () => () => {}, pluginStatus: async () => ({ installed: [], targets: [] }),
      installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }), snapshotDir: async () => '/tmp/snap',
    },
  }
  s = createAppStore(client.asClient(), p)
  s.getState().setCloseGuard(async () => true)
  s.getState().setKicadPanel(true)
})
const press = async () => { await s.getState().handoff(SOCK); await flush() }

test('the button opens the rails kept beside the board, and removes a map left behind', async () => {
  await press()
  expect(calls('project.open')[0]).toEqual({ path: '/p/demo.project.toml' })
  expect(s.getState().project?.rails[0].net).toBe('VDD')
  expect(link.count('link.map.clear')).toBe(1)
})

test('rails kept for another board are not used', async () => {
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/other.kicad_pcb', board, rails: [rail], overrides: {} })
  await press()
  expect(s.getState().project?.boardPath).toBe('/p/demo.kicad_pcb')
  expect(s.getState().project?.path).toBeUndefined()
})

test('Run solves the live board and draws the layer with the most copper, with its findings', async () => {
  await press()
  await s.getState().runInKicad()
  const [m] = maps()
  expect(m).toMatchObject({ x0_mm: 3, y0_mm: 4, h_mm: 1, nx: 2, ny: 2, top: 4, sha256: SHA, rings_mm: [[3.5, 4.5], [1, 1]] })
  expect([...decodeF32(m.values, 4)]).toEqual([X, 2, 3, 4])
  expect(s.getState().kicadMap).toEqual({ layer: 'In1.Cu', note: null, top: 0.004 })
  await s.getState().showKicadMap('F.Cu')
  expect(maps()[1]).toMatchObject({ top: 4, rings_mm: [[3.5, 4.5], [1, 1]] }) // one scale for every layer
})

test('the first Run keeps the rails beside the board and never writes over a file it did not open', async () => {
  client.on('project.open', () => { throw Object.assign(new Error('No such file'), { code: 1002 }) })
  await press()
  s.getState().updateRail(0, rail)
  await s.getState().runInKicad()
  expect(calls('project.save')[0]).toMatchObject({ path: '/p/demo.project.toml', board: '/p/demo.kicad_pcb', create: true })
  expect(s.getState().project).toMatchObject({ path: '/p/demo.project.toml', dirty: false })
})

test('a board edited while it was solved gets no map, and its result is stale', async () => {
  link.on('link.map.show', { shown: false })
  await press()
  await s.getState().runInKicad()
  expect(s.getState().kicadMap.layer).toBeNull()
  expect(s.getState().kicadMap.note).toMatch(/Run again/)
  expect(s.getState().dc.live?.stale).toBe(true)
})

test('a map goes when its rail is edited, and a stale result draws none', async () => {
  await press()
  await s.getState().runInKicad()
  const before = link.count('link.map.clear')
  s.getState().updateRail(0, { voltage: 1 })
  await flush()
  expect(link.count('link.map.clear')).toBe(before + 1)
  expect(s.getState().kicadMap.layer).toBeNull()
  await s.getState().showKicadMap('F.Cu')
  expect(maps()).toHaveLength(1)
})

test('a map that could not be removed is still said to be there', async () => {
  await press()
  await s.getState().runInKicad()
  link.fail('link.map.clear', 2006, 'KiCad busy')
  await s.getState().clearKicadMap()
  expect(s.getState().kicadMap).toMatchObject({ layer: 'In1.Cu', note: 'The map is still in KiCad: KiCad busy' })
})

test('the impedance map is drawn at the worst frequency, then follows the cursor, and goes when the board changes', async () => {
  client.onPdn({ ...pdn, f: [1, 10, 100], z: [1, 5, 9], z_lo: [], z_hi: [], f_max: 50 })
  client.on('pdn.planemap', (p: any) => ({ f_hz: p.f_hz, x0_mm: 1, y0_mm: 2, h_mm: 1, nx: 2, ny: 1, z_ohm: b64([0.25, X]), port_mm: [1.5, 2.5], z_port_ohm: 0.2 }))
  await press()
  await s.getState().runInKicad()
  await s.getState().showKicadMap(PLANE_Z)
  expect(maps()[1]).toMatchObject({ x0_mm: 1, top: 0.25, sha256: SHA, rings_mm: [[1.5, 2.5]] })
  expect(s.getState().kicadMap).toEqual({ layer: PLANE_Z, note: null, top: 0.25, f_hz: 10 }) // not 100: above f_max
  s.getState().setCursorF(3); s.getState().setCursorF(4)
  await new Promise((r) => setTimeout(r, 700))
  expect(maps()).toHaveLength(3) // once, when the cursor rests
  expect(s.getState().kicadMap.f_hz).toBe(4)
  s.getState().updateRail(0, { voltage: 1 })
  await flush()
  expect(s.getState().kicadMap.layer).toBeNull()
})

describe('every rail on one ground', () => {
  const tree = { supply: { ref: 'J1', net: 'VIN', voltage: 12 }, ground: 'GND', converters: [{ ref: 'U9', kind: 'buck', in_net: 'VIN', out_net: 'VDD', voltage: 0.85, out_ref: 'U3', eff_min: 0.8, eff_max: 0.9, confirmed: true }], links: [], ignored: [] }
  const layerMap = (p: any) => ({ kind: p.kind, layer: p.layer, x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1, values: b64([1.4]), max: 1.4 })
  beforeEach(() => {
    client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {}, tree })
    client.on('tree.run', { job_id: 't1' })
    client.on('tree.result', { tree, temp_c: 20, supply_a: 1, links: [], warnings: [], converters: [], rails: {}, dc_job_ids: { VDD: 'd1' },
      findings: [{ id: 'TREE-VIA-001', rule: 'VIA-CURRENT', severity: 'warn', net: 'VIN', layer: null, at_mm: [7, 8], items: [] }],
      layers: [{ layer: 'F.Cu', max_share: 0.4 }, { layer: 'B.Cu', max_share: 1.4 }] })
    client.on('dc.layer_map', layerMap)
  })

  test('a board with a power tree opens on it; Run solves the live board’s tree and draws the layer nearest its limit', async () => {
    await press()
    expect(s.getState().kicadWhole).toBe(true)
    await s.getState().runInKicad()
    expect(calls('tree.run')).toHaveLength(1)
    expect(calls('tree.run')[0]).toMatchObject({ board_id: 'live-a', tree })
    expect(calls('dc.run')).toHaveLength(0)
    expect(calls('dc.layer_map')[0]).toEqual({ job_id: 't1', layer: 'B.Cu', kind: 'current', of: 'rail' })
    expect(maps()[0]).toMatchObject({ top: 1, sha256: SHA, rings_mm: [[7, 8]] })
    expect(s.getState().kicadMap).toMatchObject({ layer: 'tree|B.Cu', top: 1 })
  })

  test('its map goes when a rail is edited, and with a change to one rail alone', async () => {
    await press()
    await s.getState().runInKicad()
    s.getState().setKicadWhole(false); await flush()
    expect(s.getState().kicadMap.layer).toBeNull()
    s.getState().setKicadWhole(true)
    await s.getState().showKicadMap()
    expect(s.getState().kicadMap.layer).toBe('tree|B.Cu')
    s.getState().updateRail(0, { voltage: 0.9 }); await flush()
    expect(s.getState().kicadMap.layer).toBeNull()
    const n = maps().length
    await s.getState().showKicadMap('tree|F.Cu')
    expect(maps()).toHaveLength(n)
  })

  const FIX = { id: 'FIX-1', kind: 'vias', text: 'Add 1 via', net: 'VIN', layers: ['F.Cu', 'B.Cu'], at_mm: [7, 8], fits: true, partial: false, share_before: 1.4, share_after: 0.8,
    load: 'U9', drop_before_v: 0.01, drop_after_v: 0.009, takes_from: [], vias: [{ at_mm: [8, 8], diameter_mm: 0.6, drill_mm: 0.3 }],
    copper: [{ layer: 'F.Cu', ring_mm: [[7, 7], [8, 7], [8, 9]] }, { layer: 'B.Cu', ring_mm: [[1, 1], [2, 1], [2, 2]] }], items: ['v-1'] }

  test('fixes are worked out for the shown run, and one is drawn as an outline on its own layer', async () => {
    client.on('fix.start', { job_id: 'f1' })
    client.on('fix.result', { fixes: [FIX], left_out: 0, together: null })
    await press()
    await s.getState().runInKicad()
    await s.getState().suggestFixes()
    expect(calls('fix.start')).toEqual([{ job_id: 't1' }])
    await s.getState().showFix('FIX-1')
    const m = maps().at(-1) as any
    expect(m.rings_mm).toEqual([]) // the outlines are what to look at
    expect(m.outlines_mm).toHaveLength(2) // the via, and the copper of F.Cu only
    expect(m.outlines_mm[0][0]).toEqual([8.3, 8])
    expect(m).toMatchObject({ zoom: true, nx: 1, ny: 1 })
    expect(s.getState().kicadMap).toMatchObject({ layer: 'tree|F.Cu', fix: 'FIX-1' })
    s.getState().updateRail(0, { voltage: 0.9 }); await flush() // the fixes were for the result before
    expect(s.getState().fixTarget()).toBeUndefined()
    const n = maps().length
    await s.getState().showFix('FIX-1')
    expect(maps()).toHaveLength(n)
  })

  test('two runs are kept to compare; a run whose board changed meanwhile is not one of them', async () => {
    await press()
    await s.getState().runInKicad()
    await s.getState().runInKicad()
    const h = s.getState().runHistory['*']
    expect([h.last.over, h.previous?.over, h.last.sha256]).toEqual([1, 1, SHA])
    link.on('link.map.show', { shown: false })
    link.on('link.board_hash', { sha256: 'b'.repeat(64), ms: 1, fresh: true })
    await press()
    expect(s.getState().runHistory['*']?.last ?? h.last).toBe(h.last)
  })

  test('without a tree there is nothing to run', async () => {
    client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
    await press()
    expect(s.getState().kicadWhole).toBe(false)
    s.getState().setKicadWhole(true)
    await s.getState().runInKicad()
    expect(calls('tree.run')).toHaveLength(0)
    expect(link.count('link.snapshot')).toBe(0)
  })
})

test('capacitor help is for the shown impedance run, and one is drawn as an outline on the plane map', async () => {
  client.onPdn({ ...pdn, model: '2d' })
  client.on('pdn.planemap', { f_hz: 1, x0_mm: 3, y0_mm: 4, h_mm: 1, nx: 2, ny: 2, z_ohm: b64([1, 2, 3, 4]), port_mm: [3, 4], z_port_ohm: 1 })
  client.on('cap.start', { job_id: 'c1' })
  client.on('cap.result', { load: 'U1', worst_ohm: 1, target_ohm: 1, caps: [], together: null, fixes: [{ id: 'CAP-1', kind: 'move', ref: 'C1', text: '', layers: ['B.Cu'], at_mm: [4, 5],
    vias: [{ net: 'GND', at_mm: [4, 5], diameter_mm: 0.6, drill_mm: 0.3 }], copper: [{ layer: 'B.Cu', ring_mm: [[4, 5], [5, 5], [5, 6]] }] }] })
  await press()
  await s.getState().runInKicad()
  const job = s.getState().capTarget()
  expect(job).toBeDefined()
  await s.getState().checkCaps()
  expect(calls('cap.start')).toEqual([{ job_id: job }])
  await s.getState().showCap('CAP-1')
  const m = maps().at(-1) as any
  expect(m.outlines_mm).toHaveLength(2)
  expect(m.zoom).toBe(true)
  expect(s.getState().kicadMap).toMatchObject({ layer: PLANE_Z, fix: 'CAP-1' })
  s.getState().updateRail(0, { voltage: 0.9 }); await flush()
  expect(s.getState().capTarget()).toBeUndefined()
})
