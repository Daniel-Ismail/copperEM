import { FakeClient } from './fakeClient'
import { boardViaIndex, createAppStore, diskReloadShown, liveCaption, staleResultShown, zoneAreas } from './store'
import { selectedPreset, signoffPdn } from './fullwave'
import { dcTags, pdnTags } from '../nets/status'
import { vi } from 'vitest'
import type { Platform } from '../platform/platform'
import { EngineError } from '../engine/rpc'
import { FakeLink } from '../link/fakeLink'
import type { LayerGeometry, Rail } from '../engine/types'
import { FakeFullwave, fakeFullwaveResult, fakeDcResult, fakeScene } from '../engine/fakeTransport'
import { pdnModel } from '../engine/types'

const rail: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const SPECIAL = '/CPU/+0V85 "core" µ'
const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
const board = {
  board_id: 'b1', layers: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'],
  nets: ['GND', 'VDD', 'DDR_DQ0', 'DDR_DQ1', SPECIAL], warnings: [], outline_mm: [], stackup: [], footprints: [],
}
const geom = (layer: string) => ({
  layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [],
  zones: layer === 'F.Cu' ? [{ net: 'VDD', rings: [sq(0, 0, 1, 1)] }]
    : layer === 'In2.Cu' ? [{ net: 'VDD', rings: [sq(0, 0, 10, 10), sq(2, 2, 4, 4)] }, { net: 'GND', rings: [sq(0, 0, 50, 50)] }]
    : [],
})
const dcWire = {
  converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.02, band_v: 0.03, budget_v: 0.03, passed: true,
  load_drops: {}, pad_drops: {}, grid: { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2, layers: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'] },
  drop_mv: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'].map(() => b64([1, 2, 3, 4])),
  j_a_per_mm: ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'].map(() => b64([4, 3, 2, 1])),
  warnings: [], via_current_max_a: 0, vias: [], findings: [],
}
const pdnWire = {
  f: [1], z: [1], z_lo: [1], z_hi: [1], z_target: 1, f_max: 1, markers: { M1: null, M2: [1, 1], M3: null },
  unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [],
}

let client: FakeClient
let platform: Platform & { saveAnswer: string | null; printed: string[] }
let s: ReturnType<typeof createAppStore>

function script(c: FakeClient) {
  c.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  c.on('board.open', board)
  c.on('board.geometry', (p: any) => geom(p.layer))
  c.on('nets.classify', (p: any) => board.nets.map(n => ({ net: n, cls: p.overrides?.[n] ?? 'low_speed', rule: 6, reason: 'x', confirmed: false })))
  c.on('dc.run', (_p: any, n: number) => ({ job_id: `j${n}` }))
  c.on('dc.result', (p: any) => { c.emitProgress({ job_id: p.job_id, step: 1, steps: 3, h: 0.4 }); return dcWire })
  c.on('pdn.run', pdnWire)
  c.onPdn(pdnWire)
  c.on('pdn.planemap', (p: any) => ({ f_hz: p.f_hz, x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2, z_ohm: b64([1, 2, 3, 4]), port_mm: [0, 0], z_port_ohm: 1 }))
  c.on('project.save', (p: any) => ({ path: p.path, sha256: 'x' }))
  c.on('report.export', (p: any) => ({ path: p.path, verdict: 'PASS' }))
  c.on('board.close', { closed: true })
}

beforeEach(() => {
  client = new FakeClient(); script(client)
  platform = {
    saveAnswer: '/out/x', printed: [],
    openFileDialog: async () => null,
    saveFileDialog: async function () { return platform.saveAnswer },
    watchFile: async () => () => {},
    printReport: async function (p: string) { platform.printed.push(p) },
  }
  s = createAppStore(client.asClient(), platform)
})

test('defaults', () => {
  const st = s.getState()
  expect(st.tab).toBe('board'); expect(st.engine.status).toBe('ready')
  expect(st.layout).toEqual({ leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 })
  expect(st.project).toBeNull()
})

test('openProject loads board, every layer and classes', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  expect(client.calls.filter(c => c.method === 'board.geometry').map(c => c.params.layer)).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'])
  expect(s.getState().view.activeLayer).toBe('In2.Cu')
  expect(s.getState().classes.length).toBeGreaterThan(0)
  expect(s.getState().buses.map(b => b.name)).toEqual(['DDR_DQ[0..1]'])
  expect(s.getState().project?.boardPath).toBe('/p/demo.kicad_pcb')
})

test('active layer is the first layer when the rail net has no zones', async () => {
  client.on('project.open', { path: '/p', board_path: '/b', board, rails: [{ ...rail, net: 'GND2' }], overrides: {} })
  await s.getState().openProject('/p')
  expect(s.getState().view.activeLayer).toBe('F.Cu')
})

test('openBoard gives one empty rail template', async () => {
  await s.getState().openBoard('/p/b.kicad_pcb')
  const p = s.getState().project!
  expect(p.rails).toHaveLength(1); expect(p.rails[0].net).toBe(''); expect(p.path).toBeUndefined()
  expect(p.boardPath).toBe('/p/b.kicad_pcb')
})

test('runDc records progress then a decoded result', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  const dc = s.getState().dc
  expect(dc.progress?.step).toBe(1)
  expect(dc.result!.drop[2]).toBeInstanceOf(Float32Array)
  expect(dc.result!.drop[2]).toHaveLength(4); expect(Array.from(dc.result!.j[0])).toEqual([4, 3, 2, 1])
  expect(dc.jobId).toBe('j1'); expect(dc.stale).toBe(false); expect(dc.error).toBeUndefined()
})

test('a failed DC run leaves no current result', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  expect(s.getState().dc.result).toBeDefined()
  client.fail('dc.run', 1001, 'source U9 not found (close: U3)')
  await s.getState().runDc()
  expect(s.getState().dc.result).toBeUndefined(); expect(s.getState().dc.error).toContain('U9')
  client.on('dc.run', { job_id: 'jx' })
  await s.getState().runDc()
  expect(s.getState().dc.error).toBeUndefined(); expect(s.getState().dc.result).toBeDefined()
})

test('a failed PDN run clears the result and sets error', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runPdn()
  expect(s.getState().pdn.result).toBeDefined()
  client.failPdn(1001, 'bad')
  await s.getState().runPdn()
  expect(s.getState().pdn.result).toBeUndefined(); expect(s.getState().pdn.error).toBe('bad')
})

test('board change marks results stale', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc(); await s.getState().runPdn()
  s.getState().markBoardChanged()
  expect(s.getState().dc.stale).toBe(true); expect(s.getState().pdn.stale).toBe(true); expect(s.getState().staleBanner).toBe(true)
  await s.getState().runDc()
  expect(s.getState().dc.stale).toBe(false); expect(s.getState().staleBanner).toBe(true)
  await s.getState().runPdn()
  expect(s.getState().staleBanner).toBe(false)
  s.getState().markBoardChanged()
  await s.getState().openProject('/p/other.toml')
  expect(s.getState().dc.result).toBeUndefined(); expect(s.getState().staleBanner).toBe(false)
  expect(s.getState().dc.stale).toBe(false)
})

test('runAll runs DC and PDN', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runAll()
  expect(s.getState().dc.result).toBeDefined(); expect(s.getState().pdn.result).toBeDefined()
})

test('Shift adds, plain click replaces, bus selects all members', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const st = () => s.getState()
  st().select('net', 'A', { add: false }); st().select('net', 'B', { add: true })
  expect(st().selection.nets).toEqual(['A', 'B'])
  st().select('net', 'B', { add: true }); expect(st().selection.nets).toEqual(['A'])
  st().select('part', 'U1', { add: false }); st().select('zone', 'In2.Cu#0', { add: true })
  expect(st().selection).toMatchObject({ nets: [], parts: ['U1'], zones: ['In2.Cu#0'] })
  st().select('net', 'C', { add: false }); expect(st().selection).toMatchObject({ nets: ['C'], parts: [], zones: [] })
  st().selectBus('DDR_DQ[0..1]', { add: false }); expect(st().selection.nets).toEqual(['DDR_DQ0', 'DDR_DQ1'])
  st().clearSelection(); expect(st().selection.nets).toEqual([])
})

test('vias are selected by index; plain selects, bus selects, clear and reopen drop them (R29)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const st = () => s.getState()
  st().select('via', '2', { add: false }); st().select('via', '5', { add: true })
  expect(st().selection.vias).toEqual(['2', '5'])
  st().select('via', '2', { add: true }); expect(st().selection.vias).toEqual(['5'])
  st().select('net', 'A', { add: true }); expect(st().selection).toMatchObject({ nets: ['A'], vias: ['5'] })
  st().select('net', 'B', { add: false }); expect(st().selection.vias).toEqual([])
  st().select('via', '1', { add: false }); st().selectBus('DDR_DQ[0..1]', { add: false }); expect(st().selection.vias).toEqual([])
  st().select('via', '1', { add: false }); st().clearSelection(); expect(st().selection.vias).toEqual([])
  st().select('via', '1', { add: false }); await st().openProject('/p/demo.project.toml'); expect(st().selection.vias).toEqual([])
})

test('select3d sets the shared selection the Board tab reads: via by position (R29 index) and its net, decap part, sheet net', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const st = () => s.getState()
  const v = (net: string, at: [number, number]) => ({ net, at, d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] as [string, string], uuid: '' })
  const g = st().geometry
  s.setState({ geometry: { ...g, 'F.Cu': { ...g['F.Cu'], vias: [v('GND', [2, 3]), v('VDD', [8.0004, 8])] } } })
  st().select3d({ kind: 'via', name: 'via 2', net: 'VDD', at: [8, 8] })
  // a 2D via pick selects only the via, not its net
  expect(st().selection).toMatchObject({ vias: ['1'], nets: [], parts: [], zones: [], pick3d: { kind: 'via', name: 'via 2' } })
  // a 3D via with no board via at its place (another board revision): its net only
  st().select3d({ kind: 'via', name: 'via 9', net: 'VDD', at: [40, 40] })
  expect(st().selection).toMatchObject({ vias: [], nets: ['VDD'] })
  st().select3d({ kind: 'decap', ref: 'C1' })
  expect(st().selection).toMatchObject({ parts: ['C1'], nets: [], vias: [], pick3d: { kind: 'decap', ref: 'C1' } })
  st().select3d({ kind: 'sheet', layer: 'In1.Cu', net: 'GND' })
  expect(st().selection).toMatchObject({ nets: ['GND'], parts: [], pick3d: { kind: 'sheet', layer: 'In1.Cu', net: 'GND' } })
  // a selection made on the Board tab replaces the 3D one
  st().select('part', 'U1')
  expect(st().selection.pick3d ?? null).toBeNull()
  st().select3d({ kind: 'decap', ref: 'C1' }); st().select3d(null)
  expect(st().selection).toMatchObject({ parts: [], nets: [], vias: [] })
  expect(st().selection.pick3d ?? null).toBeNull()
})

test('select3d of a plated-hole barrel ("pad U1.3") also selects its part; boardViaIndex matches the net too', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const st = () => s.getState()
  st().select3d({ kind: 'via', name: 'pad U1.3', net: 'VDD', at: [40, 40] })
  expect(st().selection).toMatchObject({ parts: ['U1'], nets: ['VDD'], vias: [] })
  st().select3d({ kind: 'via', name: 'pad J1.A.12', net: 'VDD', at: [40, 40] })
  expect(st().selection.parts).toEqual(['J1.A'])
  st().select3d({ kind: 'via', name: 'via 4', net: 'VDD', at: [40, 40] })
  expect(st().selection.parts).toEqual([])
  const v = (net: string) => ({ net, at: [5, 5] as [number, number], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'] as [string, string] })
  const geo = { 'F.Cu': { vias: [v('GND'), v('VDD')] } } as unknown as Record<string, LayerGeometry>
  expect(boardViaIndex(geo, ['F.Cu'], [5, 5], 'VDD')).toBe(1)
  expect(boardViaIndex(geo, ['F.Cu'], [5, 5], 'GND')).toBe(0)
  expect(boardViaIndex(geo, ['F.Cu'], [5, 5], 'X')).toBe(-1)
  expect(boardViaIndex(geo, ['F.Cu'], [5, 5])).toBe(0)
})

test('special-character net names round-trip', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().overrideClass(SPECIAL, 'power')
  expect(client.last('nets.classify').params.overrides[SPECIAL]).toBe('power')
  expect(s.getState().project!.dirty).toBe(true)
  await s.getState().saveProject()
  expect(client.last('project.save').params.overrides[SPECIAL]).toBe('power')
  expect(client.last('project.save').params.path).toBe('/p/demo.project.toml')
  expect(s.getState().project!.dirty).toBe(false)
})

test('confirmClass keeps the current class as an override', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().confirmClass('GND')
  expect(client.last('nets.classify').params.overrides.GND).toBe('low_speed')
})

test('overrideClasses makes one classify call for many nets', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const before = client.count('nets.classify')
  await s.getState().overrideClasses({ GND: 'power', VDD: 'power', DDR_DQ0: 'rf' })
  expect(client.count('nets.classify') - before).toBe(1)
  expect(client.last('nets.classify').params.overrides).toMatchObject({ GND: 'power', VDD: 'power', DDR_DQ0: 'rf' })
  expect(s.getState().project!.dirty).toBe(true)
  expect(s.getState().classifying).toBe(false)
})

test('confirmClasses makes one classify call', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const before = client.count('nets.classify')
  await s.getState().confirmClasses(['GND', 'VDD', 'DDR_DQ0'])
  expect(client.count('nets.classify') - before).toBe(1)
  expect(client.last('nets.classify').params.overrides).toMatchObject({ GND: 'low_speed', VDD: 'low_speed', DDR_DQ0: 'low_speed' })
})

test('classifying is true while a classify call is in flight; a failure is logged and rethrown', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.on('nets.classify', () => { throw new EngineError(-1, 'boom') })
  const pr = s.getState().overrideClasses({ GND: 'power' })
  expect(s.getState().classifying).toBe(true)
  await expect(pr).rejects.toThrow('boom')
  expect(s.getState().classifying).toBe(false)
  expect(s.getState().log.some(l => l.level === 'error' && l.text.includes('boom'))).toBe(true)
})

test('updateRail marks the project dirty', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  s.getState().updateRail(0, { voltage: 1.2 })
  expect(s.getState().project!.rails[0].voltage).toBe(1.2); expect(s.getState().project!.dirty).toBe(true)
})

test('saveProject on a bare board asks for a path, and a cancelled dialog aborts quietly', async () => {
  await s.getState().openBoard('/p/b.kicad_pcb')
  platform.saveAnswer = null
  await s.getState().saveProject()
  expect(client.count('project.save')).toBe(0)
  platform.saveAnswer = '/out/new.project.toml'
  await s.getState().saveProject()
  expect(client.last('project.save').params).toMatchObject({ path: '/out/new.project.toml', board: '/p/b.kicad_pcb' })
  expect(s.getState().project!.path).toBe('/out/new.project.toml')
})

test('setCursorF debounces plane-map requests', async () => {
  vi.useFakeTimers()
  try {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().setCursorF(1e6); s.getState().setCursorF(2e6); s.getState().setCursorF(3e6)
    await vi.advanceTimersByTimeAsync(130)
    expect(client.calls.filter(c => c.method === 'pdn.planemap').map(c => c.params.f_hz)).toEqual([3e6])
    expect(s.getState().planemap!.z).toBeInstanceOf(Float32Array)
    expect(s.getState().cursorF).toBe(3e6)
  } finally { vi.useRealTimers() }
})

test('engine close sets status stopped', async () => {
  client.close('exit 1')
  expect(s.getState().engine.status).toBe('stopped')
})

test('a call rejecting with code -1 sets status stopped', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.fail('dc.run', -1, 'engine stopped')
  await s.getState().runDc()
  expect(s.getState().engine.status).toBe('stopped'); expect(s.getState().dc.result).toBeUndefined()
})

test('restartEngine re-subscribes and re-opens the board for a fresh id', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const c2 = new FakeClient(); script(c2)
  await s.getState().restartEngine(c2.asClient())
  expect(s.getState().engine.status).toBe('ready')
  expect(c2.calls.find(c => c.method === 'board.open')!.params.path).toBe('/p/demo.kicad_pcb')
  c2.close(); expect(s.getState().engine.status).toBe('stopped')
})

test('restartEngine keeps unsaved edits and marks results stale', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  s.getState().updateRail(0, { voltage: 0.9 })
  await s.getState().overrideClass('GND', 'power')
  s.getState().select('net', 'VDD')
  expect(s.getState().project!.dirty).toBe(true)
  const before = s.getState().project!
  client.close()
  const c2 = new FakeClient(); script(c2)
  c2.on('board.open', { ...board, board_id: 'b2' })
  await s.getState().restartEngine(c2.asClient())
  const st = s.getState()
  expect(st.project!.rails).toEqual(before.rails)
  expect(st.project!.overrides).toEqual({ GND: 'power' })
  expect(st.project!.dirty).toBe(true)
  expect(st.project!.board.board_id).toBe('b2')
  expect(st.selection.nets).toEqual(['VDD'])
  expect(c2.count('board.open')).toBe(1); expect(c2.count('board.geometry')).toBe(4)
  expect(c2.last('nets.classify').params).toMatchObject({ board_id: 'b2', overrides: { GND: 'power' } })
  expect(c2.count('project.open')).toBe(0)
  expect(st.dc.result).toBeDefined(); expect(st.dc.stale).toBe(true)
  expect(st.pdn.stale).toBe(true); expect(st.staleBanner).toBe(true)
  expect(st.engine.status).toBe('ready')
})

test('a DC result records the geometry it was solved on; newer geometry no longer matches', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  const g1 = s.getState().geometry
  expect(s.getState().dc.forGeometry).toBe(g1)
  client.close()
  const c2 = new FakeClient(); script(c2)
  await s.getState().restartEngine(c2.asClient())
  expect(s.getState().dc.result).toBeDefined()
  expect(s.getState().geometry).not.toBe(g1)
  expect(s.getState().dc.forGeometry).toBe(g1)
  await s.getState().runDc()
  expect(s.getState().dc.forGeometry).toBe(s.getState().geometry)
  c2.fail('dc.run', 1001, 'no')
  await s.getState().runDc()
  expect(s.getState().dc.forGeometry).toBeUndefined()
})

test('restartEngine failure leaves status stopped', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const c2 = new FakeClient(); script(c2); c2.fail('board.open', 1001, 'cannot read board')
  await expect(s.getState().restartEngine(c2.asClient())).rejects.toThrow()
  expect(s.getState().engine.status).toBe('stopped')
  expect(s.getState().log.some(l => /cannot read board/.test(l.text))).toBe(true)
})

test('editing a rail marks results stale; class overrides do not', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runAll()
  await s.getState().overrideClass('GND', 'power')
  expect(s.getState().dc.stale).toBe(false); expect(s.getState().staleBanner).toBe(false)
  s.getState().updateRail(0, { voltage: 0.9 })
  expect(s.getState().dc.stale).toBe(true); expect(s.getState().pdn.stale).toBe(true); expect(s.getState().staleBanner).toBe(true)
})

test('exportReport re-runs a stale DC result first', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  s.getState().updateRail(0, { voltage: 0.9 })
  await s.getState().exportReport('html')
  expect(client.count('dc.run')).toBe(2)
  expect(client.last('report.export').params.dc_job_id).toBe('j2')
})

test('exportReport asks for a path and writes HTML', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  await s.getState().exportReport('html')
  expect(client.last('report.export').params).toMatchObject({ board_id: 'b1', dc_job_id: 'j1', path: '/out/x' })
  expect(platform.printed).toEqual([])
})

test('exportReport sends the project class overrides (R65) and logs the verdict as the report reads it', async () => {
  client.on('report.export', (p: any) => ({ path: p.path, verdict: 'PASS', warn_findings: 2 }))
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().confirmClasses(['VDD'])
  await s.getState().runDc()
  await s.getState().exportReport('html')
  expect(client.last('report.export').params.overrides).toEqual({ VDD: 'low_speed' })
  expect(s.getState().log.at(-1)!.text).toBe('report written to /out/x: PASS · 2 warnings')
})

