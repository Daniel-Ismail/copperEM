import type { EngineClient } from '../engine/rpc'
import type { Platform } from '../platform/platform'
import type { AppState, AppStore, Layout, Tab, Tool } from '../store/store'
import type { Menu } from './MenuBar'
import type { ZoomKind } from './Toolbar'
import { askUnsaved, type UnsavedAnswer } from './unsavedPrompt'

export type { UnsavedAnswer }

export const DEFAULT_LAYOUT: Layout = { leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 }

const basename = (p: string) => p.split(/[\\/]/).pop() ?? p

/**
 * Every toolbar and menu action, on the store. Failures are already in the solver log, so they are not rethrown.
 * `ask` is the Save / Discard / Cancel question for unsaved changes (I7); the in-app dialog by default.
 */
export function makeCommands(store: AppStore, platform: Platform, createClient: () => Promise<EngineClient>,
  ask: (what: string) => Promise<UnsavedAnswer> = askUnsaved) {
  const st = () => store.getState()
  const quiet = (p: Promise<unknown>) => p.then(() => {}, () => {})
  const layout = (patch: Partial<Layout>) => st().setLayout({ ...st().layout, ...patch })
  /**
   * I7: before unsaved changes would be lost, Save / Discard / Cancel. True to go on: nothing unsaved, Discard, or a Save
   * that wrote the file (a cancelled save dialog or a failed save keeps the changes and stops).
   */
  const confirmClose = async (): Promise<boolean> => {
    const p = st().project
    if (!p?.dirty) return true
    const a = await ask(p.path ? basename(p.path) : basename(p.boardPath))
    if (a === 'cancel') return false
    if (a === 'discard') return true
    try { await st().saveProject() } catch { return false }
    return !st().project?.dirty
  }
  return {
    openProject: () => quiet((async () => {
      if (!await confirmClose()) return
      const p = await platform.openFileDialog('project'); if (p) await st().openProject(p)
    })()),
    openBoard: () => quiet((async () => {
      if (!await confirmClose()) return
      const p = await platform.openFileDialog('board'); if (p) await st().openBoard(p)
    })()),
    confirmClose,
    save: () => quiet(st().saveProject()),
    saveAs: () => quiet((async () => { const p = await platform.saveFileDialog('project'); if (p) await st().saveProject(p) })()),
    exportReport: (kind: 'html' | 'pdf') => quiet(st().exportReport(kind)),
    exportTouchstone: () => quiet(st().saveTouchstone()),
    setUpRails: () => st().setRailSetupOpen(true),
    powerTree: () => st().setTreeOpen(true),
    setUpSi: () => { st().setTab('si'); st().setSiOpen(true) },
    runSi: () => { st().setTab('si'); return quiet(st().runSi()) },
    exportSi: () => quiet(st().exportSiReport()),
    runDc: () => quiet(st().runDc()),
    runPdn: () => quiet(st().runPdn()),
    runAll: () => quiet(st().runAll()),
    solveLive: () => quiet(st().solveLive()),
    placeMarkers: () => quiet(st().placeMarkers()),
    clearMarkers: () => quiet(st().clearMarkers()),
    removePlugin: () => quiet(st().removePlugin()),
    tool: (t: Tool) => st().setTool(t),
    zoom: (kind: ZoomKind) => st().requestZoom({ kind }),
    tab: (t: Tab) => st().setTab(t),
    toggle: (k: 'leftOpen' | 'rightOpen' | 'dockOpen') => layout({ [k]: !st().layout[k] }),
    focusMode: () => {
      const l = st().layout, on = !l.leftOpen && !l.rightOpen && !l.dockOpen
      layout({ leftOpen: on, rightOpen: on, dockOpen: on })
    },
    resetLayout: () => st().setLayout(DEFAULT_LAYOUT),
    clearSelection: () => st().clearSelection(),
    clearProbes: () => st().clearProbes(),
    /**
     * Status bar and menu Restart (R36, R48): a new engine, the project re-opened with every unsaved edit kept, then its
     * version. Single-flight in the store, so every entry point shares one restart.
     */
    restart: () => st().restart(createClient),
  }
}
export type Commands = ReturnType<typeof makeCommands>

