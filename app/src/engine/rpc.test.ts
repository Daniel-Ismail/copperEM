import { FakeTransport } from './fakeTransport'
import { EngineClient } from './rpc'
import type { FullwaveProgress, LogLine, Rail } from './types'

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

test('view3dScene sends the region as [x0, y0, x1, y1] and resolves the decoded scene', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const p = c.view3dScene({ board_id: 'b1', rail, region_mm: { x0: 1, y0: 2, x1: 3, y1: 4 }, dc_job_id: 'j1' })
  await Promise.resolve()
  expect(t.sent[0]).toMatchObject({ method: 'view3d.scene', params: { board_id: 'b1', rail, region_mm: [1, 2, 3, 4], dc_job_id: 'j1' } })
  const s = await p
  expect(s.region_mm).toEqual([1, 2, 3, 4])
  const j = s.layers.flatMap(l => Object.values(l.nets)).find(n => n.j)!.j!
  expect(j.a_per_mm).toBeInstanceOf(Float32Array)
})

test('view3dScene without a region or job sends neither key', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  await c.view3dScene({ board_id: 'b1', rail })
  expect(Object.keys(t.sent[0].params).sort()).toEqual(['board_id', 'rail'])
})

test('view3dScene rejects with the engine code (1006 over the cap)', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  t.answer('view3d.scene', () => { throw { code: 1006, message: 'scene is 31.20 MB, over the 25 MB limit: pick a smaller region' } })
  await expect(c.view3dScene({ board_id: 'b1', rail })).rejects.toMatchObject({ code: 1006, message: expect.stringContaining('25 MB') })
})

test('gndCombined sends the job ids and decodes the maps; the fake maps each dc.run job to its rail', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const runs = [c.call('dc.run', { board_id: 'b1', rail }), c.call('dc.run', { board_id: 'b1', rail: { ...rail, net: 'Y' } })]
  t.reply({ id: 1, result: { job_id: 'j1' } }); t.reply({ id: 2, result: { job_id: 'j2' } })
  await Promise.all(runs)
  const g = await c.gndCombined('b1', ['j1', 'j2'])
  expect(t.sent[2]).toMatchObject({ method: 'dc.gnd_combined', params: { board_id: 'b1', job_ids: ['j1', 'j2'] } })
  expect(g.included).toEqual(['X', 'Y']); expect(g.skipped).toEqual([]); expect(g.rise[0]).toBeInstanceOf(Float32Array)
})

test('the fake transport answers only the calls it has an answer for', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const v = c.call('engine.version', {})
  await Promise.resolve(); await Promise.resolve()
  t.reply({ id: 1, result: { version: 'x' } }) // not auto-answered: the test replies itself, as before
  expect(await v).toEqual({ version: 'x' })
})

test('pdn.progress and pdn.fullwave.progress notifications reach their own subscribers', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const pdn: unknown[] = [], fw: unknown[] = [], dc: unknown[] = []
  c.onNotify('pdn.progress', p => pdn.push(p)); c.onNotify('pdn.fullwave.progress', p => fw.push(p)); c.onNotify('dc.progress', p => dc.push(p))
  const start = await c.call('pdn.start', { board_id: 'b', rail }); expect(start.job_id).toBe('p1')
  const r = await c.call('pdn.result', { job_id: 'p1' })
  await Promise.resolve()
  expect(r.model).toBe('2d'); expect(r.fullwave).toBeNull()
  expect(pdn).toEqual([
    { job_id: 'p1', phase: 'mesh', step: 1, steps: 1 }, { job_id: 'p1', phase: 'sweep', step: 1, steps: 2 }, { job_id: 'p1', phase: 'sweep', step: 2, steps: 2 },
  ])
  expect(fw).toEqual([]); expect(dc).toEqual([])
})

test('the fake pdn.* answers follow docs/rpc.md: eviction is 1004, Touchstone gets its .s<P>p extension', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  await c.call('pdn.start', { board_id: 'b', rail })
  expect(await c.call('pdn.touchstone', { job_id: 'p1', path: '/o/z' })).toMatchObject({ path: '/o/z.s4p' })
  t.pdnJobs.evict('p1')
  await expect(c.call('pdn.result', { job_id: 'p1' })).rejects.toMatchObject({ code: 1004 })
  await expect(c.call('pdn.effectiveness', { job_id: 'p1', f_hz: 1e6 })).rejects.toMatchObject({ code: 1004 })
})

test('the fake pdn.fullwave.* follow docs/rpc.md: estimate per preset, one run at a time, progress, result, cancel (1008)', async () => {
  const t = new FakeTransport(); const c = new EngineClient(t)
  const prog: FullwaveProgress[] = []
  c.onNotify('pdn.fullwave.progress', p => prog.push(p))
  expect(await c.call('pdn.fullwave.locate', {})).toEqual({ found: true, path: '/opt/openems/bin/openEMS', version: 'v0.37.0' })
  expect(await c.call('pdn.fullwave.locate', { path: '/x', remember: true })).toEqual({ found: false, path: null, version: null })
  const e = await c.call('pdn.fullwave.estimate', { job_id: 'p1', mode: 'quick' })
  expect(e).toMatchObject({ job_id: 'p1', mode: 'quick', time_limit_s: 2700, default: 'standard', runs: 1, cached_runs: 0 })
  expect(e.presets.map(r => [r.preset, 'fits' in r && r.fits])).toEqual([['fast', true], ['standard', true], ['fine', false]])
  // none validated fits: nothing preselected, and the run without a preset is refused with why
  expect(await c.call('pdn.fullwave.estimate', { job_id: 'p1', mode: 'full' })).toMatchObject({ default: null, cells: null, runs: null })
  await expect(c.call('pdn.fullwave.run', { job_id: 'p1', mode: 'full' })).rejects.toMatchObject({ code: -32602 })
  expect(await c.call('pdn.fullwave.run', { job_id: 'p1', mode: 'quick' })).toEqual({ fw_job_id: 'fw1' }) // the estimate's default
  await expect(c.call('pdn.fullwave.run', { job_id: 'p1', mode: 'quick', preset: 'fine' }))
    .rejects.toMatchObject({ code: -32602, message: 'a full-wave check is already running (fw1): cancel it (pdn.fullwave.cancel) or wait for its result' })
  await Promise.resolve()
  expect(prog.map(p => [p.phase, p.run, p.preset])).toEqual([['estimate', null, 'standard'], ['estimate', 0, 'standard'], ['setup', 1, 'standard'], ['run', 1, 'standard']])
  expect(Object.keys(prog[0]).sort()).toEqual(['cached', 'eta_s', 'excite', 'fw_job_id', 'phase', 'preset', 'run', 'runs', 'step', 'steps'])
  expect(await c.call('pdn.fullwave.cancel', { fw_job_id: 'fw1' })).toEqual({ cancelled: true })
  await expect(c.call('pdn.fullwave.result', { fw_job_id: 'fw1' })).rejects.toMatchObject({ code: 1008, message: 'cancelled' })
  await c.call('pdn.fullwave.run', { job_id: 'p1', mode: 'full', preset: 'fast', time_limit_s: 600 }) // free again
  const r = await c.call('pdn.fullwave.result', { fw_job_id: 'fw2' })
  expect(r).toMatchObject({ mode: 'full', preset: 'fast', time_limit_s: 600, validated: [false, expect.stringMatching(/^fast mesh preset/)], used: true })
  expect(r.comparison!.passed).toBe(true); expect(r.signoff.source[0]).toBe('2d')
  expect(await c.call('pdn.fullwave.cancel', { fw_job_id: 'fw2' })).toEqual({ cancelled: false })
})