test('exportReport runs DC first when there is no result, and prints for pdf', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().exportReport('pdf')
  expect(client.count('dc.run')).toBe(1); expect(platform.printed).toEqual(['/out/x'])
})

test('exportReport re-runs DC once when the result was evicted (1004)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  let n = 0
  client.on('report.export', (p: any) => {
    if (++n === 1) throw new EngineError(1004, 'result evicted')
    return { path: p.path, verdict: 'PASS' }
  })
  await s.getState().exportReport('html')
  expect(client.count('report.export')).toBe(2); expect(client.count('dc.run')).toBe(2)
  expect(client.last('report.export').params.dc_job_id).toBe('j2')
  expect(s.getState().log.some(l => /evicted|re-ran|re-running/i.test(l.text))).toBe(true)
})

test('exportReport aborts quietly when the dialog is cancelled', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  platform.saveAnswer = null
  await s.getState().exportReport('html')
  expect(client.count('report.export')).toBe(0); expect(client.count('dc.run')).toBe(0)
})

test('probes add, remove, clear', () => {
  const a = s.getState().addProbe('F.Cu', 1, 2); s.getState().addProbe('B.Cu', 3, 4)
  expect(s.getState().probes).toHaveLength(2)
  s.getState().removeProbe(a); expect(s.getState().probes).toHaveLength(1)
  s.getState().clearProbes(); expect(s.getState().probes).toEqual([])
})

test('requestZoom increments seq', () => {
  expect(s.getState().zoomRequest).toBeNull()
  s.getState().requestZoom({ kind: 'fit' })
  expect(s.getState().zoomRequest).toEqual({ seq: 1, target: { kind: 'fit' } })
  const box = { x0: 1, y0: 2, x1: 3, y1: 4 }
  s.getState().requestZoom({ kind: 'box', box })
  expect(s.getState().zoomRequest).toEqual({ seq: 2, target: { kind: 'box', box } })
})

test('requestZoom box switches to the board tab', () => {
  s.getState().setTab('pdn')
  s.getState().requestZoom({ kind: 'box', box: { x0: 1, y0: 2, x1: 3, y1: 4 } })
  expect(s.getState().tab).toBe('board')
  s.getState().setTab('pdn')
  s.getState().requestZoom({ kind: 'selection' })
  expect(s.getState().tab).toBe('board')
  s.getState().setTab('pdn')
  s.getState().requestZoom({ kind: 'fit' })
  expect(s.getState().tab).toBe('pdn')
})

test('running is set for the whole run and cleared on failure', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  expect(s.getState().running).toBeNull()
  const seen: unknown[] = []
  client.onPdn(() => { seen.push(s.getState().running); return pdnWire })
  client.on('dc.run', () => { seen.push(s.getState().running); return { job_id: 'jr' } })
  await s.getState().runAll()
  expect(seen).toEqual(['all', 'all']) // the inner DC and PDN steps keep 'all'
  expect(s.getState().running).toBeNull()
  let during: unknown = 'unset'
  client.on('dc.run', () => { during = s.getState().running; return { job_id: 'jd' } })
  await s.getState().runDc()
  expect(during).toBe('dc'); expect(s.getState().running).toBeNull()
  client.onPdn(() => { during = s.getState().running; throw new EngineError(1001, 'boom') })
  await s.getState().runPdn()
  expect(during).toBe('pdn'); expect(s.getState().running).toBeNull()
  client.close('exit 1') // engine dies: the call rejects and running is still cleared
  await s.getState().runDc()
  expect(s.getState().running).toBeNull()
})

test('a second run while running does nothing', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  let open: () => void = () => {}
  client.on('dc.result', () => new Promise(res => { open = () => res(dcWire) }))
  const first = s.getState().runDc()
  await Promise.resolve(); await Promise.resolve()
  expect(s.getState().running).toBe('dc')
  await s.getState().runPdn(); await s.getState().runDc(); await s.getState().runAll()
  expect(client.count('dc.run')).toBe(1); expect(client.count('pdn.start')).toBe(0)
  open(); await first
  expect(s.getState().running).toBeNull()
})

test('zoneAreas sums every filled polygon of a zone', () => {
  const g = { zones: [{ net: 'VDD', rings: [sq(0, 0, 10, 10), sq(20, 0, 30, 10)] }] } as any
  expect(zoneAreas(g).get('VDD')).toBe(200)
})

// ---- Task 16 ---------------------------------------------------------------------------------------------------------

test('exportReport goes through the exclusive running wrapper', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  // while a run is in progress an export does nothing: no dialog, no call
  let open: () => void = () => {}
  client.on('dc.result', () => new Promise(res => { open = () => res(dcWire) }))
  const dialog = vi.spyOn(platform, 'saveFileDialog')
  s.getState().markBoardChanged()
  const run = s.getState().runDc()
  await Promise.resolve(); await Promise.resolve()
  await s.getState().exportReport('html')
  expect(dialog).not.toHaveBeenCalled(); expect(client.count('report.export')).toBe(0)
  open(); await run
  // during an export running is 'report' (its internal DC re-run included) and a run asked for meanwhile does nothing
  client.on('dc.result', dcWire)
  const seen: unknown[] = []
  client.on('report.export', (p: any) => { seen.push(s.getState().running); return { path: p.path, verdict: 'PASS' } })
  client.on('dc.run', (_p: any, n: number) => { seen.push(s.getState().running); return { job_id: `j${n}` } })
  s.getState().markBoardChanged() // stale: the export re-runs DC first
  const before = client.count('dc.run')
  const exp = s.getState().exportReport('html')
  expect(s.getState().running).toBe('report')
  await s.getState().runPdn(); await s.getState().runAll(); await s.getState().runDc()
  await exp
  expect(seen).toEqual(['report', 'report']) // the export's own DC re-run, then report.export
  expect(client.count('pdn.start')).toBe(0); expect(client.count('dc.run')).toBe(before + 1)
  expect(s.getState().running).toBeNull()
})

test('the stale banner shows only when a stale result exists', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  s.getState().updateRail(0, { voltage: 0.9 }) // no result yet
  expect(s.getState().staleBanner).toBe(true)
  expect(staleResultShown(s.getState())).toBe(false)
  await s.getState().runDc()
  expect(staleResultShown(s.getState())).toBe(false)
  s.getState().updateRail(0, { voltage: 0.85 })
  expect(staleResultShown(s.getState())).toBe(true)
  client.fail('dc.run', 1001, 'no') // a failed re-run clears the stale DC result (R12): nothing stale is shown
  await s.getState().runDc()
  expect(staleResultShown(s.getState())).toBe(false)
})

test('runs record their duration', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  expect(s.getState().dc.durationMs).toBeUndefined()
  await s.getState().runAll()
  expect(s.getState().dc.durationMs).toBeGreaterThanOrEqual(0)
  expect(s.getState().pdn.durationMs).toBeGreaterThanOrEqual(0)
  client.fail('dc.run', 1001, 'no')
  await s.getState().runDc()
  expect(s.getState().dc.durationMs).toBeUndefined()
})

test('phase names the step in progress', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const seen: unknown[] = []
  client.on('dc.run', (_p: any, n: number) => { seen.push(s.getState().phase); return { job_id: `j${n}` } })
  client.onPdn(() => { seen.push(s.getState().phase); return pdnWire })
  client.on('report.export', (p: any) => { seen.push(s.getState().phase); return { path: p.path, verdict: 'PASS' } })
  await s.getState().runAll()
  await s.getState().exportReport('html')
  expect(seen).toEqual(['dc', 'pdn', 'report'])
  expect(s.getState().phase).toBeNull()
})

test('requestZoom center switches to the board tab', () => {
  s.getState().setTab('pdn')
  s.getState().requestZoom({ kind: 'center', x: 92.5, y: 33, widthMm: 4 })
  expect(s.getState().tab).toBe('board')
  expect(s.getState().zoomRequest?.target).toEqual({ kind: 'center', x: 92.5, y: 33, widthMm: 4 })
})

test('fetchEngineVersion records the version, or stops on failure', async () => {
  client.on('engine.version', { version: '0.1.0' })
  await s.getState().fetchEngineVersion()
  expect(s.getState().engine).toEqual({ status: 'ready', version: '0.1.0' })
  const c2 = new FakeClient(); script(c2); c2.fail('engine.version', -2, 'engine.version timed out after 15000 ms')
  await s.getState().restartEngine(c2.asClient())
  await s.getState().fetchEngineVersion()
  expect(s.getState().engine.status).toBe('stopped')
  expect(s.getState().log.some(l => /timed out/.test(l.text))).toBe(true)
})

test('DC progress, run summaries and result warnings go to the solver log', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.on('dc.result', (p: any) => {
    client.emitProgress({ job_id: p.job_id, step: 1, steps: 3, h: 0.155e-3 }) // the engine sends the cell size in metres
    return { ...dcWire, warnings: [{ text: 'unfilled zones', severity: 'unvalidated' }] }
  })
  await s.getState().runAll()
  const lines = s.getState().log.map(l => l.text)
  expect(lines).toContain('DC step 1/3 · h 0.155 mm')
  expect(lines.some(t => /^DC solve converged in \d+ ms/.test(t))).toBe(true)
  expect(lines.some(t => /^PDN sweep done in \d+ ms/.test(t))).toBe(true)
  const w = s.getState().log.find(l => l.text.includes('unfilled zones'))!
  expect(w.level).toBe('warn'); expect(w.severity).toBe('unvalidated')
})

test('opening a project mid-run clears the run phase', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  let release!: () => void
  client.on('dc.run', () => new Promise(res => { release = () => res({ job_id: 'j9' }) }))
  const run = s.getState().runDc()
  await vi.waitFor(() => expect(s.getState().phase).toBe('dc'))
  await s.getState().openProject('/p/demo.project.toml')
  expect(s.getState().running).toBeNull()
  expect(s.getState().phase).toBeNull()
  release(); await run
  expect(s.getState().phase).toBeNull()
})

test('board display flags: traces over the heatmap and the threshold contour default on; setView toggles them', () => {
  expect(s.getState().view).toMatchObject({ tracesOverHeat: true, contour: true })
  s.getState().setView({ tracesOverHeat: false })
  expect(s.getState().view).toMatchObject({ tracesOverHeat: false, contour: true, dimUnselected: true })
  s.getState().setView({ contour: false })
  expect(s.getState().view).toMatchObject({ tracesOverHeat: false, contour: false })
})

// Task 17: restart ordering, board-file watching
test('restart re-opens the project', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const c2 = new FakeClient(); script(c2)
  await s.getState().restartEngine(c2.asClient())
  expect(c2.last('board.open').params).toEqual({ path: '/p/demo.kicad_pcb' })
  expect(s.getState().project!.boardPath).toBe('/p/demo.kicad_pcb')
})

test('restart closes the old client before the new one is used (R43)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const order: string[] = []
  const close = client.close.bind(client)
  client.close = (r?: string) => { order.push('old closed'); close(r) }
  const c2 = new FakeClient(); script(c2)
  const orig = c2.call.bind(c2)
  c2.call = (async (m: string, p: unknown) => { order.push(`new ${m}`); return orig(m, p) }) as typeof c2.call
  await s.getState().restartEngine(c2.asClient())
  expect(order[0]).toBe('old closed')
  expect(order).toContain('new board.open')
  // closing the old client during a restart is not reported as the engine stopping
  expect(s.getState().engine.status).toBe('ready')
  expect(s.getState().log.some(l => /engine stopped/.test(l.text))).toBe(false)
})

test('opening a project watches its board file; a change marks results stale with the on-disk cause', async () => {
  let fire: () => void = () => {}
  const stop = vi.fn()
  platform.watchFile = async (path, cb) => { watched.push(path); fire = cb; return stop }
  const watched: string[] = []
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  expect(watched).toEqual(['/p/demo.kicad_pcb'])
  fire()
  expect(s.getState().dc.stale).toBe(true)
  expect(s.getState().staleBanner).toBe(true)
  expect(s.getState().staleReason).toBe('disk')
  await s.getState().openBoard('/p/other.kicad_pcb')
  expect(stop).toHaveBeenCalled() // the previous watch is released
  expect(watched).toEqual(['/p/demo.kicad_pcb', '/p/other.kicad_pcb'])
})

// ---- Fix round 1: a changed board file is re-opened before anything runs on it ----------------------------------------
const boardV2 = {
  ...board, board_id: 'b2', nets: ['GND', 'VDD', 'NEW_NET'],
  footprints: [{ ref: 'U1', value: '', lib_id: '', layer: 'F.Cu', at_mm: [0, 0], angle_deg: 0, bbox_mm: [0, 0, 1, 1] }],
}
/** The board file changes on disk: the engine caches parsed boards by id, so a second `board.open` returns a new id. */
async function diskChange(fire: () => void) {
  client.on('board.open', boardV2)
  fire()
}
function watchable() {
  const w = { fire: () => {} }
  platform.watchFile = async (_p, cb) => { w.fire = cb; return () => {} }
  return w
}
const order = (c: FakeClient) => c.calls.map(x => x.method)

test('Re-solve after a disk change re-opens the board first and solves the new copper, not the cached old board', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runAll()
  expect(client.last('dc.run').params.board_id).toBe('b1')
  const before = s.getState().geometry
  await diskChange(w.fire)
  expect(s.getState().staleReason).toBe('disk'); expect(s.getState().dc.stale).toBe(true)
  await s.getState().runAll()
  const o = order(client)
  const reopen = o.lastIndexOf('board.open')
  expect(reopen).toBeGreaterThan(o.indexOf('dc.run')) // after the first solve ...
  expect(reopen).toBeLessThan(o.lastIndexOf('dc.run')) // ... and before the second
  expect(client.last('dc.run').params.board_id).toBe('b2')
  expect(client.last('pdn.start').params.board_id).toBe('b2')
  expect(client.last('nets.classify').params.board_id).toBe('b2')
  const st = s.getState()
  expect(st.project!.board.board_id).toBe('b2')
  expect(st.geometry).not.toBe(before)
  expect(st.dc.stale).toBe(false); expect(st.pdn.stale).toBe(false); expect(st.staleBanner).toBe(false)
  expect(st.dc.forGeometry).toBe(st.geometry) // the result is for the geometry on screen
  // one re-open per change, not one per run
  await s.getState().runAll()
  expect(client.count('board.open')).toBe(1)
})

test('a single DC or PDN run after a disk change re-opens first too', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  await diskChange(w.fire)
  await s.getState().runPdn()
  expect(order(client).lastIndexOf('board.open')).toBeLessThan(order(client).lastIndexOf('pdn.start'))
  expect(client.last('pdn.start').params.board_id).toBe('b2')
  await diskChange(w.fire)
  client.on('board.open', { ...boardV2, board_id: 'b3' })
  await s.getState().runDc()
  expect(client.last('dc.run').params.board_id).toBe('b3')
})

test('export after a disk change re-opens the board before the DC re-run and the export', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  await diskChange(w.fire)
  await s.getState().exportReport('html')
  const o = order(client)
  const reopen = o.lastIndexOf('board.open')
  expect(reopen).toBeGreaterThan(o.indexOf('dc.run'))
  expect(reopen).toBeLessThan(o.lastIndexOf('dc.run'))
  expect(reopen).toBeLessThan(o.lastIndexOf('report.export'))
  expect(client.last('report.export').params.board_id).toBe('b2')
  expect(s.getState().dc.stale).toBe(false)
})

test('re-opening after a disk change keeps rails, overrides and unsaved edits and drops what the new board lacks', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  s.getState().updateRail(0, { voltage: 0.9 })
  await s.getState().overrideClass('GND', 'power')
  s.getState().select('net', SPECIAL); s.getState().select('net', 'VDD', { add: true })
  s.getState().select('part', 'U9', { add: true }); s.getState().select('part', 'U1', { add: true })
  s.getState().select('zone', 'In2.Cu:0', { add: true }); s.getState().select('via', '3', { add: true })
  s.getState().addProbe('In2.Cu', 1, 1); s.getState().addProbe('In7.Cu', 2, 2)
  await diskChange(w.fire)
  await s.getState().runDc()
  const st = s.getState()
  expect(st.project!.rails[0].voltage).toBe(0.9)
  expect(st.project!.overrides).toEqual({ GND: 'power' })
  expect(st.project!.dirty).toBe(true)
  expect(client.last('board.open').params).toEqual({ path: '/p/demo.kicad_pcb' })
  expect(client.last('nets.classify').params).toMatchObject({ board_id: 'b2', overrides: { GND: 'power' } })
  expect(client.count('project.open')).toBe(1) // not re-read: unsaved edits stay
  expect(st.selection.nets).toEqual(['VDD']) // the special-character net is gone from the new board
  expect(st.selection.parts).toEqual(['U1'])
  expect(st.selection.zones).toEqual([]); expect(st.selection.vias).toEqual([]) // positional ids mean nothing on new geometry
  expect(st.probes.map(p => p.layer)).toEqual(['In2.Cu'])
})

test('a board that cannot be re-opened runs nothing, says so, and stays stale', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  client.fail('board.open', 1001, 'cannot read board')
  w.fire()
  const runs = client.count('dc.run')
  await s.getState().runAll()
  expect(client.count('dc.run')).toBe(runs)
  expect(s.getState().dc.stale).toBe(true); expect(s.getState().staleBanner).toBe(true)
  expect(s.getState().running).toBeNull()
  expect(s.getState().log.some(l => l.level === 'error' && /cannot read board/.test(l.text))).toBe(true)
  // the next attempt tries again
  client.on('board.open', boardV2)
  await s.getState().runDc()
  expect(client.last('dc.run').params.board_id).toBe('b2')
})

test('a second disk change while a run is in progress leaves the result stale', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  client.on('dc.result', () => { w.fire(); return dcWire })
  await s.getState().runDc()
  expect(s.getState().dc.stale).toBe(true)
  expect(s.getState().staleBanner).toBe(true)
})

test('a disk change that arrives while the restart re-opens the board is not lost: the next Re-solve re-opens again', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const c2 = new FakeClient(); script(c2)
  c2.on('board.open', () => { w.fire(); return board }) // the file changes while the new engine parses it
  await s.getState().restartEngine(c2.asClient())
  expect(s.getState().staleReason).toBe('disk')
  c2.on('board.open', boardV2)
  const before = c2.count('board.open')
  await s.getState().runDc()
  expect(c2.count('board.open')).toBe(before + 1) // re-opened before the solve
  expect(order(c2).indexOf('dc.run', before)).toBeGreaterThan(order(c2).lastIndexOf('board.open'))
})

test('a failed restart re-open keeps a pending disk change armed', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  s.getState().select('zone', 'F.Cu#0') // positional ids are dropped only by a re-open that knows the file changed
  w.fire()
  client.close()
  const c2 = new FakeClient(); script(c2)
  c2.on('board.open', () => { throw new Error('parse failed') })
  await expect(s.getState().restartEngine(c2.asClient())).rejects.toThrow('parse failed')
  expect(s.getState().selection.zones).toEqual(['F.Cu#0']) // the failed re-open changed nothing
  const c3 = new FakeClient(); script(c3)
  await s.getState().restartEngine(c3.asClient())
  expect(c3.count('board.open')).toBe(1)
  // the flag survived the failure, so this re-open was the "changed on disk" one: the zone id of the old file is gone
  expect(s.getState().selection.zones).toEqual([])
  c3.on('board.open', boardV2)
  await s.getState().runDc()
  expect(c3.count('board.open')).toBe(1) // the successful restart parsed the file; nothing left pending
})

