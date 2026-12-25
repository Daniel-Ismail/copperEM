// @vitest-environment node
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { createServer } from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import WebSocket from 'ws'
import { EngineClient, EngineError } from './rpc'
import { WebSocketTransport } from './transport'
import { decodeDcResult, decodeF32 } from './decode'
import { pdnModel, type Rail } from './types'
import { dcTags, pdnTags, railStatus } from '../nets/status'

const here = path.dirname(fileURLToPath(import.meta.url))
const appDir = path.resolve(here, '..', '..')
const DEMO = path.resolve(appDir, '..', 'examples', 'demo', 'demo.kicad_pcb')
const DEMO_RAIL: Rail = {
  net: '+0V85_CORE', ref_net: 'GND', voltage: 0.85, ripple_pct: 3.0, budget_pct: 3.0,
  load_step_a: 3.0, fmax_hz: 100e6, temp_c: 45.0,
  source: { ref: 'U3' },
  sinks: [{ ref: 'U1', current_a: 9.0 }, { ref: 'U5', current_a: 2.5 }],
  port: { ref: 'U1' },
  vrm: { r_ohm: 0.5e-3, l_h: 0.8e-9, source: 'user' },
}

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const s = createServer()
    s.listen(0, '127.0.0.1', () => {
      const { port } = s.address() as { port: number }
      s.close(() => resolve(port))
    })
    s.on('error', reject)
  })
}

function startBridge(env: Record<string, string> = {}): Promise<{ proc: ChildProcess; url: string }> {
  return freePort().then(port => new Promise((resolve, reject) => {
    const proc = spawn(process.execPath, [path.join(appDir, 'dev', 'bridge.mjs'), '--port', String(port)], {
      cwd: appDir, stdio: ['ignore', 'pipe', 'inherit'], env: { ...process.env, ...env },
    })
    let buf = ''
    proc.stdout!.on('data', d => {
      buf += d
      const m = /bridge listening on (ws:\/\/127\.0\.0\.1:\d+)/.exec(buf)
      if (m) resolve({ proc, url: m[1] })
    })
    proc.on('exit', code => reject(new Error(`bridge exited early: ${code}`)))
  }))
}

let bridge: ChildProcess
let url: string

beforeAll(async () => { ({ proc: bridge, url } = await startBridge()) }, 30_000)

afterAll(() => { bridge?.kill() })

// Node 22 has a global WebSocket, but the `ws` package is the one the bridge uses; make it the global here.
beforeAll(() => { (globalThis as any).WebSocket = WebSocket })

test('real engine: open, run DC, decode a map', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  expect((await c.call('engine.version', {})).version).toBe(JSON.parse(readFileSync(path.join(appDir, 'package.json'), 'utf8')).version)
  const b = await c.call('board.open', { path: DEMO })
  expect(b.layers).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'])
  const steps: number[] = []; c.onNotify('dc.progress', p => steps.push(p.step))
  const { job_id } = await c.call('dc.run', { board_id: b.board_id, rail: DEMO_RAIL })
  const r = await c.call('dc.result', { job_id })
  expect(r.converged).toBe(true); expect(steps.length).toBeGreaterThan(0)
  expect(decodeF32(r.drop_mv[2], r.grid.nx * r.grid.ny).length).toBe(r.grid.nx * r.grid.ny)
}, 60_000)

test('real engine: DC progress carries both phases, the return decodes, the scene decodes with the job\'s J', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  const b = await c.call('board.open', { path: DEMO })
  // on the demo U5's GND pad 3 is on copper not connected to U3's GND (return_error names it): U1 only, so the return solves
  const rail: Rail = { ...DEMO_RAIL, sinks: [{ ref: 'U1', current_a: 9.0 }], gnd_in_budget: true, computed_mount_l: true }
  const phases = new Set<string | undefined>(); c.onNotify('dc.progress', p => phases.add(p.phase))
  const { job_id } = await c.call('dc.run', { board_id: b.board_id, rail })
  const r = decodeDcResult(await c.call('dc.result', { job_id }))
  expect([...phases].sort()).toEqual(['rail', 'return'])
  expect(r.budget_mode).toBe('rail+return'); expect(r.return_error).toBeNull()
  expect(r.return!.net).toBe('GND'); expect(r.return!.j).toHaveLength(r.return!.grid.layers.length)
  expect(Object.keys(r.load_total_v!)).toEqual(['U1'])
  const s = await c.view3dScene({ board_id: b.board_id, rail, dc_job_id: job_id })
  expect(s.empty_reason).toBeNull(); expect(s.stale_keys).toEqual({ dc_job_id: job_id }); expect(s.dc_status!.budget_mode).toBe('rail+return')
  const sheets = s.layers.flatMap(l => Object.values(l.nets))
  expect(sheets.some(n => n.j && n.j.a_per_mm.length === n.j.grid.nx * n.j.grid.ny)).toBe(true)
  expect(s.vias.length).toBeGreaterThan(0); expect(s.vias[0].segments[0].current_a).not.toBeNull()
  expect(s.decaps.every(d => d.mount.ref === d.ref && typeof d.mount.group_best_h === 'number')).toBe(true)
  const empty = await c.view3dScene({ board_id: b.board_id, rail, region_mm: { x0: -50, y0: -50, x1: -40, y1: -40 } })
  expect(empty.empty_reason).toBeTruthy(); expect(empty.layers).toEqual([])
  const g = await c.gndCombined(b.board_id, [job_id])
  expect(g.included).toEqual([rail.net]); expect(g.rise).toHaveLength(g.grid!.layers.length)
  const pdn = await c.call('pdn.run', { board_id: b.board_id, rail })
  expect(pdn.mount_validated).toHaveLength(2); expect(Array.isArray(pdn.mounts)).toBe(true)
}, 120_000)

