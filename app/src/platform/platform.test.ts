import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const invoke = vi.fn(async (_c: string, _a?: unknown): Promise<unknown> => undefined)
const open = vi.fn(async (_o?: unknown): Promise<unknown> => null)
const save = vi.fn(async (_o?: unknown): Promise<unknown> => null)
const listeners = new Map<string, Set<(e?: unknown) => void>>()
const unlisten = vi.fn()
const order: string[] = []
const { channels, FakeChannel } = vi.hoisted(() => {
  const channels: { onmessage: (m: unknown) => void }[] = []
  class FakeChannel { onmessage: (m: unknown) => void; constructor(cb: (m: unknown) => void) { this.onmessage = cb; channels.push(this) } }
  return { channels, FakeChannel }
})
vi.mock('@tauri-apps/api/core', () => ({ invoke: (c: string, a?: unknown) => invoke(c, a), Channel: FakeChannel }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: (o?: unknown) => open(o), save: (o?: unknown) => save(o) }))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (name: string, cb: (e?: unknown) => void) => {
    order.push(`listen:${name}`)
    if (!listeners.has(name)) listeners.set(name, new Set())
    listeners.get(name)!.add(cb)
    return () => { unlisten(name); listeners.get(name)!.delete(cb) }
  },
}))
/** A change seen by the shell's current watch: the event carries the generation the last `watch_board` was given. */
const lastGen = () => (invoke.mock.calls.filter(c => c[0] === 'watch_board').at(-1)?.[1] as { gen: number } | undefined)?.gen
const emitChanged = () => { for (const cb of [...(listeners.get('board://changed') ?? [])]) cb({ payload: { gen: lastGen() } }) }

import { browserPlatform, tauriPlatform } from './platform'
import { answerPath, currentPathRequest } from './pathPrompt'

