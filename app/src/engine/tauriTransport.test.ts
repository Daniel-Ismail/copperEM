import { beforeEach, expect, test, vi } from 'vitest'

// The engine's output reaches a transport through the tauri::ipc::Channel it passes to engine_start / engine_restart: JSON
// messages {kind, gen, ...} and, for a stdout line of 64 KiB or more, the line's raw UTF-8 bytes (an ArrayBuffer).
type Msg = ArrayBuffer | { kind: 'line' | 'log' | 'exit'; gen: number; line?: string; code?: number | null; reason?: string }
const { channels, FakeChannel } = vi.hoisted(() => {
  const channels: { onmessage: (m: unknown) => void }[] = []
  class FakeChannel { onmessage: (m: unknown) => void; constructor(cb: (m: unknown) => void) { this.onmessage = cb; channels.push(this) } }
  return { channels, FakeChannel }
})
const invoke = vi.fn(async (_cmd: string, _args?: unknown): Promise<unknown> => undefined)
vi.mock('@tauri-apps/api/core', () => ({ invoke: (cmd: string, args?: unknown) => invoke(cmd, args), Channel: FakeChannel }))

import { TauriTransport, createLogRelay, engineLogLevel } from './tauriTransport'
import { EngineClient, EngineError } from './rpc'

let gen = 0
beforeEach(() => {
  channels.length = 0; invoke.mockClear()
  gen = 0
  invoke.mockImplementation(async (cmd: string) => (cmd === 'engine_start' || cmd === 'engine_restart' ? ++gen : undefined))
})

/** Delivers a message on channel `k` (0 = the first transport started in the test; default: the newest). */
const msg = (m: Msg, k = channels.length - 1) => channels[k].onmessage(m)
const line = (g: number, l: string, k?: number) => msg({ kind: 'line', gen: g, line: l }, k)
const exit = (g: number, code: number | null, k?: number) => msg({ kind: 'exit', gen: g, code }, k)
const raw = (s: string) => new TextEncoder().encode(s).buffer as ArrayBuffer

test('start passes its own channel to engine_start, binds the generation and sends through engine_send with it', async () => {
  const t = await TauriTransport.start('engine_start')
  expect(invoke).toHaveBeenCalledWith('engine_start', { channel: channels[0] })
  const got: string[] = []
  t.onLine(l => got.push(l))
  t.send('{"id":1}')
  expect(invoke).toHaveBeenCalledWith('engine_send', { gen: 1, line: '{"id":1}' })
  line(1, '{"jsonrpc":"2.0","id":1,"result":{}}')
  expect(got).toEqual(['{"jsonrpc":"2.0","id":1,"result":{}}'])
})

test('a big line arrives as raw UTF-8 bytes and is delivered as text, in order with the JSON messages around it', async () => {
  const t = await TauriTransport.start('engine_start')
  const got: string[] = [], closed: string[] = []
  t.onLine(l => got.push(l)); t.onClose(r => closed.push(r))
  const big = JSON.stringify({ jsonrpc: '2.0', id: 2, result: { drop_mv: ['A'.repeat(70_000)], net: '/CPU/+0V85 µ "core"' } })
  line(1, '{"jsonrpc":"2.0","method":"dc.progress","params":{}}')
  msg(raw(big))
  line(1, '{"jsonrpc":"2.0","id":3,"result":{}}')
  exit(1, 0)
  expect(got).toEqual(['{"jsonrpc":"2.0","method":"dc.progress","params":{}}', big, '{"jsonrpc":"2.0","id":3,"result":{}}'])
  expect(closed).toEqual(['engine exited (code 0)'])
})

