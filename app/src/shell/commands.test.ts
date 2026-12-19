import { FakeClient } from '../store/fakeClient'
import { createAppStore, type AppStore } from '../store/store'
import type { Platform } from '../platform/platform'
import type { Rail } from '../engine/types'
import { fakePdnResult } from '../engine/fakeTransport'
import { buildMenus, makeCommands, menuState, type UnsavedAnswer } from './commands'
import type { Menu, MenuItem } from './MenuBar'

const rail: Rail = { net: 'VDD', voltage: 0.85, source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }] }
const board = { board_id: 'b1', layers: ['F.Cu'], nets: ['GND', 'VDD'], warnings: [], outline_mm: [], stackup: [], footprints: [] }

let client: FakeClient
let store: AppStore
let platform: Platform & { open: string | null; save: string | null }
let answers: UnsavedAnswer[]
let asked: number

function script(c: FakeClient) {
  c.on('project.open', (p: { path: string }) => ({ path: p.path, board_path: '/p/demo.kicad_pcb', board, rails: [rail], overrides: {} }))
  c.on('board.open', board)
  c.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  c.on('nets.classify', [])
  c.on('board.close', { closed: true })
  c.on('project.save', (p: { path: string }) => ({ path: p.path, sha256: 'x' }))
  c.on('dc.run', { job_id: 'j1' })
  c.on('dc.result', () => new Promise(() => {}))
}

beforeEach(async () => {
  client = new FakeClient(); script(client)
  platform = {
    open: '/p/other.project.toml', save: '/p/saved.project.toml',
    openFileDialog: vi.fn(async () => platform.open),
    saveFileDialog: vi.fn(async () => platform.save),
    watchFile: async () => () => {},
    printReport: async () => {},
  }
  store = createAppStore(client.asClient(), platform)
  answers = []; asked = 0
  await store.getState().openProject('/p/demo.project.toml')
})

const cmds = () => makeCommands(store, platform, async () => client.asClient(), async () => { asked++; return answers.shift() ?? 'cancel' })
const dirty = () => store.getState().updateRail(0, { voltage: 0.9 })

test('a clean project opens another without asking', async () => {
  await cmds().openProject()
  expect(asked).toBe(0)
  expect(client.last('project.open').params.path).toBe('/p/other.project.toml')
})

test('unsaved changes: Cancel opens nothing and keeps the edits (I7)', async () => {
  dirty()
  answers = ['cancel']
  await cmds().openProject()
  await cmds().openBoard()
  expect(asked).toBe(2)
  expect(platform.openFileDialog).not.toHaveBeenCalled()
  expect(client.count('project.open')).toBe(1); expect(client.count('board.open')).toBe(0)
  expect(store.getState().project!.dirty).toBe(true); expect(store.getState().project!.rails[0].voltage).toBe(0.9)
})

test('unsaved changes: Discard opens without saving (I7)', async () => {
  dirty()
  answers = ['discard']
  await cmds().openBoard()
  expect(client.count('project.save')).toBe(0)
  expect(client.count('board.open')).toBe(1)
  expect(store.getState().project!.dirty).toBe(false)
})

test('unsaved changes: Save saves first, then opens; a cancelled save opens nothing (I7)', async () => {
  dirty()
  answers = ['save']
  await cmds().openProject()
  expect(client.last('project.save').params).toMatchObject({ path: '/p/demo.project.toml', rails: [{ voltage: 0.9 }] })
  expect(client.last('project.open').params.path).toBe('/p/other.project.toml')
  // a board without a project file: Save asks where; cancelling that dialog cancels the open
  platform.open = '/p/b.kicad_pcb'
  await cmds().openBoard()
  dirty()
  platform.save = null
  answers = ['save']
  await cmds().openBoard()
  expect(client.count('board.open')).toBe(1)
  expect(store.getState().project!.dirty).toBe(true)
})