beforeEach(() => { order.length = 0; channels.length = 0; vi.useFakeTimers(); invoke.mockReset(); invoke.mockImplementation(async () => undefined); open.mockClear(); save.mockClear(); unlisten.mockClear(); listeners.clear() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

test('browserPlatform reads ?project=', async () => {
  window.history.replaceState({}, '', '/?project=/p/demo.project.toml')
  void browserPlatform.openFileDialog('project')
  expect(currentPathRequest()?.initial).toBe('/p/demo.project.toml')
  answerPath(currentPathRequest()!.id, null)
  window.history.replaceState({}, '', '/')
})

test('tauri dialogs filter by kind and return the picked path or null', async () => {
  open.mockResolvedValueOnce('/p/demo.project.toml')
  expect(await tauriPlatform.openFileDialog('project')).toBe('/p/demo.project.toml')
  expect(open.mock.calls[0][0]).toMatchObject({ multiple: false, directory: false, filters: [{ name: 'CopperEM project', extensions: ['toml'] }] })
  open.mockResolvedValueOnce(null)
  expect(await tauriPlatform.openFileDialog('board')).toBeNull()
  expect(open.mock.calls[1][0]).toMatchObject({ filters: [{ name: 'KiCad board', extensions: ['kicad_pcb'] }] })
  save.mockResolvedValueOnce('/o/r.html')
  expect(await tauriPlatform.saveFileDialog('report-html')).toBe('/o/r.html')
  expect(save.mock.calls[0][0]).toMatchObject({ filters: [{ name: 'HTML report', extensions: ['html'] }] })
  await tauriPlatform.saveFileDialog('project')
  expect(save.mock.calls[1][0]).toMatchObject({ filters: [{ name: 'CopperEM project', extensions: ['toml'] }] })
})

test('the openEMS executable: the in-app path dialog in a browser, the native open dialog with no filter on the desktop', async () => {
  void browserPlatform.openFileDialog('openems')
  expect(currentPathRequest()?.message).toBe('Locate openEMS (absolute path of the openEMS executable)')
  answerPath(currentPathRequest()!.id, null)
  open.mockResolvedValueOnce('/opt/openems/bin/openEMS')
  expect(await tauriPlatform.openFileDialog('openems')).toBe('/opt/openems/bin/openEMS')
  expect(open.mock.calls[0][0]).toEqual({ multiple: false, directory: false })
})

test('watchFile is a thin wrapper: the shell watches, the board://changed event calls back, the unsubscribe stops the shell', async () => {
  const cb = vi.fn()
  const stop = await tauriPlatform.watchFile('/p/demo.kicad_pcb', cb)
  expect(invoke).toHaveBeenCalledWith('watch_board', { path: '/p/demo.kicad_pcb', gen: lastGen() })
  expect(cb).not.toHaveBeenCalled()
  emitChanged()
  expect(cb).toHaveBeenCalledTimes(1)
  stop()
  expect(unlisten).toHaveBeenCalledWith('board://changed')
  expect(invoke).toHaveBeenCalledWith('unwatch_board', undefined)
  emitChanged()
  expect(cb).toHaveBeenCalledTimes(1)
})

test('watchFile listens before it asks the shell to watch, so no change is missed', async () => {
  const order: string[] = []
  invoke.mockImplementation(async (c: string) => { order.push(`invoke ${c} listening=${listeners.get('board://changed')?.size ?? 0}`) })
  await tauriPlatform.watchFile('/p/demo.kicad_pcb', () => {})
  expect(order).toEqual(['invoke watch_board listening=1'])
})

test('a refused watch (not a board, missing) rejects with the shell message and leaves no listener', async () => {
  invoke.mockRejectedValueOnce('board file does not exist: /p/x.kicad_pcb')
  await expect(tauriPlatform.watchFile('/p/x.kicad_pcb', () => {})).rejects.toThrow('board file does not exist')
  expect(listeners.get('board://changed')!.size).toBe(0)
})

test('switching boards: the old unsubscribe never stops the newer watch', async () => {
  const stopOld = await tauriPlatform.watchFile('/p/a.kicad_pcb', () => {})
  const cbNew = vi.fn()
  const stopNew = await tauriPlatform.watchFile('/p/b.kicad_pcb', cbNew)
  stopOld() // late: the shell already replaced the watch
  expect(invoke.mock.calls.map(c => c[0])).toEqual(['watch_board', 'watch_board'])
  emitChanged(); expect(cbNew).toHaveBeenCalledTimes(1)
  stopNew()
  expect(invoke.mock.calls.map(c => c[0])).toEqual(['watch_board', 'watch_board', 'unwatch_board'])
})

test('the webview asks for no file system or shell access: there is no allow_watch command and no fs plugin', async () => {
  await tauriPlatform.watchFile('/p/demo.kicad_pcb', () => {})
  expect(invoke.mock.calls.map(c => c[0])).toEqual(['watch_board'])
})

test('printReport opens the report window through the shell command', async () => {
  await tauriPlatform.printReport('/o/r.html')
  expect(invoke).toHaveBeenCalledWith('print_report', { path: '/o/r.html' })
})

test('the desktop platform reads the notices through the shell command and passes its error on', async () => {
  invoke.mockResolvedValueOnce('NOTICES TEXT')
  expect(await tauriPlatform.thirdPartyNotices!()).toBe('NOTICES TEXT')
  invoke.mockRejectedValueOnce('no such file')
  await expect(tauriPlatform.thirdPartyNotices!()).rejects.toThrow('no such file')
})

// ---- Final fix wave ----------------------------------------------------------------------------------------------------

test('a save path picked without its extension gets it (GTK does not add it) (I18)', async () => {
  save.mockResolvedValueOnce('/o/report')
  expect(await tauriPlatform.saveFileDialog('report-html')).toBe('/o/report.html')
  save.mockResolvedValueOnce('/o/rev2')
  expect(await tauriPlatform.saveFileDialog('project')).toBe('/o/rev2.toml')
  save.mockResolvedValueOnce('/o/Report.HTML')
  expect(await tauriPlatform.saveFileDialog('report-html')).toBe('/o/Report.HTML')
  save.mockResolvedValueOnce('/o/demo.project.toml')
  expect(await tauriPlatform.saveFileDialog('project')).toBe('/o/demo.project.toml')
  save.mockResolvedValueOnce(null)
  expect(await tauriPlatform.saveFileDialog('project')).toBeNull()
  const p = browserPlatform.saveFileDialog('report-html')
  answerPath(currentPathRequest()!.id, '/o/typed')
  expect(await p).toBe('/o/typed.html')
})

test('the Touchstone save dialog filters by the port count and leaves the extension to the engine', async () => {
  save.mockResolvedValueOnce('/o/vdd')
  expect(await tauriPlatform.saveFileDialog('touchstone', 8)).toBe('/o/vdd')
  expect(save.mock.calls.at(-1)![0]).toMatchObject({ filters: [{ name: 'Touchstone', extensions: ['s8p'] }] })
  save.mockResolvedValueOnce(null)
  expect(await tauriPlatform.saveFileDialog('touchstone', 8)).toBeNull()
  const p = browserPlatform.saveFileDialog('touchstone', 8)
  expect(currentPathRequest()!.message).toContain('.s8p')
  answerPath(currentPathRequest()!.id, '/o/typed')
  expect(await p).toBe('/o/typed')
})

test('board://changed carries the watch generation; a late event of an earlier watch is ignored (I15)', async () => {
  const emit = (gen: number) => { for (const cb of [...(listeners.get('board://changed') ?? [])]) (cb as (e: unknown) => void)({ payload: { gen } }) }
  const cbOld = vi.fn(), cbNew = vi.fn()
  const stopOld = await tauriPlatform.watchFile('/p/a.kicad_pcb', cbOld)
  const genOld = (invoke.mock.calls.at(-1)![1] as { gen: number }).gen
  emit(genOld); expect(cbOld).toHaveBeenCalledTimes(1)
  stopOld() // the store stops the old watch before it starts the new one
  await tauriPlatform.watchFile('/p/b.kicad_pcb', cbNew)
  const genNew = (invoke.mock.calls.at(-1)![1] as { gen: number }).gen
  expect(invoke.mock.calls.at(-1)).toEqual(['watch_board', { path: '/p/b.kicad_pcb', gen: genNew }])
  expect(genNew).toBeGreaterThan(genOld)
  emit(genOld) // the previous watch's debounced event arrives after the switch
  expect(cbNew).not.toHaveBeenCalled(); expect(cbOld).toHaveBeenCalledTimes(1)
  emit(genNew)
  expect(cbNew).toHaveBeenCalledTimes(1)
})

test('desktop close guard: the shell learns the dirty state; a close request runs the confirm step and closes on yes (I7)', async () => {
  let dirty = false
  const subs = new Set<() => void>()
  const confirm = vi.fn(async () => true)
  const release = tauriPlatform.guardClose!({ dirty: () => dirty, subscribe: (cb) => { subs.add(cb); return () => subs.delete(cb) }, confirm })
  await vi.advanceTimersByTimeAsync(0)
  expect(invoke).toHaveBeenCalledWith('set_dirty', { dirty: false })
  dirty = true; for (const cb of subs) cb()
  expect(invoke).toHaveBeenCalledWith('set_dirty', { dirty: true })
  const n = invoke.mock.calls.length
  for (const cb of subs) cb() // unchanged: not sent again
  expect(invoke.mock.calls.length).toBe(n)
  for (const cb of [...(listeners.get('app://close-requested') ?? [])]) cb()
  await vi.advanceTimersByTimeAsync(0)
  expect(confirm).toHaveBeenCalledTimes(1)
  expect(invoke).toHaveBeenCalledWith('close_window', undefined)
  confirm.mockResolvedValueOnce(false)
  const closes = invoke.mock.calls.filter(c => c[0] === 'close_window').length
  for (const cb of [...(listeners.get('app://close-requested') ?? [])]) cb()
  await vi.advanceTimersByTimeAsync(0)
  expect(invoke.mock.calls.filter(c => c[0] === 'close_window').length).toBe(closes)
  release()
  await vi.advanceTimersByTimeAsync(0)
  expect(subs.size).toBe(0); expect(unlisten).toHaveBeenCalledWith('app://close-requested')
})

test('browser close guard: beforeunload asks only while dirty (I7)', () => {
  let dirty = false
  const release = browserPlatform.guardClose!({ dirty: () => dirty, subscribe: () => () => {}, confirm: async () => true })
  const fire = () => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented }
  expect(fire()).toBe(false)
  dirty = true
  expect(fire()).toBe(true)
  release()
  expect(fire()).toBe(false)
})

test('tauri savePng: the save dialog (PNG filter, .png added), then the shell writes the bytes; cancel writes nothing', async () => {
  const png = new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' })
  save.mockResolvedValueOnce('/out/view')
  expect(await tauriPlatform.savePng!(png, 'VDD-3d.png')).toBe('/out/view.png')
  expect(save.mock.calls[0][0]).toMatchObject({ defaultPath: 'VDD-3d.png', filters: [{ name: 'PNG image', extensions: ['png'] }] })
  expect(invoke).toHaveBeenCalledWith('save_png', { path: '/out/view.png', bytes: [137, 80, 78, 71] })
  invoke.mockClear()
  save.mockResolvedValueOnce(null)
  expect(await tauriPlatform.savePng!(png, 'VDD-3d.png')).toBeNull()
  expect(invoke).not.toHaveBeenCalled()
  save.mockResolvedValueOnce('/ro/view.png')
  invoke.mockImplementationOnce(async () => { throw '/ro/view.png: permission denied' })
  await expect(tauriPlatform.savePng!(png, 'x.png')).rejects.toThrow('permission denied')
})

test('browser savePng downloads the image under its name', async () => {
  const clicks: string[] = []
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { clicks.push(this.download) })
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: vi.fn() }))
  expect(await browserPlatform.savePng!(new Blob([], { type: 'image/png' }), 'VDD-3d.png')).toBe('VDD-3d.png')
  expect(clicks).toEqual(['VDD-3d.png'])
  click.mockRestore()
})

