import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'
import { FakeClient } from './store/fakeClient'
import type { AppStore } from './store/store'
import type { Platform } from './platform/platform'
import type { Rail } from './engine/types'

// ---- stubs -----------------------------------------------------------------------------------------------------------

const saved: { [k: string]: PropertyDescriptor | undefined } = {}
beforeAll(() => {
  saved.ctx = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { configurable: true, value: () => null }) // jsdom has no canvas backend
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
})
afterAll(() => {
  if (saved.ctx) Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', saved.ctx)
  vi.unstubAllGlobals()
})

// ---- fixture ---------------------------------------------------------------------------------------------------------

const sq = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
const LAYERS = ['F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu']
const rail: Rail = {
  net: '+0V85_CORE', ref_net: 'GND', voltage: 0.85, ripple_pct: 3, budget_pct: 3, load_step_a: 3, fmax_hz: 100e6,
  source: { ref: 'U3' }, sinks: [{ ref: 'U1', current_a: 9 }], port: { ref: 'U1' },
}
const board = { board_id: 'b1', layers: LAYERS, nets: ['GND', '+0V85_CORE'], warnings: [], outline_mm: sq(0, 0, 100, 40), stackup: [], footprints: [] }
function b64(a: number[]) {
  const f = new Float32Array(a); let s = ''
  for (const b of new Uint8Array(f.buffer)) s += String.fromCharCode(b)
  return btoa(s)
}
const dcWire = {
  converged: true, delta: 0.001, h_mm: 50, max_drop_v: 0.0355, band_v: [0.03, 0.04], budget_v: 0.0255, passed: false,
  load_drops: {}, pad_drops: {}, grid: { x0_mm: 0, y0_mm: 0, h_mm: 50, nx: 2, ny: 1, layers: ['In2.Cu'] },
  drop_mv: [b64([1, 2])], j_a_per_mm: [b64([1, 2])], warnings: [], via_current_max_a: 0, vias: [], findings: [],
}
const pdnWire = {
  f: [1e6, 1e7], z: [0.005, 0.02], z_lo: [0.004, 0.018], z_hi: [0.006, 0.022], z_target: 0.0085, f_max: 100e6,
  markers: { M1: [1e7, 0.02], M2: [1e7, 0.02], M3: null }, unconfirmed: [], warnings: [], decaps: [], share: {}, z_elem: {}, findings: [],
}

function script(c: FakeClient, board_id = 'b1') {
  c.on('engine.version', { version: '0.1.0' })
  c.on('project.open', (p: { path: string }) => ({ path: p.path, board_path: '/p/demo.kicad_pcb', board: { ...board, board_id }, rails: [rail], overrides: {} }))
  c.on('board.open', { ...board, board_id })
  c.on('board.geometry', (p: { layer: string }) => ({ layer: p.layer, nets: {}, tracks: [], vias: [], pads: [], arcs: [], zones: [] }))
  c.on('nets.classify', [])
  c.on('dc.run', (_p: unknown, n: number) => ({ job_id: `j${n}` }))
  c.on('dc.result', dcWire)
  c.on('pdn.run', pdnWire)
  c.on('report.export', (p: { path: string }) => ({ path: p.path, verdict: 'NOT SIGNED OFF' }))
  c.on('board.close', { closed: true })
  c.on('project.save', (p: { path: string }) => ({ path: p.path, sha256: 'x' }))
}

let clients: FakeClient[]
let createClient: ReturnType<typeof vi.fn<() => Promise<ReturnType<FakeClient['asClient']>>>>
let platform: Platform
let store: AppStore

beforeEach(() => {
  clients = []
  createClient = vi.fn(async () => {
    const c = new FakeClient(); script(c, `b${clients.length + 1}`); clients.push(c)
    return c.asClient()
  })
  platform = {
    openFileDialog: vi.fn(async () => '/p/other.project.toml'),
    saveFileDialog: vi.fn(async () => '/out/report.html'),
    watchFile: async () => () => {},
    printReport: vi.fn(async () => {}),
  }
})