test('each engine generation has its own channel: the old engine output never reaches the new transport', async () => {
  const a = await TauriTransport.start('engine_start')
  const b = await TauriTransport.start('engine_restart')
  const gotA: string[] = [], gotB: string[] = [], closedB: string[] = []
  a.onLine(l => gotA.push(l)); b.onLine(l => gotB.push(l)); b.onClose(r => closedB.push(r))
  a.close()
  line(1, 'from the old engine', 0); exit(1, 0, 0); msg(raw('old big line'), 0)
  expect(gotB).toEqual([]); expect(closedB).toEqual([]); expect(gotA).toEqual([])
  line(2, 'mine', 1)
  expect(gotB).toEqual(['mine'])
  b.send('{}')
  expect(invoke).toHaveBeenLastCalledWith('engine_send', { gen: 2, line: '{}' })
})

test('output that arrives before the generation is known is kept until the bind', async () => {
  let release: (g: number) => void = () => {}
  invoke.mockImplementationOnce(() => new Promise<number>(r => { release = r }))
  const lines: string[] = [], logs: string[] = []
  const p = TauriTransport.start('engine_start', { onLog: l => logs.push(l) })
  await vi.waitFor(() => expect(channels).toHaveLength(1)) // the channel exists before the engine starts
  msg({ kind: 'log', gen: 7, line: 'warming up' })
  expect(logs).toEqual([]) // not dispatched before the bind
  release(7)
  const t = await p
  t.onLine(l => lines.push(l))
  expect(logs).toEqual(['warming up'])
  line(7, 'after')
  expect(lines).toEqual(['after'])
})

test('an exit before the generation is known closes the transport once it is bound', async () => {
  let release: (g: number) => void = () => {}
  invoke.mockImplementationOnce(() => new Promise<number>(r => { release = r }))
  const p = TauriTransport.start('engine_start')
  await vi.waitFor(() => expect(channels).toHaveLength(1))
  exit(3, 2)
  release(3)
  const t = await p
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  await vi.waitFor(() => expect(reasons).toEqual(['engine exited (code 2)']))
})

test('exit message closes the transport and a call in flight rejects promptly', async () => {
  const t = await TauriTransport.start('engine_start')
  const client = new EngineClient(t)
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  const pending = client.call('engine.version', {})
  const caught = pending.catch(e => e)
  exit(1, 3)
  const err = await caught
  expect(err).toBeInstanceOf(EngineError)
  expect(err.message).toMatch(/engine stopped/)
  expect(err.message).toMatch(/code 3/)
  expect(reasons).toEqual(['engine exited (code 3)'])
  exit(1, null)
  expect(reasons).toHaveLength(1) // closes once
  t.send('{}') // a closed transport drops sends
  expect(invoke).not.toHaveBeenCalledWith('engine_send', expect.objectContaining({ line: '{}' }))
})

test('a failed spawn is an error with the engine message, and the channel is ignored from then on', async () => {
  invoke.mockRejectedValueOnce('Engine could not start: no such file')
  await expect(TauriTransport.start('engine_start')).rejects.toThrow('Engine could not start: no such file')
  expect(() => line(1, 'late')).not.toThrow()
})

test('a failed or stale engine_send closes the transport with the reason', async () => {
  const t = await TauriTransport.start('engine_start')
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  invoke.mockRejectedValueOnce('stale engine generation 1 (current 2)')
  t.send('{}')
  await vi.waitFor(() => expect(reasons).toEqual(['stale engine generation 1 (current 2)']))
})

test('close() detaches: nothing arriving afterwards is delivered', async () => {
  const t = await TauriTransport.start('engine_start')
  const lines: string[] = [], logs: string[] = []
  t.onLine(l => lines.push(l)); t.onLog(l => logs.push(l))
  t.close()
  line(1, 'late'); msg(raw('late big')); msg({ kind: 'log', gen: 1, line: 'late log' })
  expect(lines).toEqual([]); expect(logs).toEqual([])
})

