import { vi } from 'vitest'
import { FakeClient } from './fakeClient'
import { createAppStore } from './store'
import { FakeLink } from '../link/fakeLink'
import type { Platform } from '../platform/platform'
import type { Finding, Rail } from '../engine/types'

// Task 14: findings to KiCad, refill, markers, net classes, stackup (store side).
const rail: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const board = { board_id: 'b1', layers: LAYERS, nets: ['GND', 'VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] }
const SOCK = 'ipc:///tmp/kicad/api.sock'
const SHA = 'a'.repeat(64), SNAP = '/tmp/snap/live-aaaaaaaaaaaa.kicad_pcb.zst'
const liveBoard = { ...board, board_id: 'live-aaaaaaaaaaaa', live: true, sha256: SHA }
function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
const finding = (over: Partial<Finding>): Finding => ({
  id: 'IR-001', severity: 'fail', rule: 'DC-DROP', title: 't', why: 'w', fix: 'f', net: 'VDD', layer: 'F.Cu', at_mm: [1.5, 2.5],
  f_hz: null, value: '35.5 mV', limit: '25.5 mV', parts: [], vias: [], items: [], ...over,
})
const via = (i: number, current: number, over: Record<string, unknown> = {}) => ({
  name: `via ${i}`, at_mm: [i, 0], net: 'VDD', from_layer: 'F.Cu', to_layer: 'B.Cu', current_a: current, connected: true, limit_a: null, uuid: `uuid-${i}`, ...over,
})
const dcWire = (over: Record<string, unknown> = {}) => ({
  converged: true, delta: 0.001, h_mm: 0.2, max_drop_v: 0.02, band_v: [0.03, 0.04], budget_v: 0.03, passed: true, load_drops: {}, pad_drops: {},
  grid: { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 2, ny: 2, layers: LAYERS },
  drop_mv: LAYERS.map(() => b64([1, 2, 3, 4])), j_a_per_mm: LAYERS.map(() => b64([4, 3, 2, 1])),
  warnings: [], via_current_max_a: 0, vias: [], findings: [], ...over,
})
const pdnWire = {
  f: [1], z: [1], z_lo: [1], z_hi: [1], z_target: 1, f_max: 1, markers: { M1: null, M2: [1, 1], M3: null },
  unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [],
}

let client: FakeClient, link: FakeLink, s: ReturnType<typeof createAppStore>
const flush = () => new Promise(r => setTimeout(r, 0))
const logs = () => s.getState().log
const has = (level: string, text: string) => logs().some(l => l.level === level && l.text === text)

function mk(kicad?: Partial<NonNullable<Platform['kicad']>>) {
  client = new FakeClient(); link = new FakeLink()
  client.on('project.open', { path: '/p/demo.project.toml', board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} })
  client.on('board.open', (p: any) => (p.live ? liveBoard : board))
  client.on('board.geometry', (p: any) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  client.on('nets.classify', (p: any) => board.nets.map(n => ({ net: n, cls: 'low_speed', rule: 6, reason: 'x', confirmed: false })))
  client.on('dc.run', (_p: any, n: number) => ({ job_id: `j${n}` }))
  client.on('dc.result', dcWire())
  client.onPdn(pdnWire)
  client.on('board.close', { closed: true })
  client.on('board.compare_stackup', { same: true, differences: [] })
  link.on('link.snapshot', () => ({ path: SNAP, sha256: SHA, bytes: 10, ms: 1 }))
  link.on('link.board_hash', () => ({ sha256: SHA, ms: 1, fresh: true }))
  link.on('link.refill', { ms: 5 })
  link.on('link.select', { selected: 1 })
  link.on('link.markers.place', { placed: 1 })
  link.on('link.markers.clear', { removed: 2 })
  link.on('link.netclasses', { classes: {} })
  link.on('link.stackup', { layers: [] })
  const p: Platform = {
    openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
    kicad: {
      startLink: async () => link, stopLink: async () => {}, onHandoff: () => () => {},
      pluginStatus: async () => ({ installed: [], targets: [] }), installPlugin: async () => ({ installed: [] }), removePlugin: async () => ({ removed: [] }),
      snapshotDir: async () => '/tmp/snap', ...kicad,
    },
  }
  s = createAppStore(client.asClient(), p)
  s.getState().setCloseGuard(async () => true)
}
const linked = async () => { await s.getState().openProject('/p/demo.project.toml'); await s.getState().handoff(SOCK); await flush() }
const selects = () => link.sent.filter(m => m.method === 'link.select').map(m => m.params)

describe('findings to KiCad', () => {
  beforeEach(() => mk())

  test('select in KiCad sends the finding\'s items', async () => {
    await linked()
    await s.getState().selectInKicad(['u1', 'u2'])
    expect(selects().at(-1)).toEqual({ uuids: ['u1', 'u2'], zoom: true })
  })

  test('select in KiCad does nothing when not linked', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().selectInKicad(['u1'])
    expect(link.count('link.select')).toBe(0)
  })

  test('top vias selects ten uuids by current', async () => {
    const vias = [...Array.from({ length: 12 }, (_, i) => via(i, (i % 2 ? -1 : 1) * (i + 1))),
      via(20, 99, { uuid: '' }), via(21, 98, { connected: false }), via(22, 0.5, { connected: true, uuid: 'uuid-22' })]
    client.on('dc.result', dcWire({ vias }))
    await linked()
    await s.getState().runDc()
    await s.getState().selectTopVias()
    const req = selects().at(-1)
    expect(req.zoom).toBe(true)
    expect(req.uuids).toEqual(['uuid-11', 'uuid-10', 'uuid-9', 'uuid-8', 'uuid-7', 'uuid-6', 'uuid-5', 'uuid-4', 'uuid-3', 'uuid-2'])
  })

  test('top vias with fewer than ten sends them all, nothing sends nothing', async () => {
    client.on('dc.result', dcWire({ vias: [via(1, 1), via(2, 3)] }))
    await linked()
    await s.getState().runDc()
    await s.getState().selectTopVias()
    expect(selects().at(-1).uuids).toEqual(['uuid-2', 'uuid-1'])
    client.on('dc.result', dcWire({ vias: [] }))
    await s.getState().runDc()
    const n = link.count('link.select')
    await s.getState().selectTopVias()
    expect(link.count('link.select')).toBe(n)
  })
})

describe('top vias and geometry', () => {
  beforeEach(() => mk())
  test('top vias is disabled or sends nothing when the shown result is for other geometry', async () => {
    client.on('dc.result', dcWire({ vias: [via(1, 1), via(2, 3)] }))
    await linked()
    await s.getState().runDc()
    s.setState({ geometry: { ...s.getState().geometry } }) // the geometry the result was solved on is gone
    expect(s.getState().dc.forGeometry).not.toBe(s.getState().geometry)
    await s.getState().selectTopVias()
    expect(link.count('link.select')).toBe(0)
  })
})

describe('refill', () => {
  beforeEach(() => mk())

  test('refill on a live board re-solves', async () => {
    await linked()
    await s.getState().solveLive()
    expect(s.getState().project!.board.board_id).toBe('live-aaaaaaaaaaaa')
    const snaps = link.count('link.snapshot'), runs = client.count('dc.run')
    await s.getState().refillZones()
    expect(link.count('link.refill')).toBe(1)
    expect(link.count('link.snapshot')).toBe(snaps + 1)
    expect(client.count('dc.run')).toBe(runs + 1)
  })

  test('refill on a file board asks to save', async () => {
    await linked()
    await s.getState().refillZones()
    expect(link.count('link.refill')).toBe(1)
    expect(link.count('link.snapshot')).toBe(0)
    expect(has('info', 'Zones refilled in KiCad: save the board in KiCad to update the file')).toBe(true)
  })

  test('refill is one at a time and shows busy', async () => {
    await linked()
    let done!: () => void
    link.on('link.refill', () => new Promise(res => { done = () => res({ ms: 1 }) }) as any)
    const a = s.getState().refillZones()
    await flush()
    expect(s.getState().refilling).toBe(true)
    void s.getState().refillZones()
    await flush()
    expect(link.count('link.refill')).toBe(1)
    done(); await a
    expect(s.getState().refilling).toBe(false)
  })

  test('refill never runs while a run is in progress or when not linked', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().refillZones()
    expect(link.count('link.refill')).toBe(0)
    await linked()
    client.on('dc.result', () => new Promise(() => {}))
    void s.getState().runDc()
    await flush()
    expect(s.getState().running).toBe('dc')
    await s.getState().refillZones()
    expect(link.count('link.refill')).toBe(0)
  })

  test('refill then a Solve live that cannot run says why', async () => {
    await linked()
    await s.getState().solveLive()
    let done!: () => void
    link.on('link.refill', () => new Promise(res => { done = () => res({ ms: 1 }) }) as any)
    const a = s.getState().refillZones()
    await flush()
    client.on('dc.result', () => new Promise(() => {}))
    void s.getState().runDc()
    await flush()
    expect(s.getState().running).toBe('dc')
    const snaps = link.count('link.snapshot')
    done(); await a
    expect(link.count('link.snapshot')).toBe(snaps)
    expect(logs().filter(l => l.level === 'info' && l.text.startsWith('Solve live board skipped: ')).length).toBe(1)
  })

  test('Solve live board does nothing while a refill runs', async () => {
    await linked()
    let done!: () => void
    link.on('link.refill', () => new Promise(res => { done = () => res({ ms: 1 }) }) as any)
    const a = s.getState().refillZones()
    await flush()
    await s.getState().solveLive()
    expect(link.count('link.snapshot')).toBe(0)
    done(); await a
  })

  test('refill timeout and failure are logged', async () => {
    await linked()
    link.fail('link.refill', 2006, 'KiCad busy')
    await s.getState().refillZones()
    expect(has('warn', 'Refill zones in KiCad did not finish within 60 s: KiCad may still be filling')).toBe(true)
    expect(s.getState().refilling).toBe(false)
    link.fail('link.refill', 2004, 'no board open in KiCad')
    await s.getState().refillZones()
    expect(logs().filter(l => l.level === 'error' && l.text.includes('Refill zones in KiCad failed')).length).toBe(1)
  })
})

