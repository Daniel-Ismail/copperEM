// @vitest-environment node
import { spawn, type ChildProcess } from 'node:child_process'
import { createServer } from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import WebSocket from 'ws'
import { EngineClient } from './rpc'
import { WebSocketTransport } from './transport'
import { decodeF32 } from './decode'
import type { Rail } from './types'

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

let bridge: ChildProcess
let url: string

beforeAll(async () => {
  const port = await freePort()
  bridge = spawn(process.execPath, [path.join(appDir, 'dev', 'bridge.mjs'), '--port', String(port)], {
    cwd: appDir, stdio: ['ignore', 'pipe', 'inherit'],
  })
  url = await new Promise<string>((resolve, reject) => {
    let buf = ''
    bridge.stdout!.on('data', d => {
      buf += d
      const m = /bridge listening on (ws:\/\/127\.0\.0\.1:\d+)/.exec(buf)
      if (m) resolve(m[1])
    })
    bridge.on('exit', code => reject(new Error(`bridge exited early: ${code}`)))
  })
}, 30_000)

afterAll(() => { bridge?.kill() })

// Node 22 has a global WebSocket, but the `ws` package is the one the bridge uses; make it the global here.
beforeAll(() => { (globalThis as any).WebSocket = WebSocket })

test('real engine: open, run DC, decode a map', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  expect((await c.call('engine.version', {})).version).toBe('0.1.0')
  const b = await c.call('board.open', { path: DEMO })
  expect(b.layers).toEqual(['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu'])
  const steps: number[] = []; c.onNotify('dc.progress', p => steps.push(p.step))
  const { job_id } = await c.call('dc.run', { board_id: b.board_id, rail: DEMO_RAIL })
  const r = await c.call('dc.result', { job_id })
  expect(r.converged).toBe(true); expect(steps.length).toBeGreaterThan(0)
  expect(decodeF32(r.drop_mv[2], r.grid.nx * r.grid.ny).length).toBe(r.grid.nx * r.grid.ny)
}, 60_000)

test('an engine error keeps its code over the bridge', async () => {
  const c = new EngineClient(new WebSocketTransport(url))
  await expect(c.call('board.open', { path: '/nonexistent.kicad_pcb' })).rejects.toMatchObject({ code: 1002 })
}, 30_000)