async function mount(open = true) {
  render(<App createClient={createClient} platform={platform} onReady={(s) => { store = s }} />)
  await screen.findByRole('status', { name: 'Status bar' })
  if (open) await act(() => store.getState().openProject('/p/demo.project.toml'))
}
const toolbar = () => screen.getByRole('toolbar', { name: 'Main toolbar' })
const tb = (name: string | RegExp) => within(toolbar()).getByRole('button', { name })

// ---- assembly --------------------------------------------------------------------------------------------------------

test('the app shell without a board makes no board, engine or KiCad link claims', async () => {
  createClient = vi.fn(async () => { const c = new FakeClient(); script(c); c.on('engine.version', () => new Promise(() => {})); return c.asClient() })
  await mount(false)
  expect(screen.getByText('Starting engine…')).toBeTruthy()
  expect(screen.getByText('KiCad link: off')).toBeTruthy()
  expect(screen.getAllByText('No board loaded').length).toBeGreaterThan(0)
  expect(document.body.textContent).not.toMatch(/IPC linked|Ready|demo_board|rev B|\+0V85|GND|PWR/)
})

test('one client and one store; the engine version reaches the status bar', async () => {
  await mount()
  expect(createClient).toHaveBeenCalledTimes(1)
  expect(clients[0].count('engine.version')).toBe(1)
  await waitFor(() => expect(screen.getByText('Ready · engine 0.1.0')).toBeTruthy())
})

test('tabs are bound to store.tab and show the rail net on the board and PDN tabs', async () => {
  await mount()
  const tabs = screen.getByRole('tablist', { name: 'Views' })
  expect(within(tabs).getByRole('tab', { name: /Board · DC IR drop/ }).textContent).toContain('+0V85_CORE')
  expect(within(tabs).getByRole('tab', { name: /PDN impedance/ }).textContent).toContain('+0V85_CORE')
  expect(within(tabs).getByRole('tab', { name: /3D view/ }).textContent).toContain('+0V85_CORE')
  expect(within(tabs).getByRole('tab', { name: /3D view/ }).getAttribute('aria-disabled')).toBeNull()
  fireEvent.click(within(tabs).getByRole('tab', { name: /Net classification/ }))
  expect(store.getState().tab).toBe('classification')
  act(() => { store.getState().setTab('pdn') })
  expect(within(tabs).getByRole('tab', { name: /PDN impedance/ }).getAttribute('aria-selected')).toBe('true')
})

test('the PDN tab puts its cards in the right column', async () => {
  await mount()
  await act(() => store.getState().runPdn())
  act(() => { store.getState().setTab('pdn') })
  const right = document.querySelector('[data-region="right"]') as HTMLElement
  expect(within(right).getByRole('region', { name: 'Plane map at cursor' })).toBeTruthy()
  expect(within(right).queryByRole('region', { name: 'Analysis setup' })).toBeNull()
  act(() => { store.getState().setTab('board') })
  expect(within(right).getByRole('region', { name: 'Analysis setup' })).toBeTruthy()
})

// ---- toolbar ---------------------------------------------------------------------------------------------------------

test('toolbar Run all runs DC and PDN; Run and Export disable while running', async () => {
  await mount()
  let release: () => void = () => {}
  clients[0].on('dc.result', () => new Promise((res) => { release = () => res(dcWire) }))
  fireEvent.click(tb(/Run all/))
  await waitFor(() => expect(store.getState().running).toBe('all'))
  expect((tb(/Run all/) as HTMLButtonElement).disabled).toBe(true)
  expect((tb('Sign-off report (HTML)') as HTMLButtonElement).disabled).toBe(true)
  await act(async () => { release() })
  await waitFor(() => expect(store.getState().running).toBeNull())
  expect(clients[0].count('pdn.run')).toBe(1)
  expect((tb(/Run all/) as HTMLButtonElement).disabled).toBe(false)
})