// ---- restart is single-flight ------------------------------------------------------------------------------------------
test('two concurrent restarts spawn one engine', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const c2 = new FakeClient(); script(c2); c2.on('engine.version', { version: '0.2.0' })
  let release: () => void = () => {}
  const gate = new Promise<void>(r => { release = r })
  const create = vi.fn(async () => { await gate; return c2.asClient() })
  const a = s.getState().restart(create)
  const b = s.getState().restart(create)
  release()
  await Promise.all([a, b])
  expect(create).toHaveBeenCalledTimes(1)
  expect(c2.count('board.open')).toBe(1)
  expect(s.getState().engine).toEqual({ status: 'ready', version: '0.2.0' })
  // after it has finished, a later restart is a new one
  const c3 = new FakeClient(); script(c3)
  await s.getState().restart(async () => c3.asClient())
  expect(c3.count('board.open')).toBe(1)
})

test('a failed restart is logged, leaves the status stopped, and allows the next attempt', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  client.close()
  const create = vi.fn(async () => { throw new Error('Engine could not start: no such file') })
  await expect(s.getState().restart(create)).rejects.toThrow('Engine could not start')
  expect(s.getState().engine.status).toBe('stopped')
  expect(s.getState().log.some(l => l.level === 'error' && /Engine could not start: no such file/.test(l.text))).toBe(true)
  const c2 = new FakeClient(); script(c2); c2.on('engine.version', { version: '0.1.0' })
  await s.getState().restart(async () => c2.asClient())
  expect(s.getState().engine.status).toBe('ready')
})

test('the old engine closing during a restart is not reported as a stop of the new engine', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const c2 = new FakeClient(); script(c2); c2.on('engine.version', { version: '0.1.0' })
  const create = async () => { client.close('engine exited (code 0)'); return c2.asClient() } // the old exit arrives mid-restart
  await s.getState().restart(create)
  expect(s.getState().engine.status).toBe('ready')
  expect(s.getState().log.some(l => /engine stopped/.test(l.text))).toBe(false)
})

// ---- Final fix wave: open, restart, version, disk change ---------------------------------------------------------------

test('a failed open changes nothing: the open project, its geometry, results and board watch stay, and runs stay current (I1)', async () => {
  const w = { fire: () => {} }
  const stop = vi.fn()
  platform.watchFile = async (_p, cb) => { w.fire = cb; return stop }
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  const before = s.getState()
  client.fail('project.open', 1002, 'no such file')
  await expect(s.getState().openProject('/p/missing.project.toml')).rejects.toThrow('no such file')
  let st = s.getState()
  expect(st.project).toBe(before.project); expect(st.geometry).toBe(before.geometry); expect(st.classes).toBe(before.classes)
  expect(st.dc.result).toBe(before.dc.result); expect(st.dc.stale).toBe(false); expect(st.staleBanner).toBe(false)
  expect(stop).not.toHaveBeenCalled()
  // a board that opens but whose layers fail to load: the same, and the engine drops the half-opened board
  client.on('board.open', { ...board, board_id: 'b9' })
  client.on('board.geometry', (p: any) => { if (p.board_id === 'b9') throw new EngineError(1001, 'bad layer'); return geom(p.layer) })
  await expect(s.getState().openBoard('/p/broken.kicad_pcb')).rejects.toThrow('bad layer')
  st = s.getState()
  expect(st.project).toBe(before.project); expect(st.geometry).toBe(before.geometry); expect(st.dc.result).toBe(before.dc.result)
  expect(client.last('board.close').params).toEqual({ board_id: 'b9' })
  expect(stop).not.toHaveBeenCalled()
  expect(st.log.filter(l => l.level === 'error').map(l => l.text)).toEqual(['open project: no such file', 'open board: bad layer'])
  // the old project is still watched and still solves on its own board
  w.fire()
  expect(s.getState().dc.stale).toBe(true); expect(s.getState().staleReason).toBe('disk')
})

test('a successful open or re-open closes the board it replaced in the engine; the same id is kept (I14)', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  expect(client.count('board.close')).toBe(0)
  await diskChange(w.fire) // the file changed: re-opened as b2 before the solve
  await s.getState().runDc()
  expect(client.last('board.close').params).toEqual({ board_id: 'b1' })
  const o = order(client)
  expect(o.lastIndexOf('board.close')).toBeGreaterThan(o.lastIndexOf('nets.classify')) // only once the new board is loaded
  expect(o.lastIndexOf('board.close')).toBeLessThan(o.lastIndexOf('dc.run'))
  client.on('board.open', { ...board, board_id: 'b3' })
  await s.getState().openBoard('/p/other.kicad_pcb')
  expect(client.last('board.close').params).toEqual({ board_id: 'b2' })
  await s.getState().openBoard('/p/other.kicad_pcb') // the same content: the same id, nothing to close
  expect(client.count('board.close')).toBe(2)
  // a restarted engine never had the old process's ids
  client.close()
  const c2 = new FakeClient(); script(c2)
  await s.getState().restartEngine(c2.asClient())
  expect(c2.count('board.close')).toBe(0)
})

test('opening shows the Opening phase until the board is loaded or the open fails, re-opens from disk included (I3)', async () => {
  let release!: () => void
  client.on('project.open', () => new Promise(res => {
    release = () => res({ path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  }))
  expect(s.getState().opening).toBe(false)
  const p = s.getState().openProject('/p/demo.project.toml')
  await vi.waitFor(() => expect(client.count('project.open')).toBe(1))
  expect(s.getState().opening).toBe(true)
  release(); await p
  expect(s.getState().opening).toBe(false)
  client.fail('project.open', 1002, 'nope')
  await expect(s.getState().openProject('/p/x.project.toml')).rejects.toThrow('nope')
  expect(s.getState().opening).toBe(false)
  const w = watchable()
  script(client)
  await s.getState().openProject('/p/demo.project.toml')
  const seen: boolean[] = []
  client.on('board.open', () => { seen.push(s.getState().opening); return boardV2 })
  w.fire()
  await s.getState().runDc()
  expect(seen).toEqual([true]); expect(s.getState().opening).toBe(false)
})

test('a slow engine.version keeps Starting past the old 15 s; a late answer after the timeout restores Ready (I12)', async () => {
  vi.useFakeTimers()
  try {
    let answer!: (v: unknown) => void
    client.on('engine.version', () => new Promise(res => { answer = res }))
    const f = s.getState().fetchEngineVersion()
    await vi.advanceTimersByTimeAsync(20_000)
    expect(s.getState().engine.status).toBe('starting')
    await vi.advanceTimersByTimeAsync(45_000)
    await f // the wait ends at the timeout: a restart that awaits it is not held forever
    expect(s.getState().engine.status).toBe('stopped')
    expect(s.getState().log.some(l => l.level === 'error' && /did not answer engine\.version/.test(l.text))).toBe(true)
    answer({ version: '0.1.0' })
    await vi.advanceTimersByTimeAsync(0)
    expect(s.getState().engine).toEqual({ status: 'ready', version: '0.1.0' })
    expect(s.getState().log.some(l => l.level === 'info' && /answered late/.test(l.text))).toBe(true)
  } finally { vi.useRealTimers() }
})

test('restart closes the old client before it creates the new engine (I16)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  const seq: string[] = []
  const close = client.close.bind(client)
  client.close = (r?: string) => { seq.push('old closed'); close(r) }
  const c2 = new FakeClient(); script(c2); c2.on('engine.version', { version: '0.1.0' })
  await s.getState().restart(async () => { seq.push('create'); return c2.asClient() })
  expect(seq).toEqual(['old closed', 'create'])
  expect(s.getState().engine).toEqual({ status: 'ready', version: '0.1.0' })
  expect(s.getState().log.some(l => /engine stopped/.test(l.text))).toBe(false)
})

test('Restart while a run is in progress stops the run: its call rejects, R12 clears the result, the new engine re-opens (I6)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  expect(s.getState().dc.result).toBeDefined()
  client.on('dc.result', () => new Promise(() => {})) // a run that never ends
  const run = s.getState().runDc()
  await vi.waitFor(() => expect(s.getState().phase).toBe('dc'))
  const c2 = new FakeClient(); script(c2); c2.on('engine.version', { version: '0.1.0' })
  await s.getState().restart(async () => c2.asClient())
  await run
  const st = s.getState()
  expect(st.running).toBeNull(); expect(st.phase).toBeNull()
  expect(st.dc.result).toBeUndefined(); expect(st.dc.error).toBe('stopped by the engine restart')
  expect(st.engine).toEqual({ status: 'ready', version: '0.1.0' })
  expect(c2.count('board.open')).toBe(1)
  expect(st.log.some(l => l.level === 'info' && l.text === 'Stopping the run in progress and restarting the engine')).toBe(true)
  expect(st.log.some(l => l.level === 'error')).toBe(false)
  await s.getState().runDc() // the new engine runs
  expect(c2.count('dc.run')).toBe(1); expect(s.getState().dc.result).toBeDefined()
})

test('a disk change with no results is not silent: the reload banner shows, and Reload re-opens the board (I17)', async () => {
  const w = watchable()
  await s.getState().openProject('/p/demo.project.toml')
  const before = s.getState().geometry
  expect(diskReloadShown(s.getState())).toBe(false)
  await diskChange(w.fire)
  expect(staleResultShown(s.getState())).toBe(false)
  expect(diskReloadShown(s.getState())).toBe(true)
  await s.getState().reloadBoard()
  const st = s.getState()
  expect(st.project!.board.board_id).toBe('b2'); expect(st.geometry).not.toBe(before)
  expect(diskReloadShown(st)).toBe(false); expect(staleResultShown(st)).toBe(false)
  expect(client.count('dc.run')).toBe(0) // a reload solves nothing
  await s.getState().runDc()
  expect(client.count('board.open')).toBe(1) // nothing left pending
  // with a result, the stale banner (Re-solve) speaks for the change instead
  await diskChange(w.fire)
  expect(staleResultShown(s.getState())).toBe(true); expect(diskReloadShown(s.getState())).toBe(false)
})

// ---- Final fix wave, I8: multi-rail projects ---------------------------------------------------------------------------

const railB: Rail = { net: 'DDR_DQ1', voltage: 1.2, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 2 }] }
async function openTwoRails() {
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail, railB], overrides: {} })
  await s.getState().openProject('/p/demo.project.toml')
}

test('switching rails switches the rail the runs use and the results shown; a result never shows for another rail (I8)', async () => {
  await openTwoRails()
  await s.getState().runAll()
  const a = { dc: s.getState().dc.result, pdn: s.getState().pdn.result }
  expect(client.last('dc.run').params.rail.net).toBe('VDD')
  expect(s.getState().dc.forRail).toEqual(rail); expect(s.getState().pdn.forRail).toEqual(rail)
  s.getState().setCursorF(1e6)
  await vi.waitFor(() => expect(s.getState().planemap).toBeDefined())
  s.getState().setActiveRail(1)
  let st = s.getState()
  expect(st.activeRail).toBe(1)
  expect(st.dc.result).toBeUndefined(); expect(st.pdn.result).toBeUndefined() // rail A's results are not rail B's
  expect(st.planemap).toBeUndefined(); expect(st.cursorF).toBeUndefined()
  expect(st.staleBanner).toBe(false)
  await s.getState().runDc()
  expect(client.last('dc.run').params.rail.net).toBe('DDR_DQ1')
  const b = s.getState().dc.result
  expect(b).toBeDefined(); expect(b).not.toBe(a.dc); expect(s.getState().dc.forRail).toEqual(railB)
  s.getState().setActiveRail(0)
  st = s.getState()
  expect(st.dc.result).toBe(a.dc); expect(st.pdn.result).toBe(a.pdn); expect(st.dc.forRail).toEqual(rail)
  s.getState().setActiveRail(1)
  expect(s.getState().dc.result).toBe(b); expect(s.getState().pdn.result).toBeUndefined()
})

test('stale is per rail: editing rail B leaves rail A current; a board change makes every rail stale (I8)', async () => {
  await openTwoRails()
  await s.getState().runDc()
  s.getState().setActiveRail(1)
  await s.getState().runDc()
  s.getState().setActiveRail(0)
  s.getState().updateRail(1, { voltage: 1.1 }) // an edit of the rail not shown
  expect(s.getState().dc.stale).toBe(false); expect(s.getState().staleBanner).toBe(false)
  s.getState().setActiveRail(1)
  expect(s.getState().dc.stale).toBe(true); expect(staleResultShown(s.getState())).toBe(true)
  s.getState().setActiveRail(0)
  expect(staleResultShown(s.getState())).toBe(false)
  s.getState().markBoardChanged('disk')
  expect(s.getState().dc.stale).toBe(true)
  s.getState().setActiveRail(1)
  expect(s.getState().dc.stale).toBe(true)
  // a re-solve on rail B clears rail B only
  await s.getState().runDc()
  expect(s.getState().dc.stale).toBe(false)
  s.getState().setActiveRail(0)
  expect(s.getState().dc.stale).toBe(true); expect(staleResultShown(s.getState())).toBe(true)
})

test('rails cannot be switched, added or removed while a run is in progress (I8)', async () => {
  await openTwoRails()
  let release!: () => void
  client.on('dc.result', () => new Promise(res => { release = () => res(dcWire) }))
  const run = s.getState().runDc()
  await vi.waitFor(() => expect(s.getState().phase).toBe('dc'))
  s.getState().setActiveRail(1); s.getState().addRail(); s.getState().removeRail(0)
  expect(s.getState().activeRail).toBe(0); expect(s.getState().project!.rails).toHaveLength(2)
  release(); await run
  expect(s.getState().dc.forRail).toEqual(rail)
})

test('Add rail adds a rail for a power net no rail uses and shows it; Remove rail removes the shown rail (I8)', async () => {
  await s.getState().openProject('/p/demo.project.toml')
  await s.getState().runDc()
  const a = s.getState().dc.result
  s.getState().removeRail(0) // the last rail stays
  expect(s.getState().project!.rails).toHaveLength(1)
  await s.getState().overrideClasses({ DDR_DQ0: 'power', GND: 'power' }) // GND is the return net: not offered
  s.getState().addRail()
  let st = s.getState()
  expect(st.project!.rails).toHaveLength(2); expect(st.activeRail).toBe(1)
  expect(st.project!.rails[1]).toEqual({ net: 'DDR_DQ0', ref_net: 'GND', voltage: 0, source: { ref: '' }, sinks: [], gnd_in_budget: true, computed_mount_l: true })
  expect(st.dc.result).toBeUndefined(); expect(st.project!.dirty).toBe(true)
  s.getState().setView({ activeLayer: 'B.Cu' })
  s.getState().addRail() // no power net left: a rail without a net, which cannot run until one is chosen
  expect(s.getState().project!.rails[2].net).toBe('')
  expect(s.getState().view.activeLayer).toBe('B.Cu') // no net, no plane to show: the layer stays
  s.getState().removeRail(2)
  st = s.getState()
  expect(st.project!.rails.map(r => r.net)).toEqual(['VDD', 'DDR_DQ0']); expect(st.activeRail).toBe(1)
  s.getState().removeRail(1)
  st = s.getState()
  expect(st.project!.rails.map(r => r.net)).toEqual(['VDD']); expect(st.activeRail).toBe(0)
  expect(st.dc.result).toBe(a) // rail A's own result again
  // removing a rail before the shown one keeps the shown rail and its results
  s.getState().addRail(); await s.getState().runDc()
  const b = s.getState().dc.result
  s.getState().removeRail(0)
  expect(s.getState().activeRail).toBe(0); expect(s.getState().project!.rails[0].net).toBe('DDR_DQ0')
  expect(s.getState().dc.result).toBe(b)
})

test('Save writes every rail, and re-opening the project lists them (I8)', async () => {
  await openTwoRails()
  s.getState().setActiveRail(1)
  s.getState().updateRail(1, { voltage: 1.25 })
  await s.getState().saveProject()
  const saved = client.last('project.save').params
  expect(saved.rails).toEqual([rail, { ...railB, voltage: 1.25 }])
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: saved.rails, overrides: {} })
  await s.getState().openProject('/p/demo.project.toml')
  expect(s.getState().project!.rails.map(r => r.net)).toEqual(['VDD', 'DDR_DQ1'])
  expect(s.getState().activeRail).toBe(0)
})

test('a plane map asked for on one rail is dropped when the rail changes before it lands (I8)', async () => {
  await openTwoRails()
  let answer!: () => void
  client.on('pdn.planemap', (p: any) => new Promise(res => { answer = () => res({ f_hz: p.f_hz, x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2, z_ohm: b64([1, 2, 3, 4]), port_mm: [0, 0], z_port_ohm: 1 }) }))
  s.getState().setCursorF(1e6)
  await vi.waitFor(() => expect(client.count('pdn.planemap')).toBe(1))
  s.getState().setActiveRail(1)
  answer()
  await new Promise(r => setTimeout(r, 0))
  expect(s.getState().planemap).toBeUndefined()
})