// ---- KiCad hand-off (Task 11) ---------------------------------------------------------------------------------------
test('tauri hand-off: the listener is attached before the one take, and each hand-off is delivered', async () => {
  vi.useRealTimers()
  invoke.mockImplementation(async (c: string) => { order.push(`invoke:${c}`); return c === 'kicad_handoff_take' ? { socket: 'ipc:///tmp/k.sock' } : undefined })
  const got: string[] = []
  const off = tauriPlatform.kicad!.onHandoff(s => got.push(s))
  await new Promise(r => setTimeout(r, 10))
  expect(listeners.get('kicad://handoff')?.size).toBe(1)
  expect(order).toEqual(['listen:kicad://handoff', 'invoke:kicad_handoff_take'])
  expect(got).toEqual(['ipc:///tmp/k.sock'])
  for (const cb of [...listeners.get('kicad://handoff')!]) cb({ payload: { socket: 'ipc:///tmp/second.sock' } })
  expect(got).toEqual(['ipc:///tmp/k.sock', 'ipc:///tmp/second.sock'])
  off()
  await new Promise(r => setTimeout(r, 10))
  expect(unlisten).toHaveBeenCalledWith('kicad://handoff')
})

test('tauri hand-off: unsubscribing before listen resolves takes nothing, and the next subscription gets the hand-off', async () => {
  vi.useRealTimers()
  invoke.mockImplementation(async (c: string) => (c === 'kicad_handoff_take' ? { socket: 'ipc:///tmp/k.sock' } : undefined))
  const first: string[] = [], second: string[] = []
  tauriPlatform.kicad!.onHandoff(s => first.push(s))() // StrictMode: mount, unmount before the listener is attached
  tauriPlatform.kicad!.onHandoff(s => second.push(s))
  await new Promise(r => setTimeout(r, 10))
  expect(invoke.mock.calls.filter(c => c[0] === 'kicad_handoff_take')).toHaveLength(1)
  expect(first).toEqual([])
  expect(second).toEqual(['ipc:///tmp/k.sock'])
})