test('toolbar sign-off report exports HTML through the platform dialog', async () => {
  await mount()
  fireEvent.click(tb('Sign-off report (HTML)'))
  await waitFor(() => expect(clients[0].count('report.export')).toBe(1))
  expect(clients[0].last('report.export').params.path).toBe('/out/report.html')
})

test('toolbar tools, zoom and panel buttons drive the store', async () => {
  await mount()
  fireEvent.click(tb('Probe (P)')); expect(store.getState().tool).toBe('probe')
  fireEvent.click(tb('Measure distance (M)')); expect(store.getState().tool).toBe('measure')
  fireEvent.click(tb('Select (S)')); expect(store.getState().tool).toBe('select')
  for (const [name, kind] of [['Zoom to fit (Home)', 'fit'], ['Zoom in (+)', 'in'], ['Zoom out (−)', 'out'], ['Zoom to selection (Z)', 'selection']] as const) {
    fireEvent.click(tb(name))
    expect(store.getState().zoomRequest?.target).toEqual({ kind })
  }
  fireEvent.click(tb('Show or hide the left panel')); expect(store.getState().layout.leftOpen).toBe(false)
  fireEvent.click(tb('Show or hide the right panel')); expect(store.getState().layout.rightOpen).toBe(false)
  fireEvent.click(tb('Show or hide the bottom dock')); expect(store.getState().layout.dockOpen).toBe(false)
  fireEvent.click(tb('Maximise the board view'))
  expect(store.getState().layout).toMatchObject({ leftOpen: true, rightOpen: true, dockOpen: true })
  fireEvent.click(tb('Maximise the board view'))
  expect(store.getState().layout).toMatchObject({ leftOpen: false, rightOpen: false, dockOpen: false })
  expect(document.querySelector('[data-region="left"]')!.hasAttribute('inert')).toBe(true)
})

test('toolbar buttons with no M1 feature are disabled with their milestone', async () => {
  await mount()
  for (const name of ['Stackup editor · M2', 'Model library · M2']) expect((tb(name) as HTMLButtonElement).disabled).toBe(true)
})

// ---- menus -----------------------------------------------------------------------------------------------------------