test('confirmClose: closes at once when clean, asks when dirty, and a failed save keeps the window (I7)', async () => {
  const c = cmds()
  expect(await c.confirmClose()).toBe(true); expect(asked).toBe(0)
  dirty()
  answers = ['cancel']; expect(await c.confirmClose()).toBe(false)
  answers = ['discard']; expect(await c.confirmClose()).toBe(true)
  client.fail('project.save', 1002, 'read-only')
  answers = ['save']; expect(await c.confirmClose()).toBe(false)
  client.on('project.save', (p: { path: string }) => ({ path: p.path, sha256: 'x' }))
  answers = ['save']; expect(await c.confirmClose()).toBe(true)
  expect(store.getState().project!.dirty).toBe(false)
})

const item = (menus: Menu[], top: string, label: RegExp): MenuItem => {
  const m = menus.find(x => x.label === top)!
  return m.items.find((i): i is MenuItem => i !== 'separator' && label.test(i.label))!
}

test('Window > Restart engine stays enabled while a run is in progress and says it stops the run (I6)', async () => {
  const c = cmds()
  const idle = buildMenus(menuState(store.getState()), c, () => {})
  expect(item(idle, 'Window', /Restart/)).toMatchObject({ label: 'Restart engine' })
  expect(item(idle, 'Window', /Restart/).disabled).toBeFalsy()
  void store.getState().runDc()
  await vi.waitFor(() => expect(store.getState().running).toBe('dc'))
  const busy = buildMenus(menuState(store.getState()), c, () => {})
  expect(item(busy, 'Window', /restart/i)).toMatchObject({ label: 'Stop run and restart engine' })
  expect(item(busy, 'Window', /restart/i).disabled).toBeFalsy()
})

test('Solve live board is disabled when the link is off', () => {
  const c = cmds()
  const analysis = (): MenuItem | undefined => {
    const m = buildMenus(menuState(store.getState()), c, () => {}).find(x => x.label === 'Analysis')!
    return m.items.find((i): i is MenuItem => i !== 'separator' && i.label === 'Solve live board')
  }
  expect(analysis()).toBeUndefined()
  const link = (state: any) => store.setState({ link: { state, unsupported: [] } })
  for (const st of ['connecting', 'lost', 'unsupported']) { link(st); expect(analysis()!.disabled).toBe(true) }
  for (const st of ['linked', 'other-board']) { link(st); expect(analysis()!.disabled).toBeFalsy() }
  store.setState({ running: 'dc' })
  expect(analysis()!.disabled).toBe(true)
})

test('Run all, Export and Solve live are disabled while solve live is in progress', () => {
  const c = cmds()
  store.setState({ link: { state: 'linked', unsupported: [] }, running: 'live' })
  const menus = buildMenus(menuState(store.getState()), c, () => {})
  const item = (top: string, label: string) => menus.find(x => x.label === top)!.items.find((i): i is MenuItem => i !== 'separator' && i.label === label)!
  for (const [top, label] of [['Analysis', 'Run all'], ['Analysis', 'Solve live board'], ['File', 'Export report (HTML)…']]) expect(item(top, label).disabled).toBe(true)
})

test('File > Export Touchstone… sits next to the report export, needs a kept PDN job and exports through the store', async () => {
  const c = cmds()
  const file = () => buildMenus(menuState(store.getState()), c, () => {}).find(x => x.label === 'File')!.items
    .filter((i): i is MenuItem => i !== 'separator').map(i => i.label)
  const ts = () => item(buildMenus(menuState(store.getState()), c, () => {}), 'File', /Touchstone/)
  expect(file().indexOf('Export Touchstone…')).toBe(file().indexOf('Export report (PDF)…') + 1)
  expect(ts().disabled).toBe(true) // no PDN result
  client.onPdn(fakePdnResult())
  await store.getState().runPdn()
  expect(ts().disabled).toBeFalsy()
  client.on('pdn.touchstone', (p: { path: string }) => ({ path: `${p.path}.s2p`, ports: [] }))
  platform.save = '/o/vdd'
  ts().onSelect!()
  await vi.waitFor(() => expect(client.count('pdn.touchstone')).toBe(1))
  expect(platform.saveFileDialog).toHaveBeenLastCalledWith('touchstone', 2)
  store.setState({ running: 'dc' })
  expect(ts().disabled).toBe(true)
})