describe('markers', () => {
  beforeEach(() => mk())
  const withFindings = async (fs: Finding[]) => {
    client.on('dc.result', dcWire({ findings: fs }))
    await linked()
    await s.getState().runDc()
  }

  test('place markers labels findings', async () => {
    await withFindings([
      finding({}),
      finding({ id: 'VIA-001', at_mm: [3, 4], value: '2.37 A\n  extra ' }),
      finding({ id: 'PDN-001', at_mm: null, f_hz: 1e6, value: '13.9 mΩ' }),
    ])
    await s.getState().placeMarkers()
    expect(link.sent.find(m => m.method === 'link.markers.place')!.params).toEqual({ markers: [
      { label: 'CopperEM IR-001 35.5 mV', at_mm: [1.5, 2.5] },
      { label: 'CopperEM VIA-001 2.37 A extra', at_mm: [3, 4] },
    ] })
  })

  test('place markers with no positioned findings logs and sends nothing', async () => {
    await withFindings([finding({ at_mm: null, f_hz: 1 })])
    await s.getState().placeMarkers()
    expect(link.count('link.markers.place')).toBe(0)
    expect(logs().some(l => l.level === 'info' && l.text.includes('No findings with a board position'))).toBe(true)
  })

  test('markers refused shows the layer message', async () => {
    await withFindings([finding({})])
    const msg = 'User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, then place the markers again'
    link.fail('link.markers.place', 2005, msg)
    await s.getState().placeMarkers()
    expect(s.getState().notice).toEqual({ title: 'Place markers in KiCad', text: msg })
    expect(has('error', `Place markers in KiCad failed: ${msg}`)).toBe(true)
    s.getState().dismissNotice()
    expect(s.getState().notice).toBeNull()
  })

  test('clear markers calls the link without asking', async () => {
    await linked()
    await s.getState().clearMarkers()
    expect(link.count('link.markers.clear')).toBe(1)
  })

  test('markers do nothing when not linked and never run by themselves', async () => {
    await s.getState().openProject('/p/demo.project.toml')
    await s.getState().placeMarkers(); await s.getState().clearMarkers()
    expect(link.count('link.markers.place') + link.count('link.markers.clear')).toBe(0)
    await linked(); await s.getState().runAll()
    expect(link.count('link.markers.place') + link.count('link.markers.clear') + link.count('link.refill')).toBe(0)
  })
})