test('File > Open project… asks for a path in the in-app dialog and opens it', async () => {
  const { browserPlatform } = await import('./platform/platform')
  platform = browserPlatform
  await mount()
  fireEvent.click(screen.getByRole('menuitem', { name: 'File' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Open project…' }))
  const input = await screen.findByRole('textbox', { name: 'Path' })
  fireEvent.change(input, { target: { value: '/p/second.project.toml' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  await waitFor(() => expect(clients[0].last('project.open').params.path).toBe('/p/second.project.toml'))
})

test('menu items without an M1 feature carry their milestone hint; run and export items disable while running', async () => {
  await mount()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Tools' }))
  const stackup = screen.getByRole('menuitem', { name: /Stackup editor/ })
  expect(stackup.getAttribute('aria-disabled')).toBe('true'); expect(stackup.textContent).toContain('M2')
  fireEvent.keyDown(document, { key: 'Escape' })
  fireEvent.click(screen.getByRole('menuitem', { name: 'View' }))
  expect(screen.queryByRole('menuitem', { name: /3D fields/ })).toBeNull()
  fireEvent.click(screen.getByRole('menuitemradio', { name: /3D view/ }))
  expect(store.getState().tab).toBe('view3d')
  fireEvent.click(screen.getByRole('menuitem', { name: 'View' }))
  expect(screen.getByRole('menuitemradio', { name: /3D view/ }).getAttribute('aria-checked')).toBe('true')
  fireEvent.keyDown(document, { key: 'Escape' })

  act(() => { store.setState({ running: 'dc' }) })
  fireEvent.click(screen.getByRole('menuitem', { name: 'Analysis' }))
  for (const n of ['Run DC', 'Run PDN', 'Run all']) expect(screen.getByRole('menuitem', { name: n }).getAttribute('aria-disabled')).toBe('true')
  fireEvent.keyDown(document, { key: 'Escape' })
  fireEvent.click(screen.getByRole('menuitem', { name: 'File' }))
  for (const n of ['Export report (HTML)…', 'Export report (PDF)…']) expect(screen.getByRole('menuitem', { name: n }).getAttribute('aria-disabled')).toBe('true')
})

test('Analysis > Run DC and View > zoom items reach the store', async () => {
  await mount()
  fireEvent.click(screen.getByRole('menuitem', { name: 'Analysis' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Run DC' }))
  await waitFor(() => expect(store.getState().dc.result).toBeDefined())
  fireEvent.click(screen.getByRole('menuitem', { name: 'View' }))
  fireEvent.click(screen.getByRole('menuitemradio', { name: /PDN impedance/ }))
  expect(store.getState().tab).toBe('pdn')
  fireEvent.click(screen.getByRole('menuitem', { name: 'View' }))
  fireEvent.click(screen.getByRole('menuitem', { name: /Zoom to fit/ }))
  expect(store.getState().zoomRequest?.target).toEqual({ kind: 'fit' })
})

// ---- status bar, banner ----------------------------------------------------------------------------------------------

test('status bar Restart builds a new client, re-opens the board and fetches its version', async () => {
  await mount()
  act(() => { clients[0].close('exit 1') })
  expect(screen.getByText('Engine stopped')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
  await waitFor(() => expect(store.getState().engine.status).toBe('ready'))
  expect(createClient).toHaveBeenCalledTimes(2)
  expect(clients[1].count('board.open')).toBe(1)
  await waitFor(() => expect(clients[1].count('engine.version')).toBe(1))
  expect(store.getState().project!.board.board_id).toBe('b2')
})

test('a board file change on disk shows the on-disk banner with Re-solve above the board', async () => {
  let fire: () => void = () => {}
  platform.watchFile = async (_p, cb) => { fire = cb; return () => {} }
  await mount()
  await act(() => store.getState().runDc())
  act(() => fire())
  const banner = screen.getByRole('alert', { name: 'Stale results' })
  expect(banner.textContent).toContain('Board file changed on disk — results are stale.')
  expect(within(banner).getByRole('button', { name: 'Re-solve' })).toBeTruthy()
})

test('the stale banner shows only when a stale result exists, and Re-solve runs everything', async () => {
  await mount()
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) })
  expect(screen.queryByRole('alert', { name: 'Stale results' })).toBeNull()
  await act(() => store.getState().runDc())
  act(() => { store.getState().updateRail(0, { voltage: 0.85 }) })
  const banner = screen.getByRole('alert', { name: 'Stale results' })
  fireEvent.click(within(banner).getByRole('button', { name: 'Re-solve' }))
  await waitFor(() => expect(screen.queryByRole('alert', { name: 'Stale results' })).toBeNull())
  expect(clients[0].count('pdn.run')).toBe(1)
})

// ---- start-up failure (R48) ------------------------------------------------------------------------------------------
test('an engine that cannot start shows in the status bar and the solver log, and Restart then works', async () => {
  let attempt = 0
  createClient = vi.fn(async () => {
    if (++attempt === 1) throw new Error('Engine could not start: no such file or directory')
    const c = new FakeClient(); script(c, 'b1'); clients.push(c); return c.asClient()
  })
  await mount(false)
  expect(await screen.findByText('Engine stopped')).toBeTruthy()
  expect(screen.queryByText('Starting engine…')).toBeNull()
  expect(store.getState().log.some(l => l.level === 'error' && l.text === 'Engine could not start: no such file or directory')).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
  await waitFor(() => expect(store.getState().engine.status).toBe('ready'))
  await waitFor(() => expect(clients[0].count('engine.version')).toBe(1))
  expect(createClient).toHaveBeenCalledTimes(2)
})

test('the menu Restart engine and the status bar Restart share one restart', async () => {
  await mount()
  act(() => { clients[0].close('exit 1') })
  let release: () => void = () => {}
  const gate = new Promise<void>(r => { release = r })
  const base = createClient.getMockImplementation()!
  createClient.mockImplementation(async () => { await gate; return base() })
  fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Window' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Restart engine' }))
  release()
  await waitFor(() => expect(store.getState().engine.status).toBe('ready'))
  expect(createClient).toHaveBeenCalledTimes(2) // the first start and one restart
})

// ---- Final fix wave ----------------------------------------------------------------------------------------------------

test('a disk change with no results shows Board changed on disk — Reload, and Reload re-opens the board (I17)', async () => {
  let fire: () => void = () => {}
  platform.watchFile = async (_p, cb) => { fire = cb; return () => {} }
  await mount()
  expect(screen.queryByRole('alert')).toBeNull()
  clients[0].on('board.open', { ...board, board_id: 'b7' })
  act(() => fire())
  const banner = screen.getByRole('alert', { name: 'Board changed on disk' })
  expect(banner.textContent).toContain('Board changed on disk — Reload')
  fireEvent.click(within(banner).getByRole('button', { name: 'Reload' }))
  await waitFor(() => expect(store.getState().project!.board.board_id).toBe('b7'))
  expect(screen.queryByRole('alert')).toBeNull()
  expect(clients[0].count('dc.run')).toBe(0)
})

test('Open project with unsaved changes asks Save / Discard / Cancel in the window (I7)', async () => {
  await mount()
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) })
  fireEvent.click(screen.getByRole('menuitem', { name: 'File' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Open project…' }))
  let dlg = await screen.findByRole('dialog', { name: 'Unsaved changes' })
  expect(dlg.textContent).toContain('demo.project.toml has unsaved changes')
  fireEvent.click(within(dlg).getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(platform.openFileDialog).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('menuitem', { name: 'File' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Open project…' }))
  dlg = await screen.findByRole('dialog', { name: 'Unsaved changes' })
  fireEvent.click(within(dlg).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(clients[0].last('project.open').params.path).toBe('/p/other.project.toml'))
  expect(clients[0].last('project.save').params.path).toBe('/p/demo.project.toml')
})

test('the window close is guarded through the platform: it asks only while there are unsaved changes (I7)', async () => {
  let guard: Parameters<NonNullable<Platform['guardClose']>>[0] | undefined
  const release = vi.fn()
  platform.guardClose = (g) => { guard = g; return release }
  await mount()
  expect(guard!.dirty()).toBe(false)
  expect(await guard!.confirm()).toBe(true)
  const seen: boolean[] = []
  const unsub = guard!.subscribe(() => seen.push(guard!.dirty()))
  act(() => { store.getState().updateRail(0, { voltage: 0.9 }) })
  expect(seen.at(-1)).toBe(true)
  unsub()
  const answer = guard!.confirm()
  const dlg = await screen.findByRole('dialog', { name: 'Unsaved changes' })
  fireEvent.click(within(dlg).getByRole('button', { name: 'Discard' }))
  expect(await answer).toBe(true)
})

test('the Cross-probe toggle shows only while linked or on another board, and drives the store', async () => {
  await mount()
  expect(screen.queryByRole('checkbox', { name: 'Cross-probe' })).toBeNull()
  act(() => store.setState({ link: { state: 'lost', unsupported: [] } }))
  expect(screen.queryByRole('checkbox', { name: 'Cross-probe' })).toBeNull()
  act(() => store.setState({ link: { state: 'other-board', unsupported: [] } }))
  const box = within(toolbar()).getByRole('checkbox', { name: 'Cross-probe' }) as HTMLInputElement
  expect(box.checked).toBe(true)
  fireEvent.click(box)
  expect(store.getState().crossProbe).toBe(false)
})

test('the toolbar Solve live board is disabled while zones are being refilled, as the menu item is (M9)', async () => {
  await mount()
  act(() => store.setState({ link: { state: 'linked', unsupported: [] } }))
  expect((tb('Solve live board') as HTMLButtonElement).disabled).toBe(false)
  act(() => store.setState({ refilling: true }))
  expect((tb('Solve live board') as HTMLButtonElement).disabled).toBe(true)
  act(() => store.setState({ refilling: false }))
  expect((tb('Solve live board') as HTMLButtonElement).disabled).toBe(false)
})
