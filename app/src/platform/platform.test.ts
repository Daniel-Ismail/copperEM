import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const invoke = vi.fn(async (_c: string, _a?: unknown): Promise<unknown> => undefined)
const open = vi.fn(async (_o?: unknown): Promise<unknown> => null)
const save = vi.fn(async (_o?: unknown): Promise<unknown> => null)
const listeners = new Map<string, Set<() => void>>()
const unlisten = vi.fn()
vi.mock('@tauri-apps/api/core', () => ({ invoke: (c: string, a?: unknown) => invoke(c, a) }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: (o?: unknown) => open(o), save: (o?: unknown) => save(o) }))
vi.mock('@tauri-apps/api/event', () => ({
  listen: async (name: string, cb: () => void) => {
    if (!listeners.has(name)) listeners.set(name, new Set())
    listeners.get(name)!.add(cb)
    return () => { unlisten(name); listeners.get(name)!.delete(cb) }
  },
}))
const emitChanged = () => { for (const cb of [...(listeners.get('board://changed') ?? [])]) cb() }

import { browserPlatform, tauriPlatform } from './platform'
import { answerPath, currentPathRequest } from './pathPrompt'

beforeEach(() => { vi.useFakeTimers(); invoke.mockReset(); invoke.mockImplementation(async () => undefined); open.mockClear(); save.mockClear(); unlisten.mockClear(); listeners.clear() })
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

test('watchFile is a thin wrapper: the shell watches, the board://changed event calls back, the unsubscribe stops the shell', async () => {
  const cb = vi.fn()
  const stop = await tauriPlatform.watchFile('/p/demo.kicad_pcb', cb)
  expect(invoke).toHaveBeenCalledWith('watch_board', { path: '/p/demo.kicad_pcb' })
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