test('an engine error keeps its code over the bridge', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  await expect(c.call('board.open', { path: '/nonexistent.kicad_pcb' })).rejects.toMatchObject({ code: 1002 })
}, 30_000)

test('pdn.run markers match the wire: M2 is [f_max, |Z|]', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  const b = await c.call('board.open', { path: DEMO })
  const r = await c.call('pdn.run', { board_id: b.board_id, rail: DEMO_RAIL })
  const { M2, M3 } = r.markers
  expect(Array.isArray(M2)).toBe(true)
  expect(M2).toHaveLength(2)
  expect(M2.every(Number.isFinite)).toBe(true)
  expect(M2[0]).toBe(r.f_max)
  if (M3 !== null) { expect(M3).toHaveLength(2); expect(M3.every(Number.isFinite)).toBe(true) }
}, 60_000)

test('pdn.start + pdn.result on the demo: the plane model fields of docs/rpc.md reach the app types', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  const b = await c.call('board.open', { path: DEMO })
  const progress: string[] = []
  c.onNotify('pdn.progress', p => progress.push(p.phase))
  const { job_id } = await c.call('pdn.start', { board_id: b.board_id, rail: DEMO_RAIL })
  const r = await c.call('pdn.result', { job_id })
  expect(pdnModel(r)).toBe('2d')
  expect(r.ports!.length).toBeGreaterThan(1); expect(r.ports![0]).toMatchObject({ kind: expect.any(String), at_mm: expect.any(Array) })
  expect(r.quality).toMatchObject({ converged: expect.any(Boolean) }); expect(r.fullwave).toBeNull()
  expect(r.effectiveness!.length).toBeGreaterThan(0)
  const e = await c.call('pdn.effectiveness', { job_id, f_hz: r.f[Math.floor(r.f.length / 2)] })
  expect(e.effectiveness).toHaveLength(r.effectiveness!.length)
  if (progress.length) expect(progress.every(ph => typeof ph === 'string')).toBe(true)
}, 120_000)

test('a dying engine: last unterminated line is delivered, socket closes with the exit code, pending calls reject', async () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'fake-engine-'))
  const fake = path.join(dir, 'fake-engine.cjs')
  // Answers request id 1 without a trailing newline, then dies with code 3 while id 2 is still pending.
  // A node script, so the test is the same on every platform.
  writeFileSync(fake, [
    "let n = 0, buf = ''",
    "process.stdin.setEncoding('utf8')",
    "process.stdin.on('data', (d) => {",
    "  buf += d",
    "  n = buf.split('\\n').length - 1",
    "  if (n >= 2) { process.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"ok\":true}}', () => process.exit(3)) }",
    "})",
  ].join('\n'))
  const { proc, url: u } = await startBridge({ EMSOLVER_PY: process.execPath, EMSOLVER_ARGS: JSON.stringify([fake]) })
  try {
    const t = new WebSocketTransport(u)
    const lines: string[] = []
    t.onLine(l => lines.push(l))
    const closed = new Promise<string>(res => t.onClose(res))
    const c = new EngineClient(t)
    const first = c.call('engine.version', {})
    const second = c.call('engine.version', {})
    const err = await second.then(() => null, e => e)
    expect(err).toBeInstanceOf(EngineError)
    expect(err.code).toBe(-1)
    expect(lines).toEqual(['{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'])
    await expect(first).resolves.toEqual({ ok: true })
    expect(await closed).toContain('3')
  } finally { proc.kill() }
}, 30_000)