describe('net classes and stackup', () => {
  beforeEach(() => mk())
  const STACK = { layers: [{ name: 'F.Cu', type: 'copper', thickness_mm: 0.035, parts: [] }] }

  test('netclasses reach the classifier', async () => {
    link.on('link.netclasses', { classes: { VDD: 'Power', GND: 'Default' } })
    await linked()
    await vi.waitFor(() => expect(client.last('nets.classify').params.netclasses).toEqual({ VDD: 'Power', GND: 'Default' }))
    expect(client.last('nets.classify').params.board_id).toBe('b1')
  })

  test('without classes the board is not re-classified', async () => {
    await linked()
    expect(client.count('nets.classify')).toBe(1)
  })

  test('later classify calls keep the netclasses', async () => {
    link.on('link.netclasses', { classes: { VDD: 'Power' } })
    await linked()
    await vi.waitFor(() => expect(client.count('nets.classify')).toBe(2))
    await s.getState().classify()
    expect(client.last('nets.classify').params.netclasses).toEqual({ VDD: 'Power' })
  })

  test('stackup differences are logged', async () => {
    link.on('link.stackup', STACK)
    client.on('board.compare_stackup', { same: false, differences: ['B.Cu: thickness 35.0 µm in the board file, 18.0 µm in KiCad', 'dielectric between F.Cu and In1.Cu: εr 4.30 in the board file, 4.10 in KiCad'] })
    await linked()
    await vi.waitFor(() => expect(s.getState().stackupDiffers).toBe(true))
    expect(client.last('board.compare_stackup').params).toEqual({ board_id: 'b1', stackup: STACK.layers })
    expect(logs().filter(l => l.level === 'warn' && l.text.includes('Stackup')).map(l => l.text)).toEqual([
      'Stackup differs from KiCad: B.Cu: thickness 35.0 µm in the board file, 18.0 µm in KiCad',
      'Stackup differs from KiCad: dielectric between F.Cu and In1.Cu: εr 4.30 in the board file, 4.10 in KiCad',
    ])
  })

  test('the stackup flag clears on the next board open', async () => {
    client.on('board.compare_stackup', { same: false, differences: ['x'] })
    await linked()
    await vi.waitFor(() => expect(s.getState().stackupDiffers).toBe(true))
    client.on('board.open', { ...board, board_id: 'b2' })
    client.on('board.compare_stackup', { same: true, differences: [] })
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await vi.waitFor(() => expect(client.count('board.compare_stackup')).toBe(2))
    expect(s.getState().stackupDiffers).toBe(false)
  })

  test('a sync runs once per board and link connection', async () => {
    await linked()
    expect(link.count('link.netclasses')).toBe(1); expect(link.count('link.stackup')).toBe(1)
    await s.getState().openBoard('/p/demo.kicad_pcb') // the same board id
    await flush()
    expect(link.count('link.netclasses')).toBe(1)
    client.on('board.open', { ...board, board_id: 'b2' })
    await s.getState().openBoard('/p/demo.kicad_pcb')
    await vi.waitFor(() => expect(link.count('link.netclasses')).toBe(2))
    expect(link.count('link.stackup')).toBe(2)
  })

  test('opening another board while linked does not sync KiCad\'s data onto it', async () => {
    link.on('link.netclasses', { classes: { VDD: 'Power' } })
    client.on('board.compare_stackup', { same: false, differences: ['x'] })
    await linked()
    await vi.waitFor(() => expect(s.getState().stackupDiffers).toBe(true))
    expect(link.count('link.netclasses')).toBe(1)
    client.on('board.open', { ...board, board_id: 'b2' })
    await s.getState().openBoard('/q/other.kicad_pcb')
    await flush(); await flush()
    expect(s.getState().link.state).toBe('other-board')
    expect(link.count('link.netclasses')).toBe(1)
    expect(link.count('link.stackup')).toBe(1)
    expect(client.calls.filter(m => m.method === 'nets.classify' && (m.params as any).board_id === 'b2' && (m.params as any).netclasses).length).toBe(0)
    expect(s.getState().stackupDiffers).toBe(false)
  })

  test('re-opening a synced board keeps its KiCad net classes', async () => {
    link.on('link.netclasses', { classes: { VDD: 'Power' } })
    await linked()
    await vi.waitFor(() => expect(client.count('nets.classify')).toBe(2))
    await s.getState().solveLive() // a live board: another board id
    await flush()
    expect(s.getState().project!.board.board_id).toBe('live-aaaaaaaaaaaa')
    await s.getState().openBoard('/p/demo.kicad_pcb') // board b1 again: its key was synced already
    await flush()
    expect(s.getState().project!.board.board_id).toBe('b1')
    expect(client.last('nets.classify').params.board_id).toBe('b1')
    expect(client.last('nets.classify').params.netclasses).toEqual({ VDD: 'Power' })
    await s.getState().classify()
    expect(client.last('nets.classify').params.netclasses).toEqual({ VDD: 'Power' })
  })

  test('a sync classify never overwrites a newer override classify', async () => {
    link.on('link.netclasses', { classes: { VDD: 'Power' } })
    const row = (cls: string) => board.nets.map(n => ({ net: n, cls, rule: 6, reason: 'x', confirmed: false }))
    let n = 0, release!: () => void
    client.on('nets.classify', () => {
      n++
      if (n === 2) return new Promise(res => { release = () => res(row('old')) }) // the sync's classify
      return row(n === 1 ? 'initial' : 'new')
    })
    await linked()
    await vi.waitFor(() => expect(n).toBe(2))
    expect(s.getState().classifying).toBe(true)
    await s.getState().overrideClasses({ VDD: 'power' as never })
    expect(s.getState().classes[0].cls).toBe('new')
    release(); await flush(); await flush()
    expect(s.getState().classes[0].cls).toBe('new')
    expect(s.getState().classifying).toBe(false)
  })

  test('an unsupported call is logged once at info and solving goes on', async () => {
    link.fail('link.netclasses', 2003, 'not supported by this KiCad')
    link.fail('link.stackup', 2003, 'not supported by this KiCad')
    await linked()
    await flush()
    expect(logs().filter(l => l.level === 'info' && l.text.includes('not supported by this KiCad')).length).toBe(2)
    expect(s.getState().stackupDiffers).toBe(false)
    expect(client.count('nets.classify')).toBe(1)
    await s.getState().runAll()
    expect(client.count('dc.run')).toBe(1)
  })
})