describe('view3d slice', () => {
  test('defaults: whole active rail, all shown, nothing loaded', () => {
    const v = s.getState().view3d
    expect(v).toMatchObject({ rail: null, region: null, show: { current: true, return: true, loops: true }, returnMode: 'rail', peeled: [], scene: null, status: 'idle', stale: false })
    expect(v.zScale).toBeNull() // auto: the tab fills in defaultZScale(scene) when it draws
  })

  test('loadScene asks for the active rail and sets ready with a decoded scene', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    const v = s.getState().view3d
    expect(v.status).toBe('ready'); expect(v.error).toBeUndefined()
    expect(client.last('view3d.scene').params).toEqual({ board_id: 'b1', rail })
    const j = v.scene!.layers.flatMap(l => Object.values(l.nets)).map(n => n.j)
    expect(j.every(x => x === null)).toBe(true) // no DC job yet: geometry only
  })

  test('loadScene colours by the rail\'s kept DC job', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    await s.getState().loadScene()
    expect(client.last('view3d.scene').params.dc_job_id).toBe('j1')
    expect(s.getState().view3d.scene!.layers.some(l => Object.values(l.nets).some(n => n.j?.a_per_mm instanceof Float32Array))).toBe(true)
  })

  test('error 1006 sets the error text and code; the next success clears it', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.fail('view3d.scene', 1006, 'scene is 31.20 MB, over the 25 MB limit: pick a smaller region')
    await s.getState().loadScene()
    let v = s.getState().view3d
    expect(v.status).toBe('error'); expect(v.error).toContain('pick a smaller region'); expect(v.errorCode).toBe(1006); expect(v.scene).toBeNull()
    client.on('view3d.scene', (p: any) => fakeScene(p))
    await s.getState().loadScene()
    v = s.getState().view3d
    expect(v.status).toBe('ready'); expect(v.error).toBeUndefined(); expect(v.errorCode).toBeUndefined()
  })

  test('an evicted DC job (1004) is an error with its code', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    client.fail('view3d.scene', 1004, "job 'j1' result was evicted")
    await s.getState().loadScene()
    expect(s.getState().view3d).toMatchObject({ status: 'error', errorCode: 1004 })
  })

  test('loadScene is loading while the call is in flight; an older answer never replaces a newer one', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    const release: ((v: unknown) => void)[] = []
    client.on('view3d.scene', (p: any) => new Promise(res => release.push(() => res(fakeScene(p)))))
    const first = s.getState().loadScene()
    expect(s.getState().view3d.status).toBe('loading')
    s.getState().setView3d({ region: { x0: 0, y0: 0, x1: 2, y1: 2 } })
    release[1](undefined); await Promise.resolve(); await new Promise(r => setTimeout(r, 0))
    expect(s.getState().view3d.scene!.region_mm).toEqual([0, 0, 2, 2])
    release[0](undefined); await first
    expect(s.getState().view3d.scene!.region_mm).toEqual([0, 0, 2, 2])
    expect(s.getState().view3d.status).toBe('ready')
  })

  test('a region or rail change reloads the scene; other settings do not', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    const n = client.count('view3d.scene')
    s.getState().setView3d({ zScale: 12, show: { current: false, return: true, loops: true }, peeled: ['F.Cu'] })
    expect(client.count('view3d.scene')).toBe(n)
    s.getState().setView3d({ region: { x0: 1, y0: 2, x1: 3, y1: 4 } })
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
    expect(client.count('view3d.scene')).toBe(n + 1)
    expect(client.last('view3d.scene').params.region_mm).toEqual([1, 2, 3, 4])
    s.getState().setView3d({ rail: 'VDD' })
    expect(client.count('view3d.scene')).toBe(n + 2)
    expect(s.getState().project!.dirty).toBe(true)
  })

  test('the scene of a rail other than the active one names that rail and its own DC job', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    await s.getState().runDc() // VDD: j1
    s.getState().setActiveRail(1)
    await s.getState().runDc() // DDR_DQ0: j2
    s.getState().setView3d({ rail: 'VDD' })
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
    expect(client.last('view3d.scene').params).toMatchObject({ rail: { net: 'VDD' }, dc_job_id: 'j1' })
  })

  test('loadGndCombined adds every rail\'s current DC job once; the same jobs are not asked again', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    await s.getState().loadGndCombined()
    expect(client.count('dc.gnd_combined')).toBe(0)
    expect(s.getState().view3d.combinedError).toMatch(/run DC/)
    await s.getState().runDc() // VDD: j1
    s.getState().setActiveRail(1)
    await s.getState().runDc() // DDR_DQ0: j2
    await s.getState().loadGndCombined()
    expect(client.last('dc.gnd_combined').params).toEqual({ board_id: 'b1', job_ids: ['j1', 'j2'] })
    expect(s.getState().view3d.combined?.included).toBeDefined()
    expect(s.getState().view3d.combinedError).toBeUndefined()
    await s.getState().loadGndCombined()
    expect(client.count('dc.gnd_combined')).toBe(1)
  })

  test('loadGndCombined leaves out stale DC jobs and names them "stale: re-run"; editing another rail reloads the sum', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    await s.getState().runDc() // VDD: j1
    s.getState().setActiveRail(1)
    await s.getState().runDc() // DDR_DQ0: j2
    s.getState().setActiveRail(0)
    await s.getState().loadScene()
    s.getState().setView3d({ returnMode: 'all' })
    await vi.waitFor(() => expect(s.getState().view3d.combined).not.toBeNull())
    expect(client.last('dc.gnd_combined').params.job_ids).toEqual(['j1', 'j2'])
    expect(s.getState().view3d.combinedStale).toEqual([])
    s.getState().updateRail(1, { voltage: 1.1 }) // DDR_DQ0's result is stale now
    await vi.waitFor(() => expect(client.last('dc.gnd_combined').params.job_ids).toEqual(['j1']))
    await vi.waitFor(() => expect(s.getState().view3d.combinedStale).toEqual(['DDR_DQ0']))
    // every job stale: nothing to add, and the stale rails are still named
    s.getState().updateRail(0, { voltage: 0.9 })
    await vi.waitFor(() => expect(s.getState().view3d.combinedStale).toEqual(['VDD', 'DDR_DQ0']))
    expect(s.getState().view3d.combined).toBeNull()
  })

  test('Return "all rails" loads the combined return with the scene; a failure is kept as the reason', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    await s.getState().loadScene()
    client.fail('dc.gnd_combined', -32602, 'no return result')
    s.getState().setView3d({ returnMode: 'all' })
    await vi.waitFor(() => expect(s.getState().view3d.combinedError).toBe('no return result'))
    expect(s.getState().view3d.combined).toBeNull()
  })

  test('saveImage hands the PNG to the platform and logs where it went; without the capability it says so', async () => {
    const png = new Blob([], { type: 'image/png' })
    await s.getState().saveImage(png, 'VDD-3d.png')
    expect(s.getState().log.at(-1)?.text).toMatch(/not available/)
    const savePng = vi.fn(async () => '/out/VDD-3d.png')
    s = createAppStore(client.asClient(), { ...platform, savePng })
    await s.getState().saveImage(png, 'VDD-3d.png')
    expect(savePng).toHaveBeenCalledWith(png, 'VDD-3d.png')
    expect(s.getState().log.at(-1)?.text).toBe('3D view image saved: /out/VDD-3d.png')
  })

  test('openRegionIn3d stores the box, shows the 3D tab and loads the scene', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().openRegionIn3d({ x0: 5, y0: 6, x1: 7, y1: 8 })
    expect(s.getState().tab).toBe('view3d'); expect(s.getState().view3d.region).toEqual({ x0: 5, y0: 6, x1: 7, y1: 8 })
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
    expect(client.last('view3d.scene').params.region_mm).toEqual([5, 6, 7, 8])
  })

  test('a board change marks the scene stale like the DC result; a reload clears it', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    s.getState().markBoardChanged()
    expect(s.getState().view3d.stale).toBe(true); expect(s.getState().view3d.scene).not.toBeNull()
    await s.getState().loadScene()
    expect(s.getState().view3d.stale).toBe(false)
  })

  test('a DC run of the scene\'s rail reloads it with the new job; before any scene it does not', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    expect(client.count('view3d.scene')).toBe(0)
    await s.getState().loadScene()
    await s.getState().runDc()
    await vi.waitFor(() => expect(client.last('view3d.scene').params.dc_job_id).toBe('j2'))
  })

  test('project save and load keep view3d (no scene or status) and its unknown keys', async () => {
    client.on('project.open', {
      path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {},
      view3d: { rail: 'VDD', region_mm: [1, 2, 3, 4], z_scale: 6, show: { current: false }, return_mode: 'all', peeled: ['B.Cu'], notes_dismissed: ['VDD'] },
    })
    await s.getState().openProject('/p/demo.project.toml')
    const v = s.getState().view3d
    expect(v).toMatchObject({ rail: 'VDD', region: { x0: 1, y0: 2, x1: 3, y1: 4 }, zScale: 6, show: { current: false, return: true, loops: true }, returnMode: 'all', peeled: ['B.Cu'] })
    expect(v.extra.notes_dismissed).toEqual(['VDD'])
    await s.getState().loadScene()
    await s.getState().saveProject()
    const saved = client.last('project.save').params.view3d
    expect(saved).toEqual({ rail: 'VDD', region_mm: [1, 2, 3, 4], z_scale: 6, show: { current: false, return: true, loops: true }, return_mode: 'all', peeled: ['B.Cu'], notes_dismissed: ['VDD'] })
  })

  test('a whole-rail view of the active rail saves no rail, region or z_scale key (TOML has no null)', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    expect(s.getState().view3d.extra).toEqual({})
    s.getState().setView3d({ peeled: ['F.Cu'] })
    await s.getState().saveProject()
    const saved = client.last('project.save').params.view3d
    expect(saved).not.toHaveProperty('rail'); expect(saved).not.toHaveProperty('region_mm'); expect(saved).not.toHaveProperty('z_scale')
    expect(saved.peeled).toEqual(['F.Cu'])
    expect(Object.values(saved).includes(null)).toBe(false)
  })

  test('an old project (no [view3d] table) left at the defaults saves no [view3d] table', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    await s.getState().saveProject()
    expect(client.last('project.save').params).not.toHaveProperty('view3d')
  })

  test('a set z scale is saved; unknown keys alone still write the table', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().setView3d({ zScale: 5 })
    await s.getState().saveProject()
    expect(client.last('project.save').params.view3d.z_scale).toBe(5)
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail], overrides: {}, view3d: { notes_dismissed: ['VDD'] } })
    await s.getState().openProject('/p')
    await s.getState().saveProject()
    expect(client.last('project.save').params.view3d).toMatchObject({ notes_dismissed: ['VDD'] })
    expect(client.last('project.save').params.view3d).not.toHaveProperty('z_scale')
  })

  test('a patch that changes nothing does not mark the project dirty or reload', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    const n = client.count('view3d.scene')
    s.getState().setView3d({ rail: null, region: null, zScale: null, show: { current: true, return: true, loops: true }, returnMode: 'rail', peeled: [] })
    expect(s.getState().project!.dirty).toBe(false)
    expect(client.count('view3d.scene')).toBe(n)
    s.getState().setView3d({ peeled: ['F.Cu'] })
    expect(s.getState().project!.dirty).toBe(true)
  })

  test('a DC result of a board since re-opened (new board_id) is never sent: the scene shows geometry, no error', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    await s.getState().loadScene()
    expect(client.last('view3d.scene').params.dc_job_id).toBe('j1')
    // the engine refuses a job of another board
    client.on('view3d.scene', (p: any) => {
      if (p.dc_job_id && p.board_id !== 'b1') throw new EngineError(-32602, `dc_job_id '${p.dc_job_id}' is of another board`)
      return fakeScene(p)
    })
    client.on('board.open', { ...board, board_id: 'b2' })
    s.getState().markBoardChanged('disk')
    await s.getState().reloadBoard()
    expect(s.getState().project!.board.board_id).toBe('b2')
    s.getState().setView3d({ region: { x0: 1, y0: 1, x1: 9, y1: 9 } })
    await vi.waitFor(() => expect(s.getState().view3d.status).not.toBe('loading'))
    const v = s.getState().view3d
    expect(v.status).toBe('ready'); expect(v.error).toBeUndefined()
    expect(client.last('view3d.scene').params).not.toHaveProperty('dc_job_id')
    expect(client.last('view3d.scene').params.board_id).toBe('b2')
    expect(v.forJob).toBeUndefined()
  })

  test('a board edit keeps the scene\'s currents stale across a reload (greyed, geometry still shown) until DC runs again', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    await s.getState().loadScene()
    expect(s.getState().view3d).toMatchObject({ stale: false, forJob: 'j1' })
    s.getState().markBoardChanged('edit')
    await s.getState().loadScene()
    expect(s.getState().view3d).toMatchObject({ status: 'ready', stale: true, forJob: 'j1' })
    await s.getState().runDc()
    await vi.waitFor(() => expect(s.getState().view3d.forJob).toBe('j2'))
    expect(s.getState().view3d.stale).toBe(false)
  })

  test('an evicted DC job (1004): the scene is fetched again without it, geometry shows and the tab is told to run DC again', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    client.on('view3d.scene', (p: any) => {
      if (p.dc_job_id) throw new EngineError(1004, `job '${p.dc_job_id}' result was evicted`)
      return fakeScene(p)
    })
    const n = client.count('view3d.scene')
    await s.getState().loadScene()
    expect(client.count('view3d.scene')).toBe(n + 2)
    expect(client.last('view3d.scene').params).not.toHaveProperty('dc_job_id')
    const v = s.getState().view3d
    expect(v.status).toBe('ready'); expect(v.scene).not.toBeNull(); expect(v.forJob).toBeUndefined()
    expect(v.errorCode).toBe(1004); expect(v.error).toContain('run DC again')
  })

  test('opening another project resets the slice to that project\'s view3d', async () => {
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail], overrides: {}, view3d: { z_scale: 3 } })
    await s.getState().openProject('/p')
    await s.getState().loadScene()
    client.on('project.open', { path: '/q', board_path: '/b', board, rails: [rail], overrides: {}, view3d: null })
    await s.getState().openProject('/q')
    expect(s.getState().view3d).toMatchObject({ zScale: null, scene: null, status: 'idle', region: null, extra: {} })
  })
})

describe('view3d and rail edits', () => {
  test('the scene keeps the rail settings it was loaded for', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    expect(s.getState().view3d.forRail).toEqual(rail)
  })

  test('editing a setting of the scene\'s rail marks its currents stale without a reload', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    await s.getState().loadScene()
    expect(s.getState().view3d.stale).toBe(false)
    const n = client.count('view3d.scene')
    s.getState().updateRail(0, { voltage: 0.9 })
    expect(s.getState().view3d.stale).toBe(true)
    expect(client.count('view3d.scene')).toBe(n)
    await s.getState().loadScene() // a reload (another region, say) keeps them greyed: the DC result is still stale
    expect(s.getState().view3d).toMatchObject({ stale: true, forJob: 'j1' })
  })

  test('changing the scene rail\'s ref_net reloads it with the new reference', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().loadScene()
    s.getState().updateRail(0, { ref_net: 'DDR_DQ1' })
    await vi.waitFor(() => expect(client.last('view3d.scene').params.rail.ref_net).toBe('DDR_DQ1'))
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
    expect(s.getState().view3d.forRail?.ref_net).toBe('DDR_DQ1')
  })

  test('renaming the net of the rail the view names rewrites view3d.rail and reloads', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    s.getState().setView3d({ rail: 'DDR_DQ0' })
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
    s.getState().updateRail(1, { net: 'DDR_DQ1' })
    expect(s.getState().view3d.rail).toBe('DDR_DQ1')
    await vi.waitFor(() => expect(client.last('view3d.scene').params.rail.net).toBe('DDR_DQ1'))
    await vi.waitFor(() => expect(s.getState().view3d.status).toBe('ready'))
  })

  test('editing another rail leaves the scene alone', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    await s.getState().loadScene()
    const n = client.count('view3d.scene')
    s.getState().updateRail(1, { voltage: 1.2 })
    s.getState().updateRail(1, { net: 'DDR_DQ1' })
    expect(s.getState().view3d.stale).toBe(false)
    expect(client.count('view3d.scene')).toBe(n)
  })
})

describe('fake dc.gnd_combined', () => {
  test('combines the jobs of every rail solved (two rails: both included)', async () => {
    const r2: Rail = { ...rail, net: 'DDR_DQ0' }
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    await s.getState().runDc() // VDD: j1
    s.getState().setActiveRail(1)
    await s.getState().runDc() // DDR_DQ0: j2
    const g = await client.asClient().gndCombined('b1', ['j1', 'j2', 'j9'])
    expect(g.included).toEqual(['VDD', 'DDR_DQ0'])
    expect(g.skipped).toEqual([{ rail: 'j9', reason: 'unknown job id' }])
  })
})

describe('rail switches gnd_in_budget / computed_mount_l', () => {
  test('a board opened as a new project gets both switches on', async () => {
    await s.getState().openBoard('/p/b.kicad_pcb')
    expect(s.getState().project!.rails[0]).toMatchObject({ gnd_in_budget: true, computed_mount_l: true })
  })

  test('a rail added in the app gets both switches on', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().addRail()
    expect(s.getState().project!.rails[1]).toMatchObject({ gnd_in_budget: true, computed_mount_l: true })
  })

  test('a loaded project without the switches keeps them off and saves them off', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    const r = s.getState().project!.rails[0]
    expect(r.gnd_in_budget).toBeUndefined(); expect(r.computed_mount_l).toBeUndefined()
    await s.getState().runDc()
    expect(client.last('dc.run').params.rail).toEqual(rail)
    await s.getState().saveProject()
    expect(client.last('project.save').params.rails[0]).toEqual(rail)
  })
})

describe('dc.progress phases', () => {
  test('rail and return progress are kept apart, so the rail count never jumps', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    let seen: (number | undefined)[] = []
    const unsub = s.subscribe(st => { seen.push(st.dc.progress?.step) })
    client.on('dc.result', (p: any) => {
      client.emitProgress({ job_id: p.job_id, phase: 'rail', step: 1, steps: 3, h: 4e-4 })
      client.emitProgress({ job_id: p.job_id, phase: 'rail', step: 2, steps: 3, h: 2e-4 })
      client.emitProgress({ job_id: p.job_id, phase: 'return', step: 1, steps: 2, h: 4e-4 })
      client.emitProgress({ job_id: p.job_id, phase: 'return', step: 2, steps: 2, h: 2e-4 })
      expect(s.getState().dc.progress).toMatchObject({ phase: 'rail', step: 2, steps: 3 })
      expect(s.getState().dc.returnProgress).toMatchObject({ phase: 'return', step: 2, steps: 2 })
      return fakeDcResult()
    })
    await s.getState().runDc()
    unsub()
    seen = seen.filter(x => x !== undefined)
    expect(seen.every((x, i) => i === 0 || x! >= seen[i - 1]!)).toBe(true)
    const lines = s.getState().log.map(l => l.text)
    expect(lines).toContain('DC step 2/3 · h 0.20 mm')
    expect(lines).toContain('DC GND return step 2/2 · h 0.20 mm')
  })

  test('the next run starts with no return progress', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.on('dc.result', (p: any) => { client.emitProgress({ job_id: p.job_id, phase: 'return', step: 1, steps: 2, h: 4e-4 }); return dcWire })
    await s.getState().runDc()
    expect(s.getState().dc.returnProgress).toBeDefined()
    let atStart: unknown = 'unset'
    client.on('dc.run', (_p: any) => { atStart = s.getState().dc.returnProgress; return { job_id: 'jx' } })
    await s.getState().runDc()
    expect(atStart).toBeUndefined()
  })
})

describe('dc.result return fields', () => {
  test('runDc decodes the return block and keeps return_error, budget_mode and load_total_v', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    const w = fakeDcResult()
    client.on('dc.result', w)
    await s.getState().runDc()
    const r = s.getState().dc.result!
    expect(r.return!.j[0]).toBeInstanceOf(Float32Array); expect(r.return!.net).toBe('GND')
    expect(r.budget_mode).toBe('rail+return'); expect(r.load_total_v).toEqual(w.load_total_v); expect(r.return_error).toBeNull()
  })
})

describe('one-time note for a project saved before the rail switches', () => {
  const r2: Rail = { ...rail, net: 'DDR_DQ0', gnd_in_budget: true, computed_mount_l: true }
  const zWire = (peak: number) => ({ ...pdnWire, f: [1e6, 1e7, 1e9], z: [peak / 2, peak, 9], f_max: 1e8 })

  test('lists the rails with a switch off when the project opens; a new board has none', async () => {
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [rail, r2], overrides: {} })
    await s.getState().openProject('/p')
    expect(s.getState().switchNote).toEqual(['VDD'])
    await s.getState().openBoard('/p/b.kicad_pcb')
    expect(s.getState().switchNote).toEqual([])
  })

  test('dismissing stores the rails in the project [view3d] notes_dismissed and the note does not come back', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().dismissSwitchNote()
    expect(s.getState().switchNote).toEqual([])
    expect(s.getState().view3d.extra.notes_dismissed).toEqual(['VDD'])
    expect(s.getState().project!.dirty).toBe(true)
    await s.getState().saveProject()
    const saved = client.last('project.save').params.view3d
    expect(saved.notes_dismissed).toEqual(['VDD'])
    client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {}, view3d: saved })
    await s.getState().openProject('/p/demo.project.toml')
    expect(s.getState().switchNote).toEqual([])
    expect(s.getState().view3d.extra.notes_dismissed).toEqual(['VDD'])
  })

  test('opening runs nothing: Compare runs DC with the GND return in the budget and PDN with computed mounts, leaving the rail as it is', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    expect(client.count('dc.run') + client.count('pdn.run')).toBe(0)
    expect(s.getState().switchCompare.VDD).toBeUndefined()
    client.on('dc.result', { ...fakeDcResult(), load_drops: { U1: 0.041, U5: 0.03 }, load_total_v: { U1: 0.058, U5: 0.05 } })
    client.on('pdn.run', (p: any) => zWire(p.rail.computed_mount_l ? 0.096 : 0.082))
    await s.getState().compareSwitches(0)
    expect(client.calls.filter(c => c.method === 'dc.run').map(c => c.params)).toEqual([{ board_id: expect.any(String), rail: { ...rail, gnd_in_budget: true }, transient: true }])
    expect(client.calls.filter(c => c.method === 'pdn.run').map(c => c.params.rail)).toEqual([rail, { ...rail, computed_mount_l: true }])
    expect(s.getState().switchCompare.VDD).toEqual({ dc: { railOnlyV: 0.041, railOnlyLoad: 'U1', withReturnV: 0.058, withReturnLoad: 'U1' }, pdn: { flatOhm: 0.082, computedOhm: 0.096 } })
    // the rail and its own results are untouched
    expect(s.getState().project!.rails[0]).toEqual(rail)
    expect(s.getState().dc.result).toBeUndefined(); expect(s.getState().pdn.result).toBeUndefined()
    expect(s.getState().running).toBeNull()
  })

  test("Compare reuses the rail's current flat PDN result and only solves what a switch that is off needs", async () => {
    client.on('project.open', { path: '/p', board_path: '/b', board, rails: [{ ...rail, gnd_in_budget: true }], overrides: {} })
    await s.getState().openProject('/p')
    client.on('pdn.run', (p: any) => zWire(p.rail.computed_mount_l ? 0.096 : 0.082))
    client.onPdn((p: any) => zWire(p.rail.computed_mount_l ? 0.096 : 0.082)) // the run on screen: flat
    await s.getState().runPdn()
    await s.getState().compareSwitches(0)
    expect(client.count('dc.run')).toBe(0)
    // Compare keeps using pdn.run, and only for the computed mounts: the flat result is the run's own
    expect(client.calls.filter(c => c.method === 'pdn.run').map(c => !!c.params.rail.computed_mount_l)).toEqual([true])
    expect(s.getState().switchCompare.VDD).toEqual({ pdn: { flatOhm: 0.082, computedOhm: 0.096 } })
  })

  test('the DC pair names its load(s): the worst rail drop and the worst total may be different loads', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.on('dc.result', { ...fakeDcResult(), load_drops: { U1: 0.03, U5: 0.041 }, load_total_v: { U1: 0.058, U5: 0.05 } })
    client.on('pdn.run', () => zWire(0.08))
    await s.getState().compareSwitches(0)
    expect(s.getState().switchCompare.VDD.dc).toEqual({ railOnlyV: 0.041, railOnlyLoad: 'U5', withReturnV: 0.058, withReturnLoad: 'U1' })
  })

  test('a sweep with no frequency up to f_max gives a reason for the Z peak, never a number', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.on('dc.result', fakeDcResult())
    client.on('pdn.run', () => ({ ...pdnWire, f: [1e9, 2e9], z: [1, 2], f_max: 1e8 }))
    await s.getState().compareSwitches(0)
    expect(s.getState().switchCompare.VDD.pdn).toEqual({ error: 'no sweep frequency at or below f_max (100 MHz)' })
  })

  test('a return that could not be solved gives its reason, never a number', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.on('dc.result', { ...fakeDcResult(), return: null, return_error: 'no pad of U5 on GND', load_total_v: null, passed: null })
    await s.getState().compareSwitches(0)
    expect(s.getState().switchCompare.VDD.dc).toEqual({ error: 'GND return not solved: no pad of U5 on GND' })
  })

  test("a rail edit or a board change drops that rail's comparison", async () => {
    await s.getState().openProject('/p/demo.project.toml')
    client.on('dc.result', fakeDcResult())
    await s.getState().compareSwitches(0)
    expect(s.getState().switchCompare.VDD).toBeDefined()
    s.getState().updateRail(0, { voltage: 0.9 })
    expect(s.getState().switchCompare.VDD).toBeUndefined()
    await s.getState().compareSwitches(0)
    s.getState().markBoardChanged()
    expect(s.getState().switchCompare).toEqual({})
  })

  test('switching both on takes the rail off the note', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().updateRail(0, { gnd_in_budget: true })
    expect(s.getState().switchNote).toEqual(['VDD'])
    s.getState().updateRail(0, { computed_mount_l: true })
    expect(s.getState().switchNote).toEqual([])
  })
})


