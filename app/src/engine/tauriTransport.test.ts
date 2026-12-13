import { beforeEach, expect, test, vi } from 'vitest'

type Cb = (e: { payload: unknown }) => void
const listeners = new Map<string, Set<Cb>>()
const invoke = vi.fn(async (_cmd: string, _args?: unknown): Promise<unknown> => undefined)
const unlisten = vi.fn()
vi.mock('@tauri-apps/api/core', () => ({ invoke: (cmd: string, args?: unknown) => invoke(cmd, args) }))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (name: string, cb: Cb) => {
    if (!listeners.has(name)) listeners.set(name, new Set())
    listeners.get(name)!.add(cb)
    return () => { unlisten(name); listeners.get(name)!.delete(cb) }
  },
}))
const emit = (name: string, payload: unknown) => { for (const cb of [...(listeners.get(name) ?? [])]) cb({ payload }) }

import { TauriTransport, createLogRelay, engineLogLevel } from './tauriTransport'
import { EngineClient, EngineError } from './rpc'

let gen = 0
beforeEach(() => {
  listeners.clear(); invoke.mockClear(); unlisten.mockClear()
  gen = 0
  invoke.mockImplementation(async (cmd: string) => (cmd === 'engine_start' || cmd === 'engine_restart' ? ++gen : undefined))
})

const line = (g: number, l: string) => emit('engine://line', { gen: g, line: l })
const exit = (g: number, code: number | null) => emit('engine://exit', { gen: g, code })

test('start spawns through engine_start, binds the generation and sends through engine_send with it', async () => {
  const t = await TauriTransport.start('engine_start')
  expect(invoke).toHaveBeenCalledWith('engine_start', undefined)
  const got: string[] = []
  t.onLine(l => got.push(l))
  t.send('{"id":1}')
  expect(invoke).toHaveBeenCalledWith('engine_send', { gen: 1, line: '{"id":1}' })
  line(1, '{"jsonrpc":"2.0","id":1,"result":{}}')
  expect(got).toEqual(['{"jsonrpc":"2.0","id":1,"result":{}}'])
})

test('events of another generation are ignored, before and after the bind', async () => {
  gen = 4 // the next engine is generation 5
  const t = await TauriTransport.start('engine_restart')
  const got: string[] = [], closed: string[] = [], logs: string[] = []
  t.onLine(l => got.push(l)); t.onClose(r => closed.push(r)); t.onLog(l => logs.push(l))
  line(4, 'from the old engine'); exit(4, 0)
  emit('engine://log', { gen: 4, line: 'old stderr' })
  line(6, 'from a newer one')
  expect(got).toEqual([]); expect(closed).toEqual([]); expect(logs).toEqual([])
  line(5, 'mine'); emit('engine://log', { gen: 5, line: 'my stderr' })
  expect(got).toEqual(['mine']); expect(logs).toEqual(['my stderr'])
  t.send('{}')
  expect(invoke).toHaveBeenLastCalledWith('engine_send', { gen: 5, line: '{}' })
})

test('output that arrives before the generation is known is kept for the right generation', async () => {
  let release: (g: number) => void = () => {}
  invoke.mockImplementationOnce(() => new Promise<number>(r => { release = r }))
  const lines: string[] = [], logs: string[] = []
  const p = TauriTransport.start('engine_start', { onLog: l => logs.push(l) })
  await vi.waitFor(() => expect(listeners.get('engine://log')?.size).toBe(1)) // listening before the engine starts
  emit('engine://log', { gen: 7, line: 'warming up' }); emit('engine://log', { gen: 6, line: 'stale' })
  expect(logs).toEqual([]) // not yet known to be ours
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
  await vi.waitFor(() => expect(listeners.get('engine://exit')?.size).toBe(1))
  exit(3, 2)
  release(3)
  const t = await p
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  await vi.waitFor(() => expect(reasons).toEqual(['engine exited (code 2)']))
})

test('exit event closes the transport and a call in flight rejects promptly', async () => {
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

test('a failed spawn is an error with the engine message, and leaves no listener behind', async () => {
  invoke.mockRejectedValueOnce('Engine could not start: no such file')
  await expect(TauriTransport.start('engine_start')).rejects.toThrow('Engine could not start: no such file')
  expect(listeners.get('engine://line')!.size).toBe(0)
  expect(listeners.get('engine://exit')!.size).toBe(0)
  expect(listeners.get('engine://log')!.size).toBe(0)
})

test('a failed or stale engine_send closes the transport with the reason', async () => {
  const t = await TauriTransport.start('engine_start')
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  invoke.mockRejectedValueOnce('stale engine generation 1 (current 2)')
  t.send('{}')
  await vi.waitFor(() => expect(reasons).toEqual(['stale engine generation 1 (current 2)']))
})

test('close() removes every listener, so none is orphaned', async () => {
  const t = await TauriTransport.start('engine_start')
  const lines: string[] = []
  t.onLine(l => lines.push(l))
  t.close()
  for (const n of ['engine://line', 'engine://exit', 'engine://log']) { expect(unlisten).toHaveBeenCalledWith(n); expect(listeners.get(n)!.size).toBe(0) }
  line(1, 'late')
  expect(lines).toEqual([])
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
  emit('engine://exit', { gen: 1, code: null, reason: 'engine process error: wait failed' })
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