test('tauri link: stderr lines of the link process reach onLog', async () => {
  invoke.mockImplementation(async (c: string) => (c === 'link_start' ? 1 : undefined))
  const lines: string[] = []
  await tauriPlatform.kicad!.startLink('ipc:///tmp/k.sock', l => lines.push(l))
  channels[0].onmessage({ kind: 'log', gen: 1, line: 'connecting to KiCad' })
  expect(lines).toEqual(['connecting to KiCad'])
})

test('tauri hand-off: nothing waiting delivers nothing', async () => {
  vi.useRealTimers()
  const got: string[] = []
  tauriPlatform.kicad!.onHandoff(s => got.push(s))
  await new Promise(r => setTimeout(r, 10))
  expect(got).toEqual([])
})

test('browser hand-off fires once with ?kicad= and plugin calls say desktop app only', async () => {
  vi.useRealTimers()
  window.history.replaceState({}, '', '/?kicad=ipc:///tmp/k.sock')
  const got: string[] = []
  browserPlatform.kicad!.onHandoff(s => got.push(s))
  await new Promise(r => setTimeout(r, 5))
  expect(got).toEqual(['ipc:///tmp/k.sock'])
  window.history.replaceState({}, '', '/')
  await expect(browserPlatform.kicad!.installPlugin()).rejects.toThrow('desktop app only')
  await expect(browserPlatform.kicad!.pluginStatus()).rejects.toThrow('desktop app only')
  await expect(browserPlatform.kicad!.removePlugin()).rejects.toThrow('desktop app only')
})