// ---- KiCad link (Task 11) --------------------------------------------------------------------------------------------
describe('KiCad link', () => {
  const SOCK = 'ipc:///tmp/kicad/api.sock'
  let link: FakeLink
  let starts: string[]
  let live: FakeLink // the newest link process started
  let guard: ReturnType<typeof vi.fn<() => Promise<boolean>>>
  let events: string[] // `start` / `stop` in the order the platform was asked
  const mk = () => {
    link = new FakeLink(); starts = []; events = []
    const p: Platform = { ...platform, kicad: {
      startLink: async (sock: string) => { events.push('start'); starts.push(sock); live = starts.length === 1 ? link : link.fork(); return live },
      stopLink: async () => { events.push('stop') },
      onHandoff: () => () => {},
      pluginStatus: async () => ({ installed: [], targets: [] }), installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }),
      snapshotDir: async () => '/tmp/snap',
    } }
    s = createAppStore(client.asClient(), p)
    guard = vi.fn<() => Promise<boolean>>(async () => true)
    s.getState().setCloseGuard(guard)
  }
  const boardAt = (path: string | null, name = 'x.kicad_pcb') => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name, path, project_dir: null } })
  const flush = () => new Promise(r => setTimeout(r, 0))
  beforeEach(mk)

  test('connect sets linked with version and board', async () => {
    expect(s.getState().link.state).toBe('off')
    const p = s.getState().linkConnect(SOCK)
    expect(s.getState().link.state).toBe('connecting')
    await p
    expect(starts).toEqual([SOCK])
    expect(link.sent.find(m => m.method === 'link.connect')!.params).toEqual({ socket: SOCK })
    await s.getState().openBoard('/p/demo.kicad_pcb')
    expect(s.getState().link).toMatchObject({ state: 'linked', kicadVersion: '10.0.9', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb' } })
  })

  test('kicad 9 shows not supported', async () => {
    link.fail('link.connect', 2002, 'KiCad 9.0.4 found: the KiCad link needs KiCad 10.0 or later; file-based solving still works')
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link).toMatchObject({ state: 'unsupported', kicadVersion: '9.0.4' })
    expect(s.getState().link.error).toContain('file-based solving still works')
  })

  test('a connect failure leaves the link off with the reason, and solving unaffected', async () => {
    link.fail('link.connect', 2001, 'KiCad not reachable')
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link).toMatchObject({ state: 'off', error: 'KiCad not reachable' })
    await s.getState().openBoard('/p/b.kicad_pcb')
    expect(s.getState().project).not.toBeNull()
  })

  test('a link that cannot start leaves the link off', async () => {
    const p: Platform = { ...platform, kicad: { ...(platform as any).kicad, startLink: async () => { throw new Error('link could not start') } } }
    s = createAppStore(client.asClient(), p)
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link).toMatchObject({ state: 'off', error: 'link could not start' })
  })

  test('handoff opens the KiCad board', async () => {
    link.on('link.connect', () => boardAt('/p/demo.kicad_pcb', 'demo.kicad_pcb'))
    await s.getState().handoff(SOCK)
    expect(client.last('board.open').params.path).toBe('/p/demo.kicad_pcb')
    expect(s.getState().project?.boardPath).toBe('/p/demo.kicad_pcb')
    expect(s.getState().link.state).toBe('linked')
  })

  test('handoff of the board already open does not re-open it', async () => {
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    expect(client.count('board.open')).toBe(1)
    expect(s.getState().link.state).toBe('linked')
  })

  test('handoff with unsaved changes asks first', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().updateRail(0, { voltage: 0.9 })
    expect(s.getState().project!.dirty).toBe(true)
    link.on('link.connect', () => boardAt('/q/other.kicad_pcb', 'other.kicad_pcb'))
    guard.mockResolvedValueOnce(false)
    await s.getState().handoff(SOCK)
    expect(guard).toHaveBeenCalledTimes(1)
    expect(client.count('board.open')).toBe(0)
    expect(s.getState().project!.boardPath).toBe('/p/demo.kicad_pcb')
    expect(s.getState().link.state).toBe('other-board')
    guard.mockResolvedValueOnce(true)
    await s.getState().handoff('ipc:///tmp/kicad/second.sock')
    expect(guard).toHaveBeenCalledTimes(2)
    expect(client.last('board.open').params.path).toBe('/q/other.kicad_pcb')
    expect(s.getState().link.state).toBe('linked')
  })

  test('unsaved KiCad board offers Solve live', async () => {
    link.on('link.connect', () => boardAt(null, ''))
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    expect(client.count('board.open')).toBe(1) // nothing opened
    expect(s.getState().link.state).toBe('other-board')
    expect(s.getState().log.map(l => l.text)).toContain('KiCad board is not saved yet: use Solve live board')
  })

  test('an unsaved KiCad board is another board when a file board is open', async () => {
    link.on('link.connect', () => boardAt(null, ''))
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link.state).toBe('linked') // no board open in the app
    await s.getState().openBoard('/p/demo.kicad_pcb')
    expect(s.getState().link.state).toBe('other-board')
    await s.getState().handoff(SOCK)
    expect(s.getState().log.map(l => l.text)).toContain('KiCad board is not saved yet: use Solve live board')
    await flush()
    expect(link.count('link.netclasses')).toBe(0) // nothing synced onto the file board
  })

  test('a live board of an unsaved KiCad board stays linked', async () => {
    link.on('link.connect', () => boardAt(null, ''))
    link.on('link.snapshot', () => ({ path: '/tmp/snap/live-aaaaaaaaaaaa.kicad_pcb.zst', sha256: 'a'.repeat(64), bytes: 1, ms: 1 }))
    client.on('board.open', (p: any) => (p.live ? { ...board, board_id: 'live-aaaaaaaaaaaa', live: true, sha256: 'a'.repeat(64) } : board))
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link.state).toBe('other-board')
    await s.getState().solveLive()
    expect(s.getState().project!.board.live).toBe(true)
    expect(s.getState().link.state).toBe('linked')
  })

  test('other-board compares normalised paths, case-insensitive only for Windows paths', async () => {
    link.on('link.connect', () => boardAt('C:\\Work\\Demo.kicad_pcb', 'Demo.kicad_pcb'))
    await s.getState().openBoard('c:/work/demo.kicad_pcb')
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link.state).toBe('linked')
    mk()
    link.on('link.connect', () => boardAt('/p/Demo.kicad_pcb'))
    guard.mockResolvedValue(false)
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    expect(s.getState().link.state).toBe('other-board')
  })

  test('a live board of the KiCad board is not another board', async () => {
    link.on('link.connect', () => boardAt('/p/demo.kicad_pcb', 'demo.kicad_pcb'))
    await s.getState().openBoard('/p/snapshot.kicad_pcb')
    s.setState(st => ({ project: { ...st.project!, board: { ...st.project!.board, board_id: 'live-abc' }, liveSourcePath: '/p/demo.kicad_pcb/' } }))
    await s.getState().linkConnect(SOCK)
    expect(s.getState().link.state).toBe('linked')
    expect(client.count('board.open')).toBe(1)
  })

  test('the state follows the open board', async () => {
    guard.mockResolvedValue(false)
    link.on('link.connect', () => boardAt('/q/other.kicad_pcb', 'other.kicad_pcb'))
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    expect(s.getState().link.state).toBe('other-board')
    await s.getState().openBoard('/q/other.kicad_pcb')
    expect(s.getState().link.state).toBe('linked')
  })

  test('lost link leaves engine calls working', async () => {
    await s.getState().handoff(SOCK)
    live.notify('link.state', { state: 'lost', reason: 'KiCad not reachable' })
    expect(s.getState().link.state).toBe('lost')
    script(client)
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runDc()
    expect(s.getState().dc.result).toBeDefined()
    expect(s.getState().engine.status).toBe('ready')
    live.exit('link exited (code 1)') // the process itself dies: still lost, still solving
    expect(s.getState().link.state).toBe('lost')
    await s.getState().runDc()
    expect(s.getState().dc.error).toBeUndefined()
  })

  test('link recovers from lost', async () => {
    await s.getState().handoff(SOCK)
    live.notify('link.state', { state: 'lost', reason: 'KiCad not reachable' })
    expect(s.getState().link.state).toBe('lost')
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb', project_dir: '/p' } })
    expect(s.getState().link).toMatchObject({ state: 'linked', kicadVersion: '10.0.9' })
  })

  test('a link.state board change updates the board and the other-board state', async () => {
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'b.kicad_pcb', path: '/p/b.kicad_pcb', project_dir: '/p' } })
    expect(s.getState().link).toMatchObject({ state: 'other-board', board: { name: 'b.kicad_pcb' } })
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: null })
    expect(s.getState().link.state).toBe('linked'); expect(s.getState().link.board).toBeUndefined()
  })

  test('duplicate handoff connects once', async () => {
    await Promise.all([s.getState().handoff(SOCK), s.getState().handoff(SOCK)])
    await s.getState().handoff(SOCK)
    expect(starts).toEqual([SOCK]); expect(link.count('link.connect')).toBe(1)
    // a different socket replaces the link; the same socket after a loss restarts it
    await s.getState().handoff('ipc:///tmp/kicad/other.sock')
    expect(starts).toEqual([SOCK, 'ipc:///tmp/kicad/other.sock'])
    live.notify('link.state', { state: 'lost' })
    await s.getState().handoff('ipc:///tmp/kicad/other.sock')
    expect(starts).toHaveLength(3)
  })

  test('same-socket handoff while other-board opens KiCad\'s board', async () => {
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await s.getState().handoff(SOCK)
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'b.kicad_pcb', path: '/p/b.kicad_pcb', project_dir: '/p' } })
    expect(s.getState().link.state).toBe('other-board')
    await s.getState().handoff(SOCK) // the same socket: no reconnect, but KiCad's board opens
    expect(starts).toEqual([SOCK])
    expect(client.last('board.open').params.path).toBe('/p/b.kicad_pcb')
    expect(s.getState().link.state).toBe('linked')
  })

  test('same-socket handoff after a cancelled unsaved-changes prompt asks again', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    s.getState().updateRail(0, { voltage: 0.9 })
    await s.getState().handoff(SOCK)
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'b.kicad_pcb', path: '/p/b.kicad_pcb', project_dir: '/p' } })
    guard.mockResolvedValueOnce(false)
    await s.getState().handoff(SOCK)
    expect(client.count('board.open')).toBe(0)
    await s.getState().handoff(SOCK)
    expect(guard).toHaveBeenCalledTimes(2)
    expect(client.last('board.open').params.path).toBe('/p/b.kicad_pcb')
    expect(starts).toEqual([SOCK])
  })

  test('a hand-off does not stop the link before starting it', async () => {
    await s.getState().handoff(SOCK)
    await s.getState().handoff('ipc:///tmp/kicad/other.sock')
    expect(events).toEqual(['start', 'start'])
  })

  test('link crash while connecting ends lost with one log line', async () => {
    link.hang('link.connect')
    const p = s.getState().linkConnect(SOCK)
    await flush()
    live.exit('link exited (code 1)')
    await p
    expect(s.getState().link).toMatchObject({ state: 'lost', error: 'link exited (code 1)' })
    const lines = s.getState().log.filter(l => /link/i.test(l.text))
    expect(lines).toHaveLength(1)
    expect(lines[0].level).toBe('warn')
    expect(s.getState().engine.status).toBe('ready')
  })

  test('connect timeout ends off and a later handoff connects', async () => {
    vi.useFakeTimers()
    try {
      link.hang('link.connect')
      const p = s.getState().linkConnect(SOCK)
      await vi.advanceTimersByTimeAsync(30_000)
      await p
      expect(s.getState().link).toMatchObject({ state: 'off', error: 'KiCad link did not answer' })
      expect(events).toContain('stop')
      expect(s.getState().log.filter(l => l.text === 'KiCad link: the link did not answer within 30 s' && l.level === 'warn')).toHaveLength(1)
      link.on('link.connect', () => boardAt('/p/demo.kicad_pcb', 'demo.kicad_pcb'))
      await s.getState().handoff(SOCK)
      expect(starts).toEqual([SOCK, SOCK])
      expect(s.getState().link.state).toBe('linked')
    } finally { vi.useRealTimers() }
  })

  test('disconnect while connecting ends off and stops the late link', async () => {
    let release!: () => void
    const late = new Promise<void>(r => { release = r })
    const base = (platform as any).kicad
    const k: Platform['kicad'] = { ...base, startLink: async (sock: string) => { events.push('start'); starts.push(sock); await late; live = link; return link }, stopLink: async () => { events.push('stop') } }
    s = createAppStore(client.asClient(), { ...platform, kicad: k } as Platform)
    const p = s.getState().linkConnect(SOCK)
    await flush()
    expect(s.getState().link.state).toBe('connecting')
    await s.getState().linkDisconnect()
    expect(s.getState().link.state).toBe('off')
    release()
    await p
    await flush()
    expect(s.getState().link.state).toBe('off')
    expect(link.count('link.connect')).toBe(0)
    expect(events.at(-1)).toBe('stop') // the process started after the disconnect is stopped
  })

  test('link stderr lines reach the solver log at info level', async () => {
    const base = (platform as any).kicad
    const k: Platform['kicad'] = { ...base, startLink: async (_s: string, onLog?: (l: string) => void) => { onLog?.('connecting to ipc:///x'); return link } }
    s = createAppStore(client.asClient(), { ...platform, kicad: k } as Platform)
    await s.getState().linkConnect(SOCK)
    expect(s.getState().log.find(l => l.text === 'KiCad link: connecting to ipc:///x')?.level).toBe('info')
  })

  test('linkDisconnect drops the link and returns to off', async () => {
    await s.getState().handoff(SOCK)
    await s.getState().linkDisconnect()
    expect(s.getState().link.state).toBe('off')
    expect(link.count('link.disconnect')).toBe(1)
  })

  test('without a KiCad platform the link stays off', async () => {
    s = createAppStore(client.asClient(), platform)
    await s.getState().handoff(SOCK)
    expect(s.getState().link.state).toBe('off')
    void flush
  })
})