test('the unsaved prompt Save on an unsaved KiCad board writes nothing and counts as Cancel', async () => {
  const live = { ...board, board_id: 'live-x', live: true, sha256: 'a'.repeat(64) }
  store.setState(st => ({ project: { ...st.project!, board: live as never, boardPath: '/s/live-x.kicad_pcb.zst', liveSourcePath: undefined, dirty: true } }))
  answers = ['save']
  expect(await cmds().confirmClose()).toBe(false)
  expect(client.count('project.save')).toBe(0)
  expect(store.getState().project!.dirty).toBe(true)
})

// ---- Task 14: KiCad menu items -----------------------------------------------------------------------------------------
describe('KiCad menu items (Task 14)', () => {
  const tools = (m = menuState(store.getState()), install = () => {}) => buildMenus(m, cmds(), () => {}, install)
  const toolItem = (menus: Menu[], re: RegExp) => item(menus, 'Tools', re)

  test('install items disabled in the browser', async () => {
    await store.getState().refreshPlugin() // the test platform has no KiCad support: the browser case
    const menus = tools()
    for (const re of [/Install KiCad plugin/, /Remove KiCad plugin/]) {
      const it = toolItem(menus, re)
      expect(it.hint).toBe('desktop')
      expect(it.disabled || !it.onSelect || !!it.hint).toBe(true)
    }
  })

  test('install items disabled in the browser from the start', () => {
    const menus = tools() // no refreshPlugin: the platform is known synchronously
    for (const re of [/Install KiCad plugin/, /Remove KiCad plugin/]) expect(toolItem(menus, re).hint).toBe('desktop')
  })

  test('Solve live board is disabled while a refill runs', () => {
    const base = menuState(store.getState())
    const solve = (m: typeof base) => item(tools(m), 'Analysis', /Solve live board/)
    expect(solve({ ...base, linkState: 'linked', refilling: false }).disabled).toBeFalsy()
    expect(solve({ ...base, linkState: 'linked', refilling: true }).disabled).toBe(true)
  })

  test('Remove is enabled when the installed state is unknown', () => {
    const base = menuState(store.getState())
    expect(toolItem(tools({ ...base, plugin: { desktop: true, installed: null } }), /Remove KiCad plugin/).disabled).toBeFalsy()
  })

  test('on the desktop Install is enabled and Remove only when something is installed', () => {
    const base = menuState(store.getState())
    const none = tools({ ...base, plugin: { desktop: true, installed: [] } })
    expect(toolItem(none, /Install KiCad plugin/).hint).toBeUndefined()
    expect(toolItem(none, /Install KiCad plugin/).disabled).toBeFalsy()
    expect(toolItem(none, /Remove KiCad plugin/).disabled).toBe(true)
    const some = tools({ ...base, plugin: { desktop: true, installed: ['/k/dev.copperem.kicad'] } })
    expect(toolItem(some, /Remove KiCad plugin/).disabled).toBeFalsy()
  })

  test('Install opens the dialog through the callback', () => {
    const open = vi.fn()
    const base = menuState(store.getState())
    toolItem(tools({ ...base, plugin: { desktop: true, installed: [] } }, open), /Install KiCad plugin/).onSelect!()
    expect(open).toHaveBeenCalledTimes(1)
  })

  test('Place and Clear markers are disabled unless linked', () => {
    const base = menuState(store.getState())
    for (const re of [/Place markers in KiCad/, /Clear markers in KiCad/]) {
      expect(toolItem(tools({ ...base, linkState: 'off' }), re).disabled).toBe(true)
      expect(toolItem(tools({ ...base, linkState: 'other-board' }), re).disabled).toBe(true)
      expect(toolItem(tools({ ...base, linkState: 'linked' }), re).disabled).toBeFalsy()
      expect(toolItem(tools({ ...base, linkState: 'linked', running: true }), re).disabled).toBeFalsy()
    }
  })
})