describe('plugin status', () => {
  test('remove is only possible when something is installed', async () => {
    const removed: string[][] = []
    mk({ pluginStatus: async () => ({ installed: ['/k/10.0/3rdparty/plugins/dev.copperem.kicad'], targets: ['/k/10.0/3rdparty/plugins/dev.copperem.kicad'] }),
      removePlugin: async () => { removed.push(['x']); return { removed: ['/k/10.0/3rdparty/plugins/dev.copperem.kicad'] } } })
    await s.getState().refreshPlugin()
    expect(s.getState().plugin).toEqual({ desktop: true, installed: ['/k/10.0/3rdparty/plugins/dev.copperem.kicad'] })
    await s.getState().removePlugin()
    expect(removed.length).toBe(1)
    expect(has('info', 'Removed KiCad plugin: /k/10.0/3rdparty/plugins/dev.copperem.kicad')).toBe(true)
  })

  test('a platform without KiCad support is not desktop from the start', () => {
    mk()
    const bare = createAppStore(client.asClient(), { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} })
    expect(bare.getState().plugin).toEqual({ desktop: false, installed: [] })
  })

  test('a status error does not show the desktop hint on desktop', async () => {
    mk({ pluginStatus: async () => { throw new Error('config folder not readable') } })
    await s.getState().refreshPlugin()
    const pl = s.getState().plugin!
    expect(pl.desktop).toBe(true)
    expect(pl.installed).toBeNull() // unknown: Remove stays enabled and reports what it finds
    expect(logs().filter(l => l.level === 'info' && l.text.includes('config folder not readable')).length).toBe(1)
    await s.getState().refreshPlugin()
    expect(logs().filter(l => l.text.includes('config folder not readable')).length).toBe(1)
  })

  test('Remove runs when the status is unknown', async () => {
    const removePlugin = vi.fn(async () => ({ removed: [] as string[] }))
    mk({ pluginStatus: async () => { throw new Error('boom') }, removePlugin })
    await s.getState().refreshPlugin()
    await s.getState().removePlugin()
    expect(removePlugin).toHaveBeenCalledTimes(1)
  })
})