/** What the menus depend on, picked from the store. */
export function menuState(s: AppState) {
  return {
    hasProject: s.project !== null,
    hasSi: !!s.project?.si,
    canRun: !!s.project?.rails[s.activeRail]?.net,
    running: s.running !== null,
    /** a kept PDN job is on screen: its port matrix can be exported as Touchstone */
    hasPdnJob: !!s.pdn.result && !!s.pdn.jobId,
    linkState: s.link.state,
    plugin: s.plugin,
    refilling: s.refilling,
    tab: s.tab,
    tool: s.tool,
    layout: s.layout,
    hasSelection: s.selection.nets.length + s.selection.parts.length + s.selection.zones.length + s.selection.vias.length > 0,
    hasProbes: s.probes.length > 0,
  }
}
export type MenuState = ReturnType<typeof menuState>

/**
 * The menu model. Items with no M1 feature behind them carry their milestone (`M2` / `M3`) and are disabled; Run and
 * Export items are disabled while a run or export is in progress (R31, R36).
 */
export function buildMenus(m: MenuState, c: Commands, about: () => void, installPlugin: () => void = () => {}): Menu[] {
  const busy = m.running || !m.canRun
  const kicad = m.linkState === 'linked' // KiCad actions need the link to the board that is open
  const desktop = m.plugin?.desktop !== false // unknown until read: the dialog reads it itself
  const focus = !m.layout.leftOpen && !m.layout.rightOpen && !m.layout.dockOpen
  return [
    { label: 'File', items: [
      { label: 'Open project…', onSelect: c.openProject },
      { label: 'Open board…', onSelect: c.openBoard },
      'separator',
      { label: 'Save project', onSelect: c.save, disabled: !m.hasProject },
      { label: 'Save project as…', onSelect: c.saveAs, disabled: !m.hasProject },
      'separator',
      { label: 'Export report (HTML)…', onSelect: () => c.exportReport('html'), disabled: busy },
      { label: 'Export report (PDF)…', onSelect: () => c.exportReport('pdf'), disabled: busy },
      { label: 'Export Touchstone…', onSelect: c.exportTouchstone, disabled: m.running || !m.hasPdnJob },
      { label: 'Export signal integrity report…', onSelect: c.exportSi, disabled: m.running || !m.hasSi },
    ] },
    { label: 'Edit', items: [
      { label: 'Clear selection', shortcut: 'Esc', onSelect: c.clearSelection, disabled: !m.hasSelection },
      { label: 'Clear probes', onSelect: c.clearProbes, disabled: !m.hasProbes },
    ] },
    { label: 'View', items: [
      { label: 'Net classification', radio: true, checked: m.tab === 'classification', onSelect: () => c.tab('classification') },
      { label: 'Board · DC IR drop', radio: true, checked: m.tab === 'board', onSelect: () => c.tab('board') },
      { label: 'PDN impedance', radio: true, checked: m.tab === 'pdn', onSelect: () => c.tab('pdn') },
      { label: 'Signal integrity', radio: true, checked: m.tab === 'si', onSelect: () => c.tab('si') },
      { label: '3D view', radio: true, checked: m.tab === 'view3d', onSelect: () => c.tab('view3d') },
      'separator',
      { label: 'Zoom to fit', shortcut: 'Home', onSelect: () => c.zoom('fit'), disabled: !m.hasProject },
      { label: 'Zoom in', shortcut: '+', onSelect: () => c.zoom('in'), disabled: !m.hasProject },
      { label: 'Zoom out', shortcut: '−', onSelect: () => c.zoom('out'), disabled: !m.hasProject },
      { label: 'Zoom to selection', shortcut: 'Z', onSelect: () => c.zoom('selection'), disabled: !m.hasProject },
      'separator',
      { label: 'Left panel', checked: m.layout.leftOpen, onSelect: () => c.toggle('leftOpen') },
      { label: 'Right panel', checked: m.layout.rightOpen, onSelect: () => c.toggle('rightOpen') },
      { label: 'Dock', checked: m.layout.dockOpen, onSelect: () => c.toggle('dockOpen') },
      { label: 'Focus mode', checked: focus, onSelect: c.focusMode },
    ] },
    { label: 'Analysis', items: [
      { label: 'Set up rails for me…', onSelect: c.setUpRails, disabled: m.running || !m.hasProject },
      { label: 'Power tree…', onSelect: c.powerTree, disabled: !m.hasProject },
      'separator',
      { label: 'Run DC', onSelect: c.runDc, disabled: busy },
      { label: 'Run PDN', onSelect: c.runPdn, disabled: busy },
      { label: 'Run all', onSelect: c.runAll, disabled: busy },
      ...(m.linkState === 'off' ? [] : [{ label: 'Solve live board', onSelect: c.solveLive, disabled: m.running || m.refilling || !(m.linkState === 'linked' || m.linkState === 'other-board') }]),
      'separator',
      { label: 'Set up signal integrity…', onSelect: c.setUpSi, disabled: m.running || !m.hasProject },
      { label: 'Run signal integrity', onSelect: c.runSi, disabled: m.running || !m.hasSi },
      'separator',
      { label: 'Crosstalk and eye diagrams', hint: 'M2' },
      { label: 'S-parameters', hint: 'M2' },
      { label: 'Full-wave fields', hint: 'M2' },
      { label: 'EMI emission estimate', hint: 'M3' },
    ] },
    { label: 'Models', items: [
      { label: 'Model library', hint: 'M2' },
      { label: 'Fetch datasheet values', hint: 'M2' },
      { label: 'IBIS models', hint: 'M2' },
    ] },
    { label: 'Tools', items: [
      { label: 'Select', shortcut: 'S', radio: true, checked: m.tool === 'select', onSelect: () => c.tool('select') },
      { label: 'Probe', shortcut: 'P', radio: true, checked: m.tool === 'probe', onSelect: () => c.tool('probe') },
      { label: 'Measure distance', shortcut: 'M', radio: true, checked: m.tool === 'measure', onSelect: () => c.tool('measure') },
      { label: 'Region for 3D view', shortcut: 'R', radio: true, checked: m.tool === 'region', onSelect: () => c.tool('region') },
      'separator',
      { label: 'Place markers in KiCad', onSelect: c.placeMarkers, disabled: !kicad },
      { label: 'Clear markers in KiCad', onSelect: c.clearMarkers, disabled: !kicad },
      'separator',
      desktop ? { label: 'Install KiCad plugin…', onSelect: installPlugin } : { label: 'Install KiCad plugin…', hint: 'desktop' },
      desktop ? { label: 'Remove KiCad plugin', onSelect: c.removePlugin, disabled: m.plugin?.installed?.length === 0 } : { label: 'Remove KiCad plugin', hint: 'desktop' },
      'separator',
      { label: 'Stackup editor', hint: 'M2' },
      { label: 'A/B compare', hint: 'M3' },
      { label: 'Near-field map', hint: 'M3' },
    ] },
    { label: 'Window', items: [
      { label: 'Reset layout', onSelect: c.resetLayout },
      // I6: also while a run is in progress, which it stops (a hung or very long run has no other way out)
      { label: m.running ? 'Stop run and restart engine' : 'Restart engine', onSelect: () => { void c.restart().catch(() => {}) } },
    ] },
    { label: 'Help', items: [
      { label: 'About CopperEM', onSelect: about },
    ] },
  ]
}