/** 'open', or `rejected <status>` when the bridge refuses the upgrade. */
function tryConnect(u: string, origin?: string): Promise<string> {
  return new Promise((resolve) => {
    const ws = new WebSocket(u, origin === undefined ? {} : { origin })
    ws.on('open', () => { ws.close(); resolve('open') })
    ws.on('unexpected-response', (_req, res) => { resolve(`rejected ${res.statusCode}`); ws.terminate() })
    ws.on('error', () => resolve('error'))
  })
}

test('the bridge refuses a web page from another origin (I5): only the local Vite and e2e servers, or no Origin', async () => {
  // a node fake engine: an accepted connection spawns one, so this test does not start Python per probe
  const dir = mkdtempSync(path.join(tmpdir(), 'bridge-origin-'))
  const fake = path.join(dir, 'fake.cjs')
  writeFileSync(fake, "process.stdin.on('data', () => {}); process.stdin.on('end', () => process.exit(0))\n")
  const { proc, url: u } = await startBridge({ EMSOLVER_PY: process.execPath, EMSOLVER_ARGS: JSON.stringify([fake]), BRIDGE_ORIGINS: 'http://localhost:4000' })
  try {
    expect(await tryConnect(u, 'https://evil.example')).toBe('rejected 403')
    expect(await tryConnect(u, 'http://localhost:5179.evil.example')).toBe('rejected 403')
    expect(await tryConnect(u, 'http://192.168.1.10:5173')).toBe('rejected 403')
    expect(await tryConnect(u, 'null')).toBe('rejected 403')
    expect(await tryConnect(u, 'http://localhost:5179')).toBe('open')
    expect(await tryConnect(u, 'http://127.0.0.1:5173')).toBe('open')
    expect(await tryConnect(u, 'http://localhost:4000')).toBe('open') // BRIDGE_ORIGINS
    expect(await tryConnect(u)).toBe('open') // node test clients send no Origin
  } finally { proc.kill() }
}, 30_000)

test('a stale zone fill on the rail is not shown as Pass', async () => {
  // The KiCad 10 demo with a GND track through the +0V85_CORE fill on In2.Cu (a stale fill of the rail net), and a rail
  // that passes everything else: DC within budget, |Z| under target, every model confirmed, the net class confirmed.
  const text = readFileSync(path.resolve(appDir, '..', 'examples', 'demo-kicad10', 'demo.kicad_pcb'), 'utf8')
  const seg = '\t(segment (start 20 20) (end 25 20) (width 0.5) (layer "In2.Cu") (net "GND") (uuid "00000000-0000-0000-0000-000000000001"))\n'
  const i = text.trimEnd().lastIndexOf(')')
  const dir = mkdtempSync(path.join(tmpdir(), 'stale-'))
  const file = path.join(dir, 'stale.kicad_pcb')
  writeFileSync(file, text.slice(0, i) + seg + text.slice(i))
  const rail: Rail = {
    ...DEMO_RAIL, budget_pct: 50, load_step_a: 0.01, fmax_hz: 1e6, sinks: [{ ref: 'U1', current_a: 0.5 }, { ref: 'U5', current_a: 0.1 }],
    decap: [{ name: 'C10 group 22uF 0603', c_f: 22e-6, esr_ohm: 0.003, esl_h: 0.8e-9, derate: 0.45, source: 'user' },
      { name: 'C30 group 100nF 0201', c_f: 100e-9, esr_ohm: 0.02, esl_h: 0.3e-9, derate: 0.8, source: 'user' }],
  } as Rail
  const c = new EngineClient(new WebSocketTransport(url))
  const b = await c.call('board.open', { path: file })
  const { job_id } = await c.call('dc.run', { board_id: b.board_id, rail })
  const dcRes = await c.call('dc.result', { job_id })
  const pdnRes = await c.call('pdn.run', { board_id: b.board_id, rail })
  for (const ws of [dcRes.warnings, pdnRes.warnings])
    expect(ws).toContainEqual(expect.objectContaining({ code: 'ZONE-STALE', net: '+0V85_CORE', severity: 'unvalidated', layer: 'In2.Cu' }))
  const dc = { stale: false, result: { ...dcRes, drop: [], j: [] } } as any, pdn = { stale: false, result: pdnRes } as any
  expect(dcTags(dc)).toContain('UNVALIDATED'); expect(pdnTags(pdn)).toContain('UNVALIDATED')
  const st = railStatus({ net: '+0V85_CORE', cls: 'power', rule: 0, reason: 'user', confirmed: true }, dc, pdn)
  const report = await c.call('report.export', { board_id: b.board_id, rail, dc_job_id: job_id, path: path.join(dir, 'r.html'), overrides: { '+0V85_CORE': 'power' } })
  // the app's rail status agrees with the report's verdict for this board
  expect(report.verdict).toBe('NOT SIGNED OFF')
  expect(st.status).toBe('Not signed off')
  expect(st.reason).toContain('DC result has unvalidated warnings')
}, 120_000)