describe('final review: markers, stuck link calls', () => {
  beforeEach(() => mk())

  test('place markers sends nothing when the shown result is for other geometry', async () => {
    client.on('dc.result', dcWire({ findings: [finding({ id: 'IR-001' })] }))
    await linked()
    await s.getState().runDc()
    s.setState({ geometry: { ...s.getState().geometry } }) // the geometry the result was solved on is gone
    expect(s.getState().dc.forGeometry).not.toBe(s.getState().geometry)
    await s.getState().placeMarkers()
    expect(link.count('link.markers.place')).toBe(0)
    expect(has('info', 'No findings with a board position to mark in KiCad')).toBe(true)
  })

  test('a stuck snapshot does not block Run all', async () => {
    await linked()
    vi.useFakeTimers()
    try {
      link.hang('link.snapshot')
      const p = s.getState().solveLive()
      await vi.advanceTimersByTimeAsync(0)
      expect(s.getState().running).toBe('live')
      await vi.advanceTimersByTimeAsync(90_000)
      await p
      expect(s.getState().running).toBeNull()
      expect(logs().filter(l => l.level === 'warn' && l.text === 'Solve live board: the KiCad link did not answer within 90 s')).toHaveLength(1)
      expect(logs().filter(l => l.level === 'error')).toHaveLength(0)
      const runs = client.count('dc.run')
      await s.getState().runAll()
      expect(client.count('dc.run')).toBe(runs + 1)
      link.on('link.snapshot', () => ({ path: SNAP, sha256: SHA, bytes: 10, ms: 1 }))
      await s.getState().solveLive() // Solve live works again
      expect(s.getState().project!.board.board_id).toBe('live-aaaaaaaaaaaa')
    } finally { vi.useRealTimers() }
  })

  test('a stuck refill stops showing busy after 75 s', async () => {
    await linked()
    vi.useFakeTimers()
    try {
      link.hang('link.refill')
      const p = s.getState().refillZones()
      await vi.advanceTimersByTimeAsync(0)
      expect(s.getState().refilling).toBe(true)
      await vi.advanceTimersByTimeAsync(75_000)
      await p
      expect(s.getState().refilling).toBe(false)
      expect(logs().filter(l => l.level === 'warn' && l.text === 'Refill zones in KiCad: the KiCad link did not answer within 75 s')).toHaveLength(1)
      link.on('link.refill', { ms: 5 })
      await s.getState().refillZones()
      expect(link.count('link.refill')).toBe(2)
    } finally { vi.useRealTimers() }
  })

  test('an engine restart clears a stuck Solve live and a stuck refill', async () => {
    await linked()
    link.hang('link.snapshot')
    void s.getState().solveLive()
    await flush()
    expect(s.getState().running).toBe('live')
    const c2 = new FakeClient()
    for (const m of ['board.open', 'board.geometry', 'nets.classify', 'dc.run', 'dc.result', 'pdn.start', 'pdn.result', 'board.close', 'engine.version'])
      c2.on(m, m === 'engine.version' ? { version: '0.1.0' } : (client as any).handlers.get(m))
    await s.getState().restart(async () => c2.asClient())
    expect(s.getState().running).toBeNull()
    const runs = c2.count('dc.run')
    await s.getState().runAll()
    expect(c2.count('dc.run')).toBe(runs + 1)
    link.hang('link.refill')
    void s.getState().refillZones()
    await flush()
    expect(s.getState().refilling).toBe(true)
    const c3 = new FakeClient()
    for (const m of ['board.open', 'board.geometry', 'nets.classify', 'board.close', 'engine.version'])
      c3.on(m, m === 'engine.version' ? { version: '0.1.0' } : (client as any).handlers.get(m))
    await s.getState().restart(async () => c3.asClient())
    expect(s.getState().refilling).toBe(false)
    link.on('link.refill', { ms: 5 })
    await s.getState().refillZones()
    expect(link.count('link.refill')).toBe(2)
  })

  test('a replaced link clears a stuck Solve live', async () => {
    await linked()
    link.hang('link.snapshot')
    const stuck = s.getState().solveLive()
    await flush()
    expect(s.getState().running).toBe('live')
    const old = link
    link = old.fork()
    link.on('link.snapshot', () => ({ path: SNAP, sha256: SHA, bytes: 10, ms: 1 }))
    await s.getState().linkConnect('ipc:///tmp/kicad/other.sock')
    await flush()
    expect(s.getState().running).toBeNull()
    await stuck
    expect(s.getState().running).toBeNull()
  })
})