// ---- cross-probing (Task 12) -----------------------------------------------------------------------------------------
describe('cross-probe', () => {
  const SOCK = 'ipc:///tmp/kicad/api.sock'
  const U = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
  const sleep = (ms: number) => new Promise(r => setTimeout(r, ms))
  const sent = () => live.sent.filter(m => m.method === 'link.select')
  let link: FakeLink
  let live: FakeLink
  const fpU1 = { ref: 'U1', value: '', lib_id: '', layer: 'F.Cu', at_mm: [0, 0], angle_deg: 0, bbox_mm: [0, 0, 1, 1], uuid: U(1) }
  const fpC5 = { ...fpU1, ref: 'C5', uuid: U(2) }
  const xboard = { ...board, footprints: [fpU1, fpC5] }
  const via = (uuid: string) => ({ net: 'VDD', at: [1, 1], d: 0.6, drill: 0.3, layers: ['F.Cu', 'B.Cu'], uuid })
  const xgeom = (layer: string) => ({
    ...geom(layer), vias: [via(U(10)), { ...via(U(11)), net: 'GND' }],
    pads: layer === 'F.Cu' ? [{ ref: 'U1', number: '1', net: 'VDD', poly: [], uuid: U(20) }] : [],
  })
  const kitem = (kind: string, uuid: string, o: object = {}) => ({ kind, uuid, net: '', ref: '', layer: '', ...o })
  const st = () => s.getState()

  async function setup(boardPath = '/p/demo.kicad_pcb', bd: typeof xboard = xboard) {
    link = new FakeLink()
    link.on('link.select', { selected: 1 })
    link.on('link.connect', () => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name: 'demo.kicad_pcb', path: boardPath, project_dir: null } }))
    const p: Platform = { ...platform, kicad: {
      startLink: async () => { live = link; return link }, stopLink: async () => {}, onHandoff: () => () => {},
      pluginStatus: async () => ({ installed: [], targets: [] }), installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }),
      snapshotDir: async () => '/tmp/snap',
    } }
    client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board: bd, rails: [rail], overrides: {} })
    client.on('board.open', bd)
    client.on('board.geometry', (q: any) => xgeom(q.layer))
    s = createAppStore(client.asClient(), p)
    await st().openProject('/p/demo.project.toml')
    await st().linkConnect(SOCK)
  }

  test('selecting in the app sends the mapped selection once, zoomed', async () => {
    await setup()
    expect(st().link.state).toBe('linked')
    st().select('part', 'U1')
    await sleep(150)
    expect(sent().map(m => m.params)).toEqual([{ uuids: [U(1)], zones: [], nets: [], zoom: true }])
  })

  test('last selection wins', async () => {
    await setup()
    st().select('part', 'U1'); st().select('net', 'GND'); st().select('part', 'C5')
    await sleep(40)
    expect(sent()).toHaveLength(0)
    await sleep(150)
    expect(sent().map(m => m.params)).toEqual([{ uuids: [U(2)], zones: [], nets: [], zoom: true }])
  })

  test('an empty app selection sends nothing', async () => {
    await setup()
    st().select('part', 'U1'); await sleep(150)
    st().clearSelection(); await sleep(150)
    expect(sent()).toHaveLength(1)
  })

  test('no cross-probe while another board is open', async () => {
    await setup('/q/other.kicad_pcb')
    expect(st().link.state).toBe('other-board')
    st().select('part', 'U1'); await sleep(150)
    expect(sent()).toHaveLength(0)
    live.notify('link.selection', { items: [kitem('footprint', U(2), { ref: 'C5' })] })
    expect(st().selection.parts).toEqual(['U1'])
  })

  test('cross-probe toggle off sends nothing', async () => {
    await setup()
    expect(st().crossProbe).toBe(true)
    st().setCrossProbe(false)
    st().select('part', 'U1'); await sleep(150)
    expect(sent()).toHaveLength(0)
    live.notify('link.selection', { items: [kitem('footprint', U(2), { ref: 'C5' })] })
    expect(st().selection.parts).toEqual(['U1'])
  })

  test('a pending send is dropped when cross-probe is switched off or the link is lost', async () => {
    await setup()
    st().select('part', 'U1'); st().setCrossProbe(false); await sleep(150)
    expect(sent()).toHaveLength(0)
    st().setCrossProbe(true)
    st().select('part', 'U1'); live.notify('link.state', { state: 'lost', reason: 'x' }); await sleep(150)
    expect(sent()).toHaveLength(0)
  })

  test('kicad selection replaces the app selection and frames it', async () => {
    await setup()
    st().setIsolate(true)
    const seq = st().zoomRequest?.seq ?? 0
    live.notify('link.selection', { items: [kitem('pad', U(20), { net: 'VDD' }), kitem('footprint', U(2), { ref: 'C5' })] })
    expect(st().selection).toEqual({ nets: ['VDD'], parts: ['C5'], zones: [], vias: [], isolate: true })
    expect(st().zoomRequest).toMatchObject({ seq: seq + 1, target: { kind: 'selection' } })
  })

  test('kicad selection echo is ignored', async () => {
    await setup()
    st().select('part', 'U1'); await sleep(150)
    const seq = st().zoomRequest?.seq ?? 0
    st().select('part', 'C5', { add: true }) // the app's own selection moves on; the last sent stays U1
    live.notify('link.selection', { items: [kitem('footprint', U(1), { ref: 'U1' })] })
    expect(st().selection.parts).toEqual(['U1', 'C5'])
    expect(st().zoomRequest?.seq ?? 0).toBe(seq)
  })

  test('applied kicad selection is not sent back', async () => {
    await setup()
    live.notify('link.selection', { items: [kitem('footprint', U(2), { ref: 'C5' })] })
    expect(st().selection.parts).toEqual(['C5'])
    await sleep(150)
    expect(sent()).toHaveLength(0)
  })

  test('empty kicad selection keeps the app selection', async () => {
    await setup()
    st().select('part', 'U1'); await sleep(150)
    live.notify('link.selection', { items: [] })
    expect(st().selection.parts).toEqual(['U1'])
    live.notify('link.selection', { items: [kitem('other', U(77))] }) // nothing the app knows: also kept
    expect(st().selection.parts).toEqual(['U1'])
  })

  test('a select error is logged once and never thrown', async () => {
    await setup()
    link.fail('link.select', 2006, 'KiCad busy')
    st().select('part', 'U1'); await sleep(150)
    expect(st().log.filter(l => l.text.includes('KiCad busy'))).toHaveLength(1)
    expect(st().log.find(l => l.text.includes('KiCad busy'))!.level).toBe('info')
  })

  test('a part without a footprint uuid sends nothing', async () => {
    const nb = { ...board, footprints: [{ ...fpU1, uuid: '' }] }
    await setup('/p/demo.kicad_pcb', nb)
    expect(st().project?.board.footprints[0].uuid).toBe('')
    st().select('part', 'U1'); await sleep(150)
    expect(st().selection.parts).toEqual(['U1'])
    expect(sent()).toHaveLength(0)
  })

  test('kicad selection after the app cleared its own is applied', async () => {
    await setup()
    st().select('part', 'U1'); await sleep(150)
    expect(sent()).toHaveLength(1)
    st().clearSelection(); await sleep(150)
    live.notify('link.selection', { items: [kitem('footprint', U(1), { ref: 'U1' })] })
    expect(st().selection.parts).toEqual(['U1'])
  })

  test('kicad selection after the link was lost and restored is applied', async () => {
    await setup()
    st().select('part', 'U1'); await sleep(150)
    live.notify('link.state', { state: 'lost', reason: 'x' })
    st().select('part', 'C5'); await sleep(150)
    live.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb' } })
    expect(st().link.state).toBe('linked')
    live.notify('link.selection', { items: [kitem('footprint', U(1), { ref: 'U1' })] })
    expect(st().selection.parts).toEqual(['U1'])
  })

  test('via click sends only the via, not its net', async () => {
    await setup()
    st().select('via', '0'); st().select('net', 'VDD', { add: true }) // what a click on the via does
    await sleep(150)
    expect(sent().map(m => m.params)).toEqual([{ uuids: [U(10)], zones: [], nets: [], zoom: true }])
    expect(st().selection).toMatchObject({ vias: ['0'], nets: ['VDD'] })
  })

  test('explicit net without a selected via is still sent', async () => {
    await setup()
    st().select('via', '0'); st().select('net', 'VDD', { add: true })
    st().select('net', 'GND', { add: true })
    await sleep(150)
    expect(sent().map(m => m.params)).toEqual([{ uuids: [U(10)], zones: [], nets: ['GND'], zoom: true }])
  })

  test('echo of a via-only send is ignored', async () => {
    await setup()
    st().select('via', '0'); st().select('net', 'VDD', { add: true }); await sleep(150)
    const seq = st().zoomRequest?.seq ?? 0
    live.notify('link.selection', { items: [kitem('via', U(10), { net: 'VDD' })] })
    expect(st().selection).toMatchObject({ vias: ['0'], nets: ['VDD'] })
    expect(st().zoomRequest?.seq ?? 0).toBe(seq)
  })

  test('kicad re-selection of an earlier sent via after another kicad selection is applied', async () => {
    await setup()
    st().select('via', '0'); await sleep(150)
    live.notify('link.selection', { items: [kitem('footprint', U(1), { ref: 'U1' })] })
    expect(st().selection.parts).toEqual(['U1'])
    live.notify('link.selection', { items: [kitem('via', U(10), { net: 'VDD' })] })
    expect(st().selection).toMatchObject({ vias: ['0'], nets: [], parts: [] })
  })

  test('a repeated select error logs once', async () => {
    await setup()
    link.fail('link.select', 2006, 'KiCad busy')
    st().select('part', 'U1'); await sleep(150)
    st().select('part', 'C5'); await sleep(150)
    st().select('part', 'U1'); await sleep(150)
    expect(sent()).toHaveLength(3)
    expect(st().log.filter(l => l.text.includes('KiCad busy'))).toHaveLength(1)
  })
})

// ---- Solve live board (Task 13) --------------------------------------------------------------------------------------
describe('Solve live board', () => {
  const SOCK = 'ipc:///tmp/kicad/api.sock'
  const SHA = 'a'.repeat(64), SHA2 = 'b'.repeat(64)
  const SNAP = '/tmp/snap/live-aaaaaaaaaaaa.kicad_pcb.zst'
  const liveBoard = { ...board, board_id: 'live-aaaaaaaaaaaa', live: true, sha256: SHA }
  let link: FakeLink
  let guard: ReturnType<typeof vi.fn<() => Promise<boolean>>>
  let snapDirs: (string | null)[]
  let watched: string[]
  const UNSAVED = { kicad_version: '10.0.9', api_version: '10.0.8', board: { name: '', path: null, project_dir: null } }
  const OTHER = { kicad_version: '10.0.9', api_version: '10.0.8', board: { name: 'o.kicad_pcb', path: '/q/o.kicad_pcb', project_dir: '/q' } }
  const mk = () => {
    link = new FakeLink(); snapDirs = []; watched = []
    link.on('link.snapshot', () => ({ path: SNAP, sha256: SHA, bytes: 10, ms: 1 }))
    link.on('link.board_hash', () => ({ sha256: SHA, ms: 1, fresh: true }))
    client.on('board.open', (p: any) => (p.live ? liveBoard : { ...board, live: false, sha256: 'f'.repeat(64) }))
    const p: Platform = { ...platform, watchFile: async (f: string) => { watched.push(f); return () => {} }, kicad: {
      startLink: async () => link, stopLink: async () => {}, onHandoff: () => () => {},
      pluginStatus: async () => ({ installed: [], targets: [] }), installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }),
      snapshotDir: async (pp: string | null) => { snapDirs.push(pp); return '/tmp/snap' },
    } }
    s = createAppStore(client.asClient(), p)
    guard = vi.fn<() => Promise<boolean>>(async () => true)
    s.getState().setCloseGuard(guard)
  }
  const linked = async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().handoff(SOCK) // KiCad's board is the open board: nothing re-opened
  }
  beforeEach(mk)
  afterEach(() => { vi.useRealTimers() })

  test('solve live passes a path, not text', async () => {
    await linked()
    await s.getState().solveLive()
    expect(snapDirs).toEqual(['/p/demo.project.toml'])
    expect(link.sent.find(m => m.method === 'link.snapshot')!.params).toEqual({ dir: '/tmp/snap' })
    expect(client.last('board.open').params).toEqual({ path: SNAP, live: true })
    expect(client.calls.some(c => JSON.stringify(c.params ?? '').includes('(kicad_pcb'))).toBe(false)
    expect(client.last('dc.run').params.board_id).toBe('live-aaaaaaaaaaaa')
    expect(client.count('pdn.start')).toBe(1)
    const p = s.getState().project!
    expect(p.board.live).toBe(true); expect(p.liveSourcePath).toBe('/p/demo.kicad_pcb')
    expect(s.getState().link.state).toBe('linked')
  })

  test('a live re-open cancels a full-wave check in flight and leaves nothing running', async () => {
    const fw = new FakeFullwave(n => client.emitNotify(n.method as any, n.params as any))
    for (const [m, h] of Object.entries(fw.answers())) client.on(m, h)
    client.withFullwave(fw)
    await linked()
    await s.getState().runPdn()
    await s.getState().estimateFullwave()
    const answer = fw.answers()['pdn.fullwave.result'] as (p: any) => unknown
    let release!: () => void
    client.on('pdn.fullwave.result', (p: any) => new Promise((res, rej) => { release = () => { try { res(answer(p)) } catch (e: any) { rej(new EngineError(e.code, e.message)) } } }))
    const run = s.getState().runFullwave()
    await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
    // the live re-open's Run all is held at its DC run: the state between the re-open and the PDN run
    let releaseDc!: () => void
    client.on('dc.result', () => new Promise(res => { releaseDc = () => res(dcWire) }))
    const live = s.getState().solveLive()
    await vi.waitFor(() => expect(client.last('board.open').params).toEqual({ path: SNAP, live: true }))
    await vi.waitFor(() => expect(releaseDc).toBeDefined())
    expect(client.calls.filter(c => c.method === 'pdn.fullwave.cancel').map(c => c.params)).toEqual([{ fw_job_id: 'fw1' }])
    expect(s.getState().fullwave.running).toBeUndefined(); expect(s.getState().fullwave.starting).toBeFalsy()
    release(); await run
    expect(s.getState().fullwave.running).toBeUndefined(); expect(s.getState().fullwave.result).toBeUndefined()
    expect(s.getState().fullwave.ending).toBeFalsy()
    releaseDc(); await live
    expect(client.count('pdn.fullwave.cancel')).toBe(1)
  })

  test('rails survive the live open of the same KiCad board', async () => {
    await linked()
    s.getState().updateRail(0, { voltage: 0.9 })
    await s.getState().solveLive()
    const p = s.getState().project!
    expect(p.rails).toHaveLength(1); expect(p.rails[0].voltage).toBe(0.9); expect(p.rails[0].net).toBe('VDD')
    expect(client.last('dc.run').params.rail.voltage).toBe(0.9)
    expect(p.path).toBe('/p/demo.project.toml')
    // solving again keeps them too, and the earlier live board is closed in the engine
    await s.getState().solveLive()
    expect(s.getState().project!.rails[0].voltage).toBe(0.9)
  })

  test('a different KiCad board opens with a fresh rail and does not run', async () => {
    link.on('link.connect', () => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name: 'o.kicad_pcb', path: '/q/o.kicad_pcb', project_dir: '/q' } }))
    await s.getState().openProject('/p/demo.project.toml')
    guard.mockResolvedValue(false)
    await s.getState().handoff(SOCK)
    expect(s.getState().link.state).toBe('other-board')
    guard.mockResolvedValue(true)
    await s.getState().solveLive()
    const p = s.getState().project!
    expect(p.board.live).toBe(true); expect(p.liveSourcePath).toBe('/q/o.kicad_pcb'); expect(p.rails[0].net).toBe('')
    expect(client.count('dc.run')).toBe(0)
    expect(s.getState().link.state).toBe('linked')
  })

  test('an unsaved KiCad board is solved live without a source path', async () => {
    link.on('link.connect', () => ({ kicad_version: '10.0.9', api_version: '10.0.8', board: { name: '', path: null, project_dir: null } }))
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().handoff(SOCK)
    expect(s.getState().link.state).toBe('other-board') // a file board is open
    await s.getState().solveLive()
    expect(client.last('board.open').params.live).toBe(true)
    expect(s.getState().project!.liveSourcePath).toBeUndefined()
    expect(s.getState().link.state).toBe('linked') // the live board of KiCad's unsaved board
  })

  test('live results carry the LIVE badge', async () => {
    await linked()
    await s.getState().solveLive()
    const st = s.getState()
    const prov = { sha256: SHA, snapshotPath: SNAP, stale: false }
    expect(st.dc.live).toEqual(prov); expect(st.pdn.live).toEqual(prov)
    expect(dcTags(st.dc)).toEqual(['LIVE']); expect(pdnTags(st.pdn)).toEqual(['LIVE'])
    expect(liveCaption(st.project!)).toContain('LIVE')
    // other rails' results of the same live board are live too
    s.getState().addRail(); s.getState().updateRail(1, { net: 'VDD', voltage: 1, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 1 }] })
    await s.getState().runAll()
    expect(s.getState().dc.live).toEqual(prov)
    await s.getState().openBoard('/p/other.kicad_pcb')
    expect(s.getState().dc.live).toBeUndefined(); expect(dcTags(s.getState().dc)).toEqual([])
  })

  test('changed board hash marks live results STALE', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    link.on('link.board_hash', () => ({ sha256: SHA2, ms: 1, fresh: true }))
    await vi.advanceTimersByTimeAsync(2000)
    expect(s.getState().dc.live).toMatchObject({ sha256: SHA, stale: true })
    expect(s.getState().pdn.live!.stale).toBe(true)
    expect(dcTags(s.getState().dc)).toEqual(['STALE']) // STALE replaces LIVE, and the engine's own state is not touched
    expect(s.getState().dc.result!.converged).toBe(true)
    expect(s.getState().staleBanner).toBe(false)
    // permanent: the board changing back does not revive it, and the polling has stopped
    link.on('link.board_hash', () => ({ sha256: SHA, ms: 1, fresh: true }))
    const n = link.count('link.board_hash')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(link.count('link.board_hash')).toBe(n)
    expect(s.getState().dc.live!.stale).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  test('an unchanged hash keeps them current', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    await vi.advanceTimersByTimeAsync(6000)
    expect(link.count('link.board_hash')).toBeGreaterThanOrEqual(3)
    expect(s.getState().dc.live!.stale).toBe(false)
    // a stale-cache hash (fresh: false) of another board is ignored
    link.on('link.board_hash', () => ({ sha256: SHA2, ms: 1, fresh: false }))
    await vi.advanceTimersByTimeAsync(4000)
    expect(s.getState().dc.live!.stale).toBe(false)
    // a failing hash is ignored silently
    link.fail('link.board_hash', 2006, 'KiCad busy')
    const logs = s.getState().log.length
    await vi.advanceTimersByTimeAsync(4000)
    expect(s.getState().dc.live!.stale).toBe(false); expect(s.getState().log.length).toBe(logs)
  })

  test('at most one hash request is in flight', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    let release!: () => void
    const gate = new Promise<void>(r => { release = r })
    link.on('link.board_hash', () => gate.then(() => ({ sha256: SHA, ms: 1, fresh: true })))
    // FakeLink answers synchronously; hang the call to hold one request open
    link.hang('link.board_hash')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(link.count('link.board_hash')).toBe(1)
    release()
  })

  test('losing the link marks live results STALE', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    link.notify('link.state', { state: 'lost', reason: 'KiCad not reachable' })
    expect(s.getState().link.state).toBe('lost')
    expect(s.getState().dc.live!.stale).toBe(true); expect(s.getState().pdn.live!.stale).toBe(true)
    expect(s.getState().dc.result).toBeDefined()
    expect(vi.getTimerCount()).toBe(0)
  })

  test('KiCad opening another board marks live results STALE', async () => {
    await linked()
    await s.getState().solveLive()
    link.notify('link.state', { state: 'linked', kicad_version: '10.0.9', board: { name: 'b.kicad_pcb', path: '/p/b.kicad_pcb', project_dir: '/p' } })
    expect(s.getState().link.state).toBe('other-board')
    expect(s.getState().dc.live!.stale).toBe(true)
  })

  test('unlinking stops the polling', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    await vi.advanceTimersByTimeAsync(2000)
    await s.getState().linkDisconnect()
    expect(s.getState().dc.live!.stale).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  test('a failed snapshot leaves the open board as it was', async () => {
    await linked()
    await s.getState().runAll()
    const before = s.getState()
    link.fail('link.snapshot', 2004, 'no board open in KiCad')
    await s.getState().solveLive()
    const after = s.getState()
    expect(after.project).toBe(before.project); expect(after.dc).toBe(before.dc); expect(after.pdn).toBe(before.pdn)
    expect(client.calls.some(c => c.method === 'board.open' && c.params.live)).toBe(false)
    expect(after.log.filter(l => l.level === 'error' && l.text.includes('no board open in KiCad'))).toHaveLength(1)
    expect(after.running).toBeNull()
  })

  test('a failed live open leaves the open board as it was', async () => {
    await linked()
    const before = s.getState().project
    client.fail('board.open', 1002, 'cannot read snapshot')
    await s.getState().solveLive()
    expect(s.getState().project).toBe(before)
    expect(s.getState().log.filter(l => l.level === 'error')).toHaveLength(1)
  })

  test('same-board solve live does not prompt', async () => {
    await linked()
    s.getState().updateRail(0, { voltage: 0.9 }) // unsaved edits: they are kept, so there is nothing to ask
    await s.getState().solveLive()
    expect(guard).not.toHaveBeenCalled()
    expect(s.getState().project!.board.live).toBe(true)
    expect(s.getState().project!.rails[0].voltage).toBe(0.9)
    expect(s.getState().project!.dirty).toBe(true)
  })

  test('other-board solve live prompts', async () => {
    link.on('link.connect', () => OTHER)
    await s.getState().openProject('/p/demo.project.toml')
    guard.mockResolvedValue(false)
    await s.getState().handoff(SOCK)
    s.getState().updateRail(0, { voltage: 0.9 })
    guard.mockClear()
    await s.getState().solveLive() // Cancel: nothing changed
    expect(guard).toHaveBeenCalledTimes(1)
    expect(link.count('link.snapshot')).toBe(0)
    expect(s.getState().project!.board.live).toBeFalsy()
    guard.mockResolvedValue(true)
    await s.getState().solveLive()
    expect(guard).toHaveBeenCalledTimes(2)
    expect(s.getState().project!.board.live).toBe(true)
  })

  test('does nothing while a run is in progress or the link is off', async () => {
    await linked()
    client.on('dc.result', () => new Promise(() => {}))
    void s.getState().runDc()
    await vi.waitFor(() => expect(s.getState().running).toBe('dc'))
    await s.getState().solveLive()
    expect(link.count('link.snapshot')).toBe(0)
    mk()
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().solveLive()
    expect(link.count('link.snapshot')).toBe(0)
  })

  test('Export report of a live result is allowed', async () => {
    await linked()
    await s.getState().solveLive()
    await s.getState().exportReport('html')
    expect(client.last('report.export').params).toMatchObject({ board_id: 'live-aaaaaaaaaaaa', dc_job_id: expect.any(String) })
    expect(s.getState().log.some(l => l.level === 'error')).toBe(false)
  })

  test('saving a live board of a KiCad file keeps the KiCad board in the project', async () => {
    await linked()
    await s.getState().solveLive()
    await s.getState().saveProject('/p/x.project.toml')
    expect(client.last('project.save').params.board).toBe('/p/demo.kicad_pcb')
  })

  test('saving a project never writes a snapshot path', async () => {
    link.on('link.connect', () => UNSAVED)
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().handoff(SOCK)
    await s.getState().solveLive()
    expect(s.getState().project!.board.live).toBe(true); expect(s.getState().project!.liveSourcePath).toBeUndefined()
    await s.getState().saveProject('/p/x.project.toml')
    await s.getState().saveProject()
    expect(client.count('project.save')).toBe(0)
    const errs = s.getState().log.filter(l => l.level === 'error')
    expect(errs.length).toBeGreaterThan(0)
    expect(errs.every(l => l.text === 'Save the board in KiCad first: a project cannot point at an unsaved KiCad board')).toBe(true)
    // the guard is on the path itself, whatever the board's flags say
    s.setState(st => ({ project: { ...st.project!, board: { ...st.project!.board, live: false }, boardPath: '/s/live-1.kicad_pcb.zst', liveSourcePath: undefined } }))
    await s.getState().saveProject('/p/x.project.toml')
    expect(client.count('project.save')).toBe(0)
    for (const c of client.calls.filter(c => c.method === 'project.save')) expect(String(c.params.board)).not.toMatch(/\.zst$/)
  })

  test('run all is unavailable while solve live is in progress', async () => {
    await linked()
    let release!: () => void
    const gate = new Promise<void>(r => { release = r })
    client.on('board.open', async (p: any) => { await gate; return p.live ? liveBoard : board })
    const solving = s.getState().solveLive()
    await vi.waitFor(() => expect(s.getState().running).toBe('live'))
    await s.getState().runAll()
    await s.getState().exportReport('html')
    await s.getState().solveLive()
    expect(client.count('dc.run')).toBe(0); expect(client.count('report.export')).toBe(0)
    expect(link.count('link.snapshot')).toBe(1)
    release(); await solving
    expect(s.getState().running).toBeNull()
    expect(s.getState().dc.live).toMatchObject({ sha256: SHA, stale: false })
    expect(client.count('dc.run')).toBe(1)
    expect(dcTags(s.getState().dc)).toEqual(['LIVE'])
  })

  test('a hash answer from before a re-solve does not mark the new results stale', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    link.hang('link.board_hash')
    await vi.advanceTimersByTimeAsync(2000)
    expect(link.count('link.board_hash')).toBe(1) // in flight
    await s.getState().solveLive() // the re-solve
    await vi.advanceTimersByTimeAsync(10_000)
    expect(link.count('link.board_hash')).toBe(1) // at most one request in flight across the re-solve
    const id = link.sent.find(m => m.method === 'link.board_hash')!.id
    ;(link as any).emit({ jsonrpc: '2.0', id, result: { sha256: SHA2, ms: 1, fresh: true } })
    await vi.advanceTimersByTimeAsync(0)
    expect(s.getState().dc.live!.stale).toBe(false); expect(s.getState().pdn.live!.stale).toBe(false)
    expect(dcTags(s.getState().dc)).toEqual(['LIVE'])
  })

  test('a disk change before solve live does not re-open the snapshot as a file board', async () => {
    await linked()
    s.getState().markBoardChanged('disk')
    expect(s.getState().diskChange).toBe(true)
    await s.getState().solveLive()
    expect(s.getState().diskChange).toBe(false)
    await s.getState().runAll()
    const opens = client.calls.filter(c => c.method === 'board.open')
    expect(opens.length).toBeGreaterThan(0)
    expect(opens.every(c => c.params.live === true && c.params.path === SNAP)).toBe(true)
    expect(s.getState().log.some(l => /changed on disk/.test(l.text))).toBe(false)
    expect(watched.filter(w => w.endsWith('.zst'))).toEqual([]) // a live board does not watch its snapshot
    expect(s.getState().project!.board.live).toBe(true)
  })

  test('engine restart re-opens a live board as live', async () => {
    await linked()
    await s.getState().solveLive()
    const c2 = new FakeClient(); script(c2)
    c2.on('board.open', (p: any) => (p.live ? liveBoard : board))
    client.close()
    await s.getState().restartEngine(c2.asClient())
    expect(c2.last('board.open').params).toEqual({ path: SNAP, live: true })
    expect(s.getState().project!.board.live).toBe(true)
    expect(s.getState().project!.liveSourcePath).toBe('/p/demo.kicad_pcb')
  })

  test('polling stops once every live result is stale for any reason', async () => {
    vi.useFakeTimers()
    await linked()
    await s.getState().solveLive()
    expect(vi.getTimerCount()).toBe(1)
    s.getState().updateRail(0, { voltage: 0.9 }) // an edit: both results are stale (STALE shows), the live ones are not live-stale
    expect(dcTags(s.getState().dc)).toEqual(['STALE'])
    const n = link.count('link.board_hash')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(link.count('link.board_hash')).toBe(n)
    expect(vi.getTimerCount()).toBe(0)
  })
})

