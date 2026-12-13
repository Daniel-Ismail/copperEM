import { afterEach, beforeEach, expect, test, vi } from 'vitest'

const invoke = vi.fn(async (_c: string, _a?: unknown): Promise<unknown> => undefined)
const open = vi.fn(async (_o?: unknown): Promise<unknown> => null)
const save = vi.fn(async (_o?: unknown): Promise<unknown> => null)
type WatchCb = (e: { paths: string[]; type: unknown }) => void
let watchCb: WatchCb | null = null
const watch = vi.fn(async (_p: string, cb: WatchCb, _o?: unknown) => { watchCb = cb; return stopWatch })
const stopWatch = vi.fn()
vi.mock('@tauri-apps/api/core', () => ({ invoke: (c: string, a?: unknown) => invoke(c, a) }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: (o?: unknown) => open(o), save: (o?: unknown) => save(o) }))
vi.mock('@tauri-apps/plugin-fs', () => ({ watchImmediate: (p: string, cb: WatchCb, o?: unknown) => watch(p, cb, o) }))

import { browserPlatform, tauriPlatform } from './platform'
import { answerPath, currentPathRequest } from './pathPrompt'

beforeEach(() => { vi.useFakeTimers(); invoke.mockClear(); open.mockClear(); save.mockClear(); watch.mockClear(); stopWatch.mockClear(); watchCb = null })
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

test('watchFile watches the parent folder, filters to the file and debounces 500 ms', async () => {
  const cb = vi.fn()
  const stop = await tauriPlatform.watchFile('/p/demo.kicad_pcb', cb)
  expect(invoke).toHaveBeenCalledWith('allow_watch', { path: '/p/demo.kicad_pcb' })
  expect(watch.mock.calls[0][0]).toBe('/p')
  expect(watch.mock.calls[0][2]).toMatchObject({ recursive: false })
  watchCb!({ paths: ['/p/other.txt'], type: 'any' })
  vi.advanceTimersByTime(1000); expect(cb).not.toHaveBeenCalled()
  watchCb!({ paths: ['/p/demo.kicad_pcb'], type: { modify: {} } })
  watchCb!({ paths: ['/p/demo.kicad_pcb'], type: { modify: {} } })
  vi.advanceTimersByTime(499); expect(cb).not.toHaveBeenCalled()
  vi.advanceTimersByTime(2); expect(cb).toHaveBeenCalledTimes(1)
  watchCb!({ paths: ['/p/demo.kicad_pcb'], type: 'any' })
  stop()
  expect(stopWatch).toHaveBeenCalled()
  vi.advanceTimersByTime(1000); expect(cb).toHaveBeenCalledTimes(1) // stopping cancels a pending notification
})

test('watchFile handles Windows separators', async () => {
  const cb = vi.fn()
  await tauriPlatform.watchFile('C:\\b\\demo.kicad_pcb', cb)
  expect(watch.mock.calls[0][0]).toBe('C:\\b')
  watchCb!({ paths: ['C:\\b\\demo.kicad_pcb'], type: 'any' })
  vi.advanceTimersByTime(600); expect(cb).toHaveBeenCalledTimes(1)
})

test('printReport opens the report window through the shell command', async () => {
  await tauriPlatform.printReport('/o/r.html')
  expect(invoke).toHaveBeenCalledWith('print_report', { path: '/o/r.html' })
})
