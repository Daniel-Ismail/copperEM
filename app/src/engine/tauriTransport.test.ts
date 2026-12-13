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

import { TauriTransport, attachEngineLog, engineLogLevel } from './tauriTransport'

beforeEach(() => { listeners.clear(); invoke.mockClear(); unlisten.mockClear(); invoke.mockImplementation(async () => undefined) })

test('TauriTransport sends through engine_send and receives lines', async () => {
  const t = await TauriTransport.create()
  const got: string[] = []
  t.onLine(l => got.push(l))
  t.send('{"id":1}')
  expect(invoke).toHaveBeenCalledWith('engine_send', { line: '{"id":1}' })
  emit('engine://line', '{"jsonrpc":"2.0","id":1,"result":{}}')
  expect(got).toEqual(['{"jsonrpc":"2.0","id":1,"result":{}}'])
})

test('exit event closes the transport', async () => {
  const t = await TauriTransport.create()
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  emit('engine://exit', { code: 3 })
  expect(reasons).toEqual(['engine exited (code 3)'])
  emit('engine://exit', { code: null })
  expect(reasons).toHaveLength(1) // closes once
  t.send('{}') // a closed transport drops sends
  expect(invoke).not.toHaveBeenCalledWith('engine_send', expect.anything())
})

test('a failed engine_send closes the transport with the reason', async () => {
  const t = await TauriTransport.create()
  const reasons: string[] = []
  t.onClose(r => reasons.push(r))
  invoke.mockRejectedValueOnce('engine is not running')
  t.send('{}')
  await vi.waitFor(() => expect(reasons).toEqual(['engine is not running']))
})

test('close() removes every listener, so none is orphaned', async () => {
  const t = await TauriTransport.create()
  const lines: string[] = []
  t.onLine(l => lines.push(l))
  t.close()
  expect(unlisten).toHaveBeenCalledWith('engine://line')
  expect(unlisten).toHaveBeenCalledWith('engine://exit')
  expect(listeners.get('engine://line')!.size).toBe(0)
  emit('engine://line', 'late')
  expect(lines).toEqual([])
})

test('engineLogLevel: Traceback and ERROR lines are errors, the rest info', () => {
  expect(engineLogLevel('Traceback (most recent call last):')).toBe('error')
  expect(engineLogLevel('ERROR: board not found')).toBe('error')
  expect(engineLogLevel('  File "x.py", line 3')).toBe('info')
  expect(engineLogLevel('INFO started')).toBe('info')
  expect(engineLogLevel('an ERROR in the middle')).toBe('info')
})

test('engine stderr lines go to the solver log with the right level', async () => {
  const logLine = vi.fn()
  const stop = await attachEngineLog(logLine)
  emit('engine://log', 'serving on stdio')
  emit('engine://log', 'Traceback (most recent call last):')
  emit('engine://log', 'ERROR boom')
  expect(logLine.mock.calls).toEqual([['info', 'serving on stdio'], ['error', 'Traceback (most recent call last):'], ['error', 'ERROR boom']])
  stop()
  emit('engine://log', 'after')
  expect(logLine).toHaveBeenCalledTimes(3)
})