test('board warnings are logged with their codes on open', async () => {
  const stale = { text: 'zone VDD/In2.Cu fill reaches past its outline by 3.00 mm²: the outline changed after the last fill', severity: 'unvalidated', net: 'VDD', code: 'ZONE-STALE', layer: 'In2.Cu', at_mm: [5, 5] }
  const unfilled = { text: 'zone GND/B.Cu has no fill: refill zones in KiCad (B) and save before solving', severity: 'unvalidated', net: 'GND', code: 'ZONE-UNFILLED', layer: 'B.Cu' }
  const outline = { text: 'no board outline on Edge.Cuts', severity: 'info' }
  const warned = { ...board, warnings: [stale, unfilled, outline] }
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board: warned, rails: [rail], overrides: {} })
  client.on('board.open', warned)
  const lines = () => s.getState().log.filter(l => l.text.startsWith('Board: '))
  await s.getState().openProject('/p/demo.project.toml')
  expect(lines().map(l => [l.level, l.text, l.severity, l.code])).toEqual([
    ['warn', `Board: ${stale.text}`, 'unvalidated', 'ZONE-STALE'],
    ['warn', `Board: ${unfilled.text}`, 'unvalidated', 'ZONE-UNFILLED'],
    ['info', `Board: ${outline.text}`, 'info', undefined],
  ])
  const c2 = new FakeClient(); script(c2)
  c2.on('board.open', warned); c2.on('engine.version', { version: '0.1.0' })
  await s.getState().restart(async () => c2.asClient()) // a re-open (here after a restart) logs them again
  expect(lines()).toHaveLength(6)
  await s.getState().openBoard('/p/demo.kicad_pcb')
  expect(lines()).toHaveLength(9)
})

// ---- Task 21: PDN jobs, the plane model's result fields, the full-wave check ----------------------------------------------
describe('PDN jobs', () => {
  const planeWire = { ...pdnWire, model: '2d', ports: [], effectiveness: [], quality: null, legacy_z: null, other_loads: {}, plane_validated: null, fullwave: null }
  const openWithPdn = async (wire: object = pdnWire) => {
    client.onPdn((_p: any, n: number) => {
      client.emitNotify('pdn.progress', { job_id: `p${n}`, phase: 'mesh', step: 1, steps: 2 })
      client.emitNotify('pdn.progress', { job_id: `p${n}`, phase: 'sweep', step: 2, steps: 2 })
      return wire
    })
    await s.getState().openProject('/p/demo.project.toml')
  }

  test('runPdn uses start/result and records progress', async () => {
    await openWithPdn(planeWire)
    const seen: unknown[] = []
    const off = s.subscribe(st => { if (st.pdn.progress) seen.push(st.pdn.progress) })
    await s.getState().runPdn()
    off()
    expect(client.calls.map(c => c.method).filter(m => m.startsWith('pdn.'))).toEqual(['pdn.start', 'pdn.result'])
    expect(client.last('pdn.start').params).toEqual({ board_id: 'b1', rail })
    expect(client.last('pdn.result').params).toEqual({ job_id: 'p1' })
    expect(seen).toContainEqual({ job_id: 'p1', phase: 'mesh', step: 1, steps: 2 })
    expect(seen).toContainEqual({ job_id: 'p1', phase: 'sweep', step: 2, steps: 2 })
    expect(s.getState().pdn.progress).toBeUndefined() // only while the job runs
    expect(s.getState().pdn.jobId).toBe('p1')
    expect(s.getState().pdn.result!.model).toBe('2d'); expect(s.getState().pdn.stale).toBe(false)
    expect(s.getState().log.some(l => l.text.includes('PDN mesh step 1/2'))).toBe(true)
  })

  test('a result without model is the legacy cavity model', async () => {
    await openWithPdn()
    await s.getState().runPdn()
    expect(pdnModel(s.getState().pdn.result)).toBe('cavity')
    expect(pdnModel({ model: '2d' })).toBe('2d')
  })

  test('a failed pdn.start reports the engine message and clears the result', async () => {
    await openWithPdn()
    await s.getState().runPdn()
    client.failPdn(1001, 'net VDD not found')
    await s.getState().runPdn()
    expect(s.getState().pdn.result).toBeUndefined(); expect(s.getState().pdn.error).toBe('net VDD not found'); expect(s.getState().pdn.jobId).toBeUndefined()
  })

  test('report export passes the kept pdn_job_id, and none for a stale result', async () => {
    await openWithPdn()
    await s.getState().runAll()
    await s.getState().exportReport('html')
    expect(client.last('report.export').params).toMatchObject({ dc_job_id: 'j1', pdn_job_id: 'p1' })
    s.getState().markBoardChanged('edit')
    await s.getState().exportReport('html') // re-runs the DC; the stale PDN result is not named
    expect(client.last('report.export').params.pdn_job_id).toBeUndefined()
  })

  test('an evicted PDN job (1004) on report export is re-run and the export retried with the new job', async () => {
    await openWithPdn()
    await s.getState().runAll()
    let first = true
    client.on('report.export', (p: any) => {
      if (first) { first = false; throw new EngineError(1004, "job 'p1': result no longer available; run again") }
      return { path: p.path, verdict: 'PASS' }
    })
    await s.getState().exportReport('html')
    expect(client.count('report.export')).toBe(2); expect(client.count('pdn.start')).toBe(2); expect(client.count('dc.run')).toBe(1)
    expect(client.last('report.export').params.pdn_job_id).toBe('p2')
  })

  describe('1004 on report export names the evicted job in the engine\'s wording', () => {
    // the engine checks the DC job first, then the PDN job; both messages are `job '<id>': result no longer available; run again`
    const gone = (evicted: string[]) => client.on('report.export', (p: any) => {
      for (const id of [p.dc_job_id, p.pdn_job_id]) if (id && evicted.includes(id)) throw new EngineError(1004, `job '${id}': result no longer available; run again`)
      return { path: p.path, verdict: 'PASS' }
    })
    const runs = () => [client.count('dc.run'), client.count('pdn.start')]
    test('a DC-only eviction re-runs only the DC', async () => {
      await openWithPdn(); await s.getState().runAll()
      gone(['j1'])
      await s.getState().exportReport('html')
      expect(runs()).toEqual([2, 1]); expect(client.count('report.export')).toBe(2)
      expect(client.last('report.export').params).toMatchObject({ dc_job_id: 'j2', pdn_job_id: 'p1' })
    })
    test('a PDN-only eviction re-runs only the PDN', async () => {
      await openWithPdn(); await s.getState().runAll()
      gone(['p1'])
      await s.getState().exportReport('html')
      expect(runs()).toEqual([1, 2]); expect(client.count('report.export')).toBe(2)
      expect(client.last('report.export').params).toMatchObject({ dc_job_id: 'j1', pdn_job_id: 'p2' })
    })
    test('both evicted: two 1004s in sequence, both re-run, the export succeeds', async () => {
      await openWithPdn(); await s.getState().runAll()
      gone(['j1', 'p1'])
      await s.getState().exportReport('html')
      expect(runs()).toEqual([2, 2]); expect(client.count('report.export')).toBe(3)
      expect(client.last('report.export').params).toMatchObject({ dc_job_id: 'j2', pdn_job_id: 'p2' })
    })
    test('the retries are bounded: an engine that keeps answering 1004 gets an error, not a loop', async () => {
      await openWithPdn(); await s.getState().runAll()
      client.on('report.export', () => { throw new EngineError(1004, "job 'zzz': result no longer available; run again") })
      await expect(s.getState().exportReport('html')).rejects.toMatchObject({ code: 1004 })
      expect(client.count('report.export')).toBe(2) // an id that is neither job: both re-run once, then the error stands
      expect(runs()).toEqual([2, 2])
    })
  })

  test('effectiveness and Touchstone name the job; an evicted job is re-run once and the call repeated', async () => {
    await openWithPdn(planeWire)
    await expect(s.getState().pdnEffectiveness(1e6)).rejects.toThrow('run the PDN analysis first')
    await s.getState().runPdn()
    client.on('pdn.effectiveness', (p: any) => { if (p.job_id === 'p1') throw new EngineError(1004, 'evicted'); return { f_hz: p.f_hz, effectiveness: [], note: null } })
    client.on('pdn.touchstone', (p: any) => ({ path: `${p.path}.s2p`, ports: [] }))
    const e = await s.getState().pdnEffectiveness(2e6)
    expect(e.f_hz).toBe(2e6); expect(client.count('pdn.start')).toBe(2); expect(s.getState().pdn.jobId).toBe('p2')
    expect(client.calls.filter(c => c.method === 'pdn.effectiveness').map(c => c.params.job_id)).toEqual(['p1', 'p2'])
    await s.getState().exportTouchstone('/out/z')
    expect(client.last('pdn.touchstone').params).toEqual({ job_id: 'p2', path: '/out/z' })
  })
})

describe('plane_model_defaulted note flag', () => {
  const open = (extra: object, view3d: object | null = null) => {
    client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {}, view3d, ...extra })
    return s.getState().openProject('/p/demo.project.toml')
  }
  test('set on open, cleared and saved with the project when marked shown', async () => {
    await open({ plane_model_defaulted: ['VDD'] })
    expect(s.getState().planeModelDefaulted).toEqual(['VDD'])
    s.getState().markPlaneNoteShown()
    expect(s.getState().planeModelDefaulted).toEqual([]); expect(s.getState().project!.dirty).toBe(true)
    await s.getState().saveProject()
    expect(client.last('project.save').params.view3d).toMatchObject({ plane_note_shown: true })
  })
  test('not set again for a project that was shown it; none for a rail with the key or a board opened as new', async () => {
    await open({ plane_model_defaulted: ['VDD'] }, { plane_note_shown: true })
    expect(s.getState().planeModelDefaulted).toEqual([])
    await open({})
    expect(s.getState().planeModelDefaulted).toEqual([])
    await s.getState().openBoard('/p/b.kicad_pcb')
    expect(s.getState().planeModelDefaulted).toEqual([])
    s.getState().markPlaneNoteShown(); expect(s.getState().project!.dirty).toBe(false)
  })
})

