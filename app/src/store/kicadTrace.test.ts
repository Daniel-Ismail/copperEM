import { FakeClient } from './fakeClient'
import { createAppStore, TRACE_MAP, traceStale } from './store'
import { FakeLink } from '../link/fakeLink'
import { decodeF32 } from '../engine/decode'
import type { Platform } from '../platform/platform'

// A trace clicked in KiCad: read the board as it is, calculate, draw, and never outlive the board.
const board = { board_id: 'b1', layers: ['F.Cu', 'B.Cu'], nets: ['GND', 'A', 'B'], warnings: [], outline_mm: [], stackup: [], footprints: [] }
const SHA = 'a'.repeat(64), NEW = 'b'.repeat(64)
const result = (net: string) => ({
  net, nets: [net], kind: 'single', by: '', target: null, z_min: 50, z_max: 60, z_mean: 55, here: null, layers: [], path: null, skew_ps: null, skew_limit_ps: null,
  breaks: [{ net, layer: 'F.Cu', at_mm: [15, 0], length_mm: 2, accepted: null }], held: [], findings: [], board_layers: ['F.Cu', 'B.Cu'],
  drawing: [[0, 0, 14, 0, 0.2, 0, 0], [14, 0, 16, 0, 0.2, 0, 1], [16, 0, 30, 0, 0.2, 0, 0]],
})
const crosstalk = (p: any) => ({ rise_ps: p.rise_ps ?? null, left_out_mm: 0, crowded_mm: 0, rough: false, neighbours: [{ nets: ['B'], layers: ['F.Cu'], gap_mm: 0.1, length_mm: 14, near_pct: 5, far_pct: null, full_rise_ps: 9, at_mm: [20, 0], pieces: [2] }] })
let client: FakeClient, link: FakeLink, s: ReturnType<typeof createAppStore>, sha: string
const flush = () => new Promise((r) => setTimeout(r, 10))
const calls = (m: string) => client.calls.filter((c: any) => c.method === m).map((c: any) => c.params)
const track = (net: string, uuid: string) => ({ kind: 'track' as const, uuid, net, ref: '', layer: 'F.Cu' })
const click = async (...items: ReturnType<typeof track>[]) => { link.notify('link.selection', { items }); await flush() }

beforeEach(async () => {
  client = new FakeClient(); link = new FakeLink(); sha = SHA
  client.on('project.open', () => { throw { code: 1002, message: 'no file' } })
  client.on('board.open', (p: any) => (p.live ? { ...board, board_id: `live-${sha[0]}`, live: true, sha256: sha } : board))
  client.on('board.geometry', (p: any) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  client.on('nets.classify', () => [])
  client.on('board.close', { closed: true })
  client.on('board.compare_stackup', { same: true, differences: [] })
  client.on('si.trace', (_p: any, n: number) => ({ job_id: `t${n}` }))
  client.on('si.trace_result', (p: any) => result(calls('si.trace')[Number(p.job_id.slice(1)) - 1]?.net ?? 'A'))
  client.on('si.crosstalk', (p: any) => crosstalk(p))
  client.on('si.emission', (p: any) => ({ loop_mm2: 1, breaks: [], estimate: null, why_not: null, given: p }))
  link.on('link.snapshot', () => ({ path: `/tmp/snap/${sha[0]}.kicad_pcb.zst`, sha256: sha, bytes: 1, ms: 1 }))
  link.on('link.board_hash', () => ({ sha256: sha, ms: 1, fresh: true }))
  link.on('link.netclasses', { classes: {} })
  link.on('link.stackup', { layers: [] })
  link.on('link.map.show', { shown: true })
  link.on('link.map.clear', { removed: 1 })
  const p: Platform = {
    openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
    kicad: {
      startLink: async () => link, stopLink: async () => {}, onHandoff: () => () => {}, pluginStatus: async () => ({ installed: [], targets: [] }),
      installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }), snapshotDir: async () => '/tmp/snap',
    },
  }
  s = createAppStore(client.asClient(), p)
  s.getState().setCloseGuard(async () => true)
  s.getState().setKicadPanel(true)
  await s.getState().handoff('ipc:///tmp/kicad/api.sock'); await flush()
})

test('a click calculates the trace on the board as KiCad has it, and reads the board again only when it changed', async () => {
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  expect(calls('si.trace')).toEqual([expect.objectContaining({ board_id: 'live-a', net: 'A', item: 'u1' })])
  expect(s.getState().traceRun).toMatchObject({ busy: false, result: { net: 'A' }, live: { sha256: SHA, stale: false } })
  await click(track('B', 'u2'))
  expect(link.count('link.snapshot')).toBe(1)
  sha = NEW
  await click(track('A', 'u1'))
  expect(link.count('link.snapshot')).toBe(2)
  expect(calls('si.trace').at(-1)).toMatchObject({ board_id: 'live-b', net: 'A' })
  expect(traceStale(s.getState())).toBe(false)
  expect(s.getState().running).toBeNull()
})

test('nothing is calculated while the page is closed; opening it takes the trace clicked last', async () => {
  await click(track('A', 'u1'))
  expect(calls('si.trace')).toHaveLength(0)
  s.getState().setTraceOn(true); await flush()
  expect(calls('si.trace')).toHaveLength(1)
  s.getState().setTraceOn(false); s.getState().setTraceOn(true); await flush()
  expect(calls('si.trace')).toHaveLength(1)
})