test('engineLogLevel: Traceback and ERROR lines are errors, the rest info', () => {
  expect(engineLogLevel('Traceback (most recent call last):')).toBe('error')
  expect(engineLogLevel('ERROR: board not found')).toBe('error')
  expect(engineLogLevel('  File "x.py", line 3')).toBe('info')
  expect(engineLogLevel('INFO started')).toBe('info')
  expect(engineLogLevel('an ERROR in the middle')).toBe('info')
})

test('the log relay holds stderr until the solver log exists, then forwards it with the right level', () => {
  const relay = createLogRelay()
  relay.push('serving on stdio'); relay.push('Traceback (most recent call last):')
  const logLine = vi.fn()
  relay.attach(logLine)
  expect(logLine.mock.calls).toEqual([['info', 'serving on stdio'], ['error', 'Traceback (most recent call last):']])
  relay.push('ERROR boom')
  expect(logLine).toHaveBeenLastCalledWith('error', 'ERROR boom')
})

test('an engine client built on the relay logs its warnings and its stop line into the solver log', async () => {
  const relay = createLogRelay()
  const t = await TauriTransport.start('engine_start')
  const client = new EngineClient(t, relay.pushLog)
  const logLine = vi.fn()
  relay.attach(logLine) // the store came up after the client
  line(1, 'not json at all')
  line(1, JSON.stringify({ jsonrpc: '2.0', id: 99, result: {} }))
  exit(1, 3)
  const texts = logLine.mock.calls.map(c => [c[0], c[1]])
  expect(texts.some(([lv, tx]) => lv === 'warn' && /non-JSON/i.test(tx))).toBe(true)
  expect(texts.some(([lv, tx]) => lv === 'warn' && /99/.test(tx))).toBe(true)
  expect(texts.some(([lv, tx]) => lv === 'error' && /engine stopped/.test(tx))).toBe(true)
  expect(client.state).toBe('stopped')
})

test('an exit event with a reason and no code (the plugin could not wait for the process) closes with that reason', async () => {
  const t = await TauriTransport.start('engine_start')
  const logLine = vi.fn()
  const relay = createLogRelay(); relay.attach(logLine)
  const client = new EngineClient(t, relay.pushLog)
  const p = client.call('engine.version', {})
  const rejected = expect(p).rejects.toMatchObject({ code: -1, message: 'engine stopped: engine process error: wait failed' })
  msg({ kind: 'exit', gen: 1, code: null, reason: 'engine process error: wait failed' })
  await rejected
  const errors = logLine.mock.calls.filter(c => c[0] === 'error')
  expect(errors).toEqual([['error', 'engine stopped: engine process error: wait failed']])
})

test('a restart (deliberate close) puts nothing at error level into the solver log; a real exit puts exactly one', async () => {
  const relay = createLogRelay(); const logLine = vi.fn(); relay.attach(logLine)
  const a = new EngineClient(await TauriTransport.start('engine_start'), relay.pushLog)
  a.close()
  expect(logLine.mock.calls.filter(c => c[0] === 'error')).toEqual([])
  const b = new EngineClient(await TauriTransport.start('engine_restart'), relay.pushLog)
  exit(2, 7)
  expect(logLine.mock.calls.filter(c => c[0] === 'error')).toEqual([['error', 'engine stopped: engine exited (code 7)']])
  expect(b.state).toBe('stopped')
})

test('startLink passes its channel and the socket (never a token) to link_start and sends through link_send', async () => {
  invoke.mockImplementation(async (cmd: string) => (cmd === 'link_start' ? 7 : undefined))
  const t = await TauriTransport.startLink('ipc:///tmp/k.sock')
  expect(invoke).toHaveBeenCalledWith('link_start', { channel: channels[0], socket: 'ipc:///tmp/k.sock' })
  const closed: string[] = []
  t.onClose(r => closed.push(r))
  t.send('{"id":1}')
  expect(invoke).toHaveBeenCalledWith('link_send', { gen: 7, line: '{"id":1}' })
  exit(7, 2)
  expect(closed).toEqual(['link exited (code 2)'])
})
