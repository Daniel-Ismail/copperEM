import { FakeTransport } from './fakeTransport'
import { EngineClient } from './rpc'
import type { LogLine, Rail } from './types'

const rail: Rail = { net: 'X', voltage: 1, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 1 }] }

test('matches responses out of order', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const a = c.call('engine.version', {}); const b = c.call('board.open', { path: '/x' })
  t.reply({ id: 2, result: { board_id: 'b' } }); t.reply({ id: 1, result: { version: '0.1.0' } })
  expect(await a).toEqual({ version: '0.1.0' }); expect((await b).board_id).toBe('b')
  expect(t.sent.map(m => m.id)).toEqual([1, 2])
})
test('keeps the engine error code', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const p = c.call('dc.run', { board_id: 'b', rail })
  t.reply({ id: 1, error: { code: 1001, message: "net 'X' not found" } })
  await expect(p).rejects.toMatchObject({ code: 1001, message: "net 'X' not found" })
})
test('rejects pending calls when the transport closes', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const p = c.call('dc.result', { job_id: 'j' }); t.close('exit 1')
  await expect(p).rejects.toMatchObject({ code: -1 }); expect(c.state).toBe('stopped')
  await expect(c.call('engine.version', {})).rejects.toMatchObject({ code: -1 })
})
test('dispatches dc.progress notifications', () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const cb = vi.fn(); const off = c.onNotify('dc.progress', cb)
  const params = { job_id: 'j', step: 1, steps: 3, h: 2e-4 }
  t.emit({ jsonrpc: '2.0', method: 'dc.progress', params })
  expect(cb).toHaveBeenCalledTimes(1); expect(cb).toHaveBeenCalledWith(params)
  off(); t.emit({ jsonrpc: '2.0', method: 'dc.progress', params })
  expect(cb).toHaveBeenCalledTimes(1)
})
test('logs non-JSON lines and unknown ids without failing', async () => {
  const logs: LogLine[] = []
  const t = new FakeTransport(); const c = new EngineClient(t, l => logs.push(l))
  const p = c.call('engine.version', {})
  t.emitRaw('not json'); t.reply({ id: 99, result: {} })
  expect(logs).toHaveLength(2)
  t.reply({ id: 1, result: { version: 'v' } })
  expect(await p).toEqual({ version: 'v' })
})
test('timeout option rejects only that call', async () => {
  vi.useFakeTimers()
  try {
    const t = new FakeTransport(); const c = new EngineClient(t)
    const p = c.call('engine.version', {}, { timeoutMs: 50 })
    const assertion = expect(p).rejects.toMatchObject({ code: -2 })
    await vi.advanceTimersByTimeAsync(60); await assertion
  } finally { vi.useRealTimers() }
})
test('onClose fires once with the reason and can be unsubscribed', () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const cb = vi.fn(); const off = c.onClose(cb); const gone = vi.fn(); c.onClose(gone)()
  t.close('exit 1'); t.close('again')
  expect(cb).toHaveBeenCalledTimes(1); expect(cb).toHaveBeenCalledWith('exit 1')
  expect(gone).not.toHaveBeenCalled(); off()
})

test('blank lines from the engine are skipped without a warning', async () => {
  const t = new FakeTransport()
  const logs: string[] = []
  new EngineClient(t, l => logs.push(l.text))
  t.emitRaw('')
  t.emitRaw('\r')
  t.emitRaw('   ')
  expect(logs).toEqual([])
})

test('EngineClient.stopped is a client that never started: stopped state, every call rejects with the reason', async () => {
  const c = EngineClient.stopped('Engine could not start: no such file')
  expect(c.state).toBe('stopped')
  await expect(c.call('engine.version', {})).rejects.toMatchObject({ code: -1, message: 'engine stopped: Engine could not start: no such file' })
  c.close() // harmless
})

// ---- who logs "engine stopped" (the client, once, only for a stop nobody asked for) ----------------------------------------
test('a deliberate close (restart, quit) logs nothing at error level, and still rejects pending calls', async () => {
  const logs: LogLine[] = []
  const t = new FakeTransport(); const c = new EngineClient(t, l => logs.push(l))
  const p = c.call('engine.version', {})
  const rejected = expect(p).rejects.toMatchObject({ code: -1 })
  c.close()
  await rejected
  expect(c.state).toBe('stopped')
  expect(logs.filter(l => l.level === 'error')).toEqual([])
})
test('a real engine stop logs exactly one error line with the reason and exit code, and rejects pending calls', async () => {
  const logs: LogLine[] = []
  const t = new FakeTransport(); const c = new EngineClient(t, l => logs.push(l))
  const p = c.call('engine.version', {})
  const rejected = expect(p).rejects.toMatchObject({ code: -1, message: 'engine stopped: engine exited (code 3)' })
  t.close('engine exited (code 3)')
  await rejected
  const errors = logs.filter(l => l.level === 'error')
  expect(errors).toHaveLength(1)
  expect(errors[0].text).toBe('engine stopped: engine exited (code 3)')
  c.close() // a later close of the stopped client adds nothing
  expect(logs.filter(l => l.level === 'error')).toHaveLength(1)
})