describe('full-wave check', () => {
  let fw: FakeFullwave
  const setup = async () => {
    fw = new FakeFullwave(n => client.emitNotify(n.method as any, n.params as any))
    for (const [m, h] of Object.entries(fw.answers())) client.on(m, h)
    client.onPdn(pdnWire)
    client.withFullwave(fw)
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().runPdn()
  }
  /** Estimate, then run what it preselects (or `pick`), and wait for the result. */
  const check = async (mode: 'quick' | 'full' = 'quick', pick?: 'fast' | 'standard' | 'fine') => {
    s.getState().setFullwaveMode(mode)
    await s.getState().estimateFullwave()
    if (pick) s.getState().pickFullwavePreset(pick)
    await s.getState().runFullwave()
  }

  test('locate, estimate: the engine answers are kept; a time limit or mode change estimates again', async () => {
    await setup()
    await s.getState().locateOpenEms()
    expect(s.getState().fullwave.openems).toEqual({ found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' })
    await s.getState().locateOpenEms('/nowhere')
    expect(client.last('pdn.fullwave.locate').params).toEqual({ path: '/nowhere', remember: true })
    // not openEMS: the engine keeps the executable it found, and so does the store, saying why the path was not taken
    expect(s.getState().fullwave.openems).toEqual({ found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' })
    expect(s.getState().fullwave.locateError).toBe('/nowhere is not an openEMS executable')
    // nothing set by the person: the engine's own default limit, which the estimate says
    await s.getState().estimateFullwave()
    expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick' })
    const e = s.getState().fullwave.estimate!
    expect(e).toMatchObject({ mode: 'quick', time_limit_s: 2700, default: 'standard' })
    expect(e.presets.map(r => r.preset)).toEqual(['fast', 'standard', 'fine'])
    expect(s.getState().fullwave.estimating).toBe(false)
    s.getState().setFullwaveTimeLimit(600)
    await vi.waitFor(() => expect(client.count('pdn.fullwave.estimate')).toBe(2))
    expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'quick', time_limit_s: 600 })
    await vi.waitFor(() => expect(s.getState().fullwave.estimate?.time_limit_s).toBe(600))
    s.getState().setFullwaveMode('full')
    await vi.waitFor(() => expect(s.getState().fullwave.estimate?.mode).toBe('full'))
    expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'full', time_limit_s: 600 })
    // a limit that is not a positive number is not taken
    s.getState().setFullwaveTimeLimit(0)
    expect(s.getState().fullwave.timeLimitS).toBe(600)
    expect(client.count('pdn.fullwave.estimate')).toBe(3)
  })

  test('the file dialog picks the openEMS executable, which the engine remembers', async () => {
    platform.openFileDialog = vi.fn(async (kind: string) => (kind === 'openems' ? '/opt/openems/bin/openEMS' : null)) as any
    await setup()
    await s.getState().locateOpenEmsDialog()
    expect(platform.openFileDialog).toHaveBeenCalledWith('openems')
    expect(client.last('pdn.fullwave.locate').params).toEqual({ path: '/opt/openems/bin/openEMS', remember: true })
    expect(s.getState().fullwave.openems!.found).toBe(true)
  })

  test('mode and limit changes before any estimate only set them', async () => {
    await setup()
    s.getState().setFullwaveMode('full'); s.getState().setFullwaveTimeLimit(1200)
    expect(client.count('pdn.fullwave.estimate')).toBe(0)
    await s.getState().estimateFullwave()
    expect(client.last('pdn.fullwave.estimate').params).toEqual({ job_id: 'p1', mode: 'full', time_limit_s: 1200 })
  })

  test('a mode change drops the pick (the new mode preselects its own default, or nothing); a limit change keeps it', async () => {
    await setup()
    await s.getState().estimateFullwave()
    s.getState().pickFullwavePreset('fine')
    s.getState().setFullwaveTimeLimit(18_000) // the person raises the limit for the preset picked: still theirs
    await vi.waitFor(() => expect(s.getState().fullwave.estimate?.time_limit_s).toBe(18_000))
    expect(selectedPreset(s.getState().fullwave)).toBe('fine')
    s.getState().setFullwaveMode('full')
    expect(s.getState().fullwave.pick).toBeUndefined()
    await vi.waitFor(() => expect(s.getState().fullwave.estimate?.mode).toBe('full'))
    expect(selectedPreset(s.getState().fullwave)).toBe('standard') // full at 5 h: Standard fits, Fine does not
    s.getState().setFullwaveTimeLimit(2700)
    await vi.waitFor(() => expect(s.getState().fullwave.estimate?.time_limit_s).toBe(2700))
    expect(selectedPreset(s.getState().fullwave)).toBeNull() // full at 45 min: nothing fits, nothing preselected
  })

  test('only the latest estimate is shown', async () => {
    await setup()
    const answer = fw.answers()['pdn.fullwave.estimate'] as (p: any) => unknown
    const held: (() => void)[] = []
    client.on('pdn.fullwave.estimate', (p: any) => new Promise(res => { held.push(() => res(answer(p))) }))
    const a = s.getState().estimateFullwave()
    s.getState().setFullwaveTimeLimit(900) // estimating: the newer question wins
    await vi.waitFor(() => expect(held).toHaveLength(2))
    held[1](); await vi.waitFor(() => expect(s.getState().fullwave.estimate?.time_limit_s).toBe(900))
    held[0](); await a
    expect(s.getState().fullwave.estimate?.time_limit_s).toBe(900)
    expect(s.getState().fullwave.estimating).toBe(false)
  })

  test('fullwave run updates progress and result', async () => {
    await setup()
    const seen: any[] = []
    const off = s.subscribe(st => { if (st.fullwave.running) seen.push(st.fullwave.running) })
    await check()
    off()
    expect(client.last('pdn.fullwave.run').params).toEqual({ job_id: 'p1', mode: 'quick', preset: 'standard', time_limit_s: 2700 })
    expect(client.last('pdn.fullwave.result').params).toEqual({ fw_job_id: 'fw1' })
    expect(seen).toContainEqual({
      fwJobId: 'fw1', mode: 'quick', preset: 'standard', timeLimitS: 2700, phase: 'run', run: 1, runs: 1, excite: 'U1', step: 26_000, steps: 104_000, planSteps: 52_000, etaS: 655, cached: false,
    })
    const f = s.getState().fullwave
    expect(f.running).toBeUndefined(); expect(f.result!.mode).toBe('quick'); expect(f.result!.preset).toBe('standard'); expect(f.forPdnJob).toBe('p1'); expect(f.stale).toBe(false)
    expect(s.getState().log.some(l => l.text === 'full-wave check done · PASS: agrees with the 2D model')).toBe(true)
  })

  test('a picked preset is run; with no default and no pick nothing is run', async () => {
    await setup()
    s.getState().setFullwaveTimeLimit(600) // nothing validated fits 10 min
    await s.getState().estimateFullwave()
    expect(s.getState().fullwave.estimate!.default).toBeNull()
    expect(selectedPreset(s.getState().fullwave)).toBeNull()
    await s.getState().runFullwave()
    expect(client.count('pdn.fullwave.run')).toBe(0)
    expect(s.getState().fullwave.error).toMatch(/pick a mesh preset/)
    s.getState().pickFullwavePreset('fine') // over the limit: the person may run it anyway
    expect(selectedPreset(s.getState().fullwave)).toBe('fine')
    await s.getState().runFullwave()
    expect(client.last('pdn.fullwave.run').params).toEqual({ job_id: 'p1', mode: 'quick', preset: 'fine', time_limit_s: 600 })
    expect(s.getState().fullwave.error).toBeUndefined()
  })

  test('a refused preset is never selected', async () => {
    await setup()
    fw.refused = { standard: 'a short its coarser mesh would make: pick a finer preset' }
    s.getState().setFullwaveTimeLimit(3 * 3600) // Fine fits: the default
    s.getState().pickFullwavePreset('standard')
    expect(selectedPreset(s.getState().fullwave)).toBe('standard') // no estimate yet: the pick stands
    await s.getState().estimateFullwave()
    expect(s.getState().fullwave.estimate!.default).toBe('fine')
    expect(selectedPreset(s.getState().fullwave)).toBe('fine')
  })

  test('fullwave needs a current PDN job, and a second run while one is running is not sent', async () => {
    await setup()
    await s.getState().estimateFullwave()
    s.getState().markBoardChanged('edit')
    await s.getState().runFullwave()
    expect(client.count('pdn.fullwave.run')).toBe(0); expect(s.getState().fullwave.error).toMatch(/run the PDN analysis first/)
    await s.getState().runPdn()
    await s.getState().estimateFullwave()
    client.on('pdn.fullwave.result', () => new Promise(() => {}))
    void s.getState().runFullwave()
    await vi.waitFor(() => expect(s.getState().fullwave.running).toBeDefined())
    await s.getState().runFullwave() // one at a time: nothing is sent
    expect(client.count('pdn.fullwave.run')).toBe(1)
  })

  test('the engine refusing a second check is shown as it says', async () => {
    await setup()
    await s.getState().estimateFullwave()
    client.fail('pdn.fullwave.run', -32602, 'a full-wave check is already running (3f2a9c1d8e7b): cancel it (pdn.fullwave.cancel) or wait for its result')
    await s.getState().runFullwave()
    expect(s.getState().fullwave.error).toBe('a full-wave check is already running (3f2a9c1d8e7b): cancel it (pdn.fullwave.cancel) or wait for its result')
    expect(s.getState().fullwave.running).toBeUndefined()
  })

  test('fullwave result goes stale on board change', async () => {
    await setup()
    await check('full', 'standard') // a full check fits no limit of 45 min: picked
    expect(s.getState().fullwave.result!.mode).toBe('full')
    expect(s.getState().fullwave.stale).toBe(false)
    s.getState().markBoardChanged('edit')
    expect(s.getState().pdn.stale).toBe(true); expect(s.getState().fullwave.stale).toBe(true)
    expect(s.getState().fullwave.result).toBeDefined() // kept, shown stale
    await s.getState().runPdn() // a new PDN job: the old check is not its check
    expect(s.getState().fullwave.result).toBeUndefined(); expect(s.getState().fullwave.stale).toBe(false)
    expect(s.getState().fullwave.estimate).toBeUndefined()
    expect(s.getState().fullwave.mode).toBe('full') // the person's settings stay
  })

  test('a rail edit makes the full-wave result stale too', async () => {
    await setup()
    await check()
    s.getState().updateRail(0, { voltage: 0.9 })
    expect(s.getState().fullwave.stale).toBe(true)
  })

  test('cancel: the engine is asked at once; the check says cancelled with its finished runs kept', async () => {
    await setup()
    const answer = fw.answers()['pdn.fullwave.result'] as (p: any) => unknown
    let release!: () => void
    client.on('pdn.fullwave.result', (p: any) => new Promise((res, rej) => { release = () => { try { res(answer(p)) } catch (e: any) { rej(new EngineError(e.code, e.message)) } } }))
    s.getState().setFullwaveMode('full')
    await s.getState().estimateFullwave()
    s.getState().pickFullwavePreset('fast')
    const run = s.getState().runFullwave()
    await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
    expect(s.getState().fullwave.running).toMatchObject({ run: 8, runs: 8, preset: 'fast' })
    await s.getState().cancelFullwave()
    expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' })
    // answered at once, but the engine ends the check (and frees its one-check slot) only later: cancelling until then
    expect(s.getState().fullwave.running).toMatchObject({ fwJobId: 'fw1', cancelling: true })
    expect(s.getState().fullwave.cancelled).toBeUndefined()
    release(); await run // the result is the engine's 1008: the check has ended
    expect(s.getState().fullwave.running).toBeUndefined()
    expect(s.getState().fullwave.error).toBeUndefined(); expect(s.getState().fullwave.result).toBeUndefined()
    expect(s.getState().fullwave.cancelled).toEqual({ message: 'cancelled', finished: 7, runs: 8 })
    // the next run clears it
    client.on('pdn.fullwave.result', answer as any)
    await s.getState().runFullwave()
    expect(s.getState().fullwave.cancelled).toBeUndefined(); expect(s.getState().fullwave.result).toBeDefined()
  })

  test('a check the engine cancels itself (1008) says so', async () => {
    await setup()
    await s.getState().estimateFullwave()
    client.fail('pdn.fullwave.result', 1008, 'cancelled: the engine is shutting down')
    await s.getState().runFullwave()
    expect(s.getState().fullwave.cancelled).toEqual({ message: 'cancelled: the engine is shutting down', finished: 0, runs: 1 })
    expect(s.getState().fullwave.error).toBeUndefined()
  })

  test('a cancel the engine answers too late for (already finished) keeps the result', async () => {
    await setup()
    await s.getState().estimateFullwave()
    let release!: () => void
    const answer = fw.answers()['pdn.fullwave.result'] as (p: any) => unknown
    client.on('pdn.fullwave.result', (p: any) => new Promise(res => { release = () => res(answer(p)) }))
    client.on('pdn.fullwave.cancel', () => ({ cancelled: false }))
    const run = s.getState().runFullwave()
    await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
    await s.getState().cancelFullwave()
    release(); await run
    expect(s.getState().fullwave.result).toBeDefined(); expect(s.getState().fullwave.cancelled).toBeUndefined()
  })

  test('a result that could not be compared is kept and logged as such', async () => {
    await setup()
    fw.result = { comparison: null, notes: ['not compared: the band [1.2 GHz, 1 GHz] is empty'] }
    await check()
    expect(s.getState().fullwave.result!.comparison).toBeNull()
    expect(s.getState().log.some(l => l.text === 'full-wave check done · not compared')).toBe(true)
  })

  test('an estimate without openEMS says it is not found', async () => {
    await setup()
    fw.openems = { found: false, path: null, version: null }
    await s.getState().estimateFullwave()
    expect(s.getState().fullwave.estimate).toBeUndefined()
    expect(s.getState().fullwave.estimateError).toMatch(/^openEMS not found/)
    expect(s.getState().fullwave.openems).toEqual({ found: false, path: null, version: null })
  })

  describe('a check stays with its PDN job and rail', () => {
    const hold = () => {
      let release!: () => void
      client.on('pdn.fullwave.result', () => new Promise(res => { release = () => res(fakeFullwaveResult()) }))
      return () => release()
    }
    test('a PDN re-run mid-run: the result is not stored and the orphaned run is cancelled', async () => {
      await setup()
      await s.getState().estimateFullwave()
      const release = hold()
      const run = s.getState().runFullwave()
      await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
      await s.getState().runPdn()
      expect(s.getState().pdn.jobId).toBe('p2')
      release(); await run
      await vi.waitFor(() => expect(client.count('pdn.fullwave.cancel')).toBe(1))
      expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' })
      expect(s.getState().fullwave.result).toBeUndefined(); expect(s.getState().fullwave.forPdnJob).toBeUndefined(); expect(s.getState().fullwave.running).toBeUndefined()
    })
    test('a rail switch mid-run: the same', async () => {
      client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail, { ...rail, net: 'V2' }], overrides: {} })
      await setup()
      await s.getState().estimateFullwave()
      const release = hold()
      const run = s.getState().runFullwave()
      await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
      s.getState().setActiveRail(1)
      release(); await run
      await vi.waitFor(() => expect(client.count('pdn.fullwave.cancel')).toBe(1))
      expect(s.getState().fullwave.result).toBeUndefined(); expect(s.getState().fullwave.forPdnJob).toBeUndefined()
    })
    // the first run's result call stays open (as a long check does); the others answer as the fake does
    const holdFirst = () => {
      const answer = fw.answers()['pdn.fullwave.result'] as (p: any) => unknown
      let release!: () => void
      client.on('pdn.fullwave.result', (p: any) => (p.fw_job_id === 'fw1' ? new Promise((res, rej) => { release = () => { try { res(answer(p)) } catch (e: any) { rej(new EngineError(e.code, e.message)) } } }) : answer(p)))
      return () => release()
    }
    const order = () => client.calls.map(c => c.method).filter(m => m === 'pdn.fullwave.cancel' || m === 'pdn.fullwave.run')
    test('a PDN re-run then an immediate new run: the orphan is cancelled first and the new run waits until it has ended', async () => {
      await setup()
      await s.getState().estimateFullwave()
      const release = holdFirst()
      const first = s.getState().runFullwave()
      await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
      await s.getState().runPdn()
      expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' }) // sent at the switch, before the old run says anything
      expect(s.getState().fullwave.ending).toBe(true) // the engine still holds its one-check slot for it
      // the engine estimates and runs only once no check runs: both wait until the dropped check has ended
      const next = s.getState().estimateFullwave().then(() => s.getState().runFullwave())
      await new Promise(r => setTimeout(r, 10))
      expect(client.count('pdn.fullwave.estimate')).toBe(1)
      expect(order()).toEqual(['pdn.fullwave.run', 'pdn.fullwave.cancel']) // not sent while the dropped check runs on
      release(); await first // the dropped check has ended (1008)
      await next
      expect(order()).toEqual(['pdn.fullwave.run', 'pdn.fullwave.cancel', 'pdn.fullwave.run'])
      expect(s.getState().fullwave.ending).toBeFalsy()
      expect(s.getState().fullwave.error).toBeUndefined(); expect(s.getState().fullwave.result).toBeDefined(); expect(s.getState().fullwave.forPdnJob).toBe('p2')
      expect(client.count('pdn.fullwave.cancel')).toBe(1)
    })
    test('a rail switch then an immediate new run: the same', async () => {
      client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail, { ...rail, net: 'V2' }], overrides: {} })
      await setup()
      await s.getState().estimateFullwave()
      const release = holdFirst()
      const first = s.getState().runFullwave()
      await vi.waitFor(() => expect(s.getState().fullwave.running?.fwJobId).toBe('fw1'))
      s.getState().setActiveRail(1)
      expect(client.last('pdn.fullwave.cancel').params).toEqual({ fw_job_id: 'fw1' })
      await s.getState().runPdn()
      const next = s.getState().estimateFullwave().then(() => s.getState().runFullwave())
      await new Promise(r => setTimeout(r, 10))
      expect(order()).toEqual(['pdn.fullwave.run', 'pdn.fullwave.cancel'])
      release(); await first
      await next
      expect(order()).toEqual(['pdn.fullwave.run', 'pdn.fullwave.cancel', 'pdn.fullwave.run'])
      expect(s.getState().fullwave.error).toBeUndefined(); expect(s.getState().fullwave.result).toBeDefined()
    })
    // the run call itself is still pending when the run is dropped; the engine starts it (and refuses a concurrent one) when it answers
    describe('dropped before pdn.fullwave.run answers', () => {
      const holdRun = () => {
        const answer = fw.answers()['pdn.fullwave.run'] as (p: any) => unknown
        let release!: () => void
        client.on('pdn.fullwave.run', (p: any) => new Promise((res, rej) => { release = () => { try { res(answer(p)) } catch (e: any) { rej(new EngineError(e.code, e.message)) } } }))
        return { release: () => release(), answer }
      }
      const scenario = async (drop: () => Promise<void> | void) => {
        await s.getState().estimateFullwave()
        const { release, answer } = holdRun()
        const first = s.getState().runFullwave()
        await vi.waitFor(() => expect(client.count('pdn.fullwave.run')).toBe(1))
        await drop()
        await s.getState().runPdn()
        client.on('pdn.fullwave.run', answer as any)
        // the estimate and the run wait until the dropped check has ended (its run answered, cancelled, its result 1008)
        const next = s.getState().estimateFullwave().then(() => s.getState().runFullwave())
        release(); await first; await next
        expect(client.calls.filter(c => c.method === 'pdn.fullwave.cancel').map(c => c.params)).toEqual([{ fw_job_id: 'fw1' }])
        expect(s.getState().fullwave.error).toBeUndefined(); expect(s.getState().fullwave.result).toBeDefined()
      }
      test('PDN re-run', async () => {
        await setup()
        await scenario(() => s.getState().runPdn())
      })
      test('rail switch', async () => {
        client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail, { ...rail, net: 'V2' }], overrides: {} })
        await setup()
        await scenario(() => { s.getState().setActiveRail(1) })
      })
      test('project reopen', async () => {
        await setup()
        await scenario(() => s.getState().openProject('/p/demo.project.toml'))
      })
    })
    test('a failed PDN run clears the full-wave result with the PDN result', async () => {
      await setup()
      await check()
      expect(s.getState().fullwave.result).toBeDefined()
      client.failPdn(1001, 'net VDD not found')
      await s.getState().runPdn()
      expect(s.getState().pdn.result).toBeUndefined(); expect(s.getState().fullwave.result).toBeUndefined(); expect(s.getState().fullwave.forPdnJob).toBeUndefined()
    })
  })

  test('report export passes fw_job_id', async () => {
    await setup()
    await s.getState().runDc()
    await check('full', 'standard')
    expect(signoffPdn(s.getState()).result!.fullwave).toMatchObject({ fw_job_id: 'fw1', used: true })
    await s.getState().exportReport('html')
    expect(client.last('report.export').params).toMatchObject({ pdn_job_id: 'p1', fw_job_id: 'fw1' })
    // a quick check is applied too (its disagreement is a warning in the report)
    await check('quick')
    await s.getState().exportReport('html')
    expect(client.last('report.export').params).toMatchObject({ pdn_job_id: 'p1', fw_job_id: 'fw2' })
    // a check the engine judges stale for the PDN job is not applied, nor sent
    await s.getState().runPdn()
    fw.stale = true
    await check('quick')
    expect(s.getState().fullwave.result!.fw_job_id).toBe('fw3')
    await s.getState().exportReport('html')
    expect(client.last('report.export').params.pdn_job_id).toBe('p2')
    expect(client.last('report.export').params.fw_job_id).toBeUndefined()
    // nor is a stale one (the board changed): the PDN result is stale too, so the engine runs the rail's PDN itself
    fw.stale = false
    await check('quick')
    s.getState().markBoardChanged('edit')
    await s.getState().exportReport('html')
    expect(client.last('report.export').params.pdn_job_id).toBeUndefined()
    expect(client.last('report.export').params.fw_job_id).toBeUndefined()
  })

  test('a check the engine no longer keeps is dropped from the sign-off and the report is written without it', async () => {
    await setup()
    await s.getState().runDc()
    await check('full', 'standard')
    client.on('report.export', (p: any) => {
      if (p.fw_job_id) throw new EngineError(1004, `fw_job_id '${p.fw_job_id}': result no longer available; run the check again`)
      return { path: p.path, verdict: 'PASS' }
    })
    await s.getState().exportReport('html')
    expect(client.count('report.export')).toBe(2)
    expect(client.last('report.export').params.fw_job_id).toBeUndefined()
    expect(client.count('pdn.start')).toBe(1) // nothing run again
    expect(signoffPdn(s.getState()).result).toBe(s.getState().pdn.result)
    expect(s.getState().fullwave.notApplied).toBe('the engine no longer keeps the check, run it again')
  })

  test('a PDN job evicted on report export is run again, which drops the applied check: the log says it no longer applies', async () => {
    await setup()
    await s.getState().runDc()
    await check('full', 'standard')
    expect(signoffPdn(s.getState()).result!.fullwave).toMatchObject({ fw_job_id: 'fw1', used: true })
    client.on('report.export', (p: any) => {
      if (p.pdn_job_id === 'p1') throw new EngineError(1004, "job 'p1': result no longer available; run again")
      return { path: p.path, verdict: 'PASS' }
    })
    await s.getState().exportReport('html')
    expect(client.count('report.export')).toBe(2)
    expect(client.last('report.export').params).toMatchObject({ pdn_job_id: 'p2' })
    expect(client.last('report.export').params.fw_job_id).toBeUndefined()
    const line = s.getState().log.find(l => /full-wave check/.test(l.text) && /no longer applies/.test(l.text))
    expect(line?.text).toBe('the full-wave check applied to the PDN result no longer applies: the PDN analysis was run again, so the report is written without it (run the check again to apply it)')
  })

  test('a failed check keeps the engine message', async () => {
    await setup()
    await s.getState().estimateFullwave()
    client.fail('pdn.fullwave.run', 1007, 'openEMS not found: give its path with pdn.fullwave.locate (or set EMSOLVER_OPENEMS)')
    await s.getState().runFullwave()
    expect(s.getState().fullwave.error).toBe('openEMS not found: give its path with pdn.fullwave.locate (or set EMSOLVER_OPENEMS)'); expect(s.getState().fullwave.running).toBeUndefined()
  })
})