test('several items of a net are the net; parts alone are no trace', async () => {
  s.getState().setTraceOn(true)
  await click({ kind: 'footprint', uuid: 'f', net: '', ref: 'U1', layer: 'F.Cu' } as any)
  expect(s.getState().tracePick).toBeNull()
  await click(track('A', 'u1'), track('A', 'u2'))
  expect(s.getState().tracePick).toEqual({ net: 'A', item: '' })
})

test('of two quick clicks the last one is shown', async () => {
  let first!: (v: unknown) => void
  client.on('si.trace_result', (p: any) => (p.job_id === 't1' ? new Promise((r) => { first = r }) : result('B')))
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  await click(track('B', 'u2'))
  first(result('A')); await flush()
  expect(s.getState().traceRun).toMatchObject({ busy: false, result: { net: 'B' } })
})

test('the drawing marks the break, and leaves the layout with the board it was calculated on', async () => {
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  await s.getState().showTrace()
  const m = link.sent.filter((x) => x.method === 'link.map.show').at(-1)!.params as any
  expect(m).toMatchObject({ top: 1, sha256: SHA, zoom: true, rings_mm: [[15, 0]] })
  const v = decodeF32(m.values, m.nx * m.ny), at = (x: number, y: number) => v[Math.floor((y - m.y0_mm) / m.h_mm) * m.nx + Math.floor((x - m.x0_mm) / m.h_mm)]
  expect([at(5, 0), at(15, 0), at(25, 0)].map((x) => +x.toFixed(2))).toEqual([0.15, 1, 0.15])
  expect(at(15, 0.5)).toBeNaN()
  await s.getState().showTrace(0)
  expect(s.getState().kicadMap).toMatchObject({ layer: TRACE_MAP, fix: 'break 0' })
  expect(link.sent.at(-1)!.params).toMatchObject({ rings_mm: [], nx: 80 }) // 4 mm around it
  link.on('link.map.show', { shown: false }) // KiCad says the board is another one by now
  await s.getState().showTrace()
  expect(s.getState().kicadMap.layer).toBeNull()
  expect(traceStale(s.getState())).toBe(true)
  const n = link.count('link.map.show')
  await s.getState().showTrace()
  expect(link.count('link.map.show')).toBe(n)
})

test('what the engine refuses is said, and the next click works', async () => {
  client.fail('si.trace', 1001, 'GND is a ground or supply net: click a signal trace')
  s.getState().setTraceOn(true)
  await click(track('GND', 'g'))
  expect(s.getState().traceRun).toMatchObject({ busy: false, error: expect.stringContaining('ground or supply') })
  client.on('si.trace', { job_id: 't2' })
  await click(track('A', 'u1'))
  expect(s.getState().traceRun).toMatchObject({ busy: false, pick: { net: 'A' }, result: { net: 'A' } })
})

test('crosstalk and emission follow the result; values entered belong to the net and ask again', async () => {
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  expect(calls('si.crosstalk')).toEqual([{ job_id: 't1' }])
  expect(s.getState().traceRun).toMatchObject({ crosstalk: { busy: false, result: { neighbours: [{ nets: ['B'] }] } }, emission: { busy: false, result: { loop_mm2: 1 } } })
  await s.getState().setNoiseInputs({ neighbour_rise_ps: 500 })
  expect(calls('si.crosstalk').at(-1)).toEqual({ job_id: 't1', rise_ps: 500 })
  expect(calls('si.emission')).toHaveLength(1)
  await s.getState().setNoiseInputs({ swing_v: 3.3 })
  expect(calls('si.emission').at(-1)).toEqual({ job_id: 't1', swing_v: 3.3 })
  await click(track('B', 'u2'))
  expect(calls('si.crosstalk').at(-1)).toEqual({ job_id: 't2' })
  await click(track('A', 'u1'))
  expect(calls('si.emission').at(-1)).toEqual({ job_id: 't3', swing_v: 3.3 })
})

test('the crosstalk of an earlier trace is dropped', async () => {
  let first!: (v: unknown) => void
  client.on('si.crosstalk', (p: any) => (p.job_id === 't1' ? new Promise((r) => { first = r }) : { ...crosstalk(p), left_out_mm: 7 }))
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  await click(track('B', 'u2'))
  first(crosstalk({})); await flush()
  expect(s.getState().traceRun).toMatchObject({ result: { net: 'B' }, crosstalk: { busy: false, result: { left_out_mm: 7 } } })
})

test('a neighbour on the layout marks where it runs beside the trace', async () => {
  s.getState().setTraceOn(true)
  await click(track('A', 'u1'))
  await s.getState().showNeighbour(0)
  const m = link.sent.filter((x) => x.method === 'link.map.show').at(-1)!.params as any
  expect(m.rings_mm).toEqual([[20, 0]])
  const v = decodeF32(m.values, m.nx * m.ny), at = (x: number) => v[Math.floor(-m.y0_mm / m.h_mm) * m.nx + Math.floor((x - m.x0_mm) / m.h_mm)]
  expect([at(5), at(15), at(25)].map((x) => +x.toFixed(2))).toEqual([0.15, 0.15, 1])
  expect(s.getState().kicadMap).toMatchObject({ layer: TRACE_MAP, fix: 'beside B' })
  await s.getState().setNoiseInputs({ neighbour_rise_ps: 100 }); await flush()
  expect(s.getState().kicadMap.layer).toBeNull()
})
