import type { EngineClient } from '../engine/rpc'
import type { Platform } from '../platform/platform'
import type { AppState, AppStore, Layout, Tab, Tool } from '../store/store'
import type { Menu } from './MenuBar'
import type { ZoomKind } from './Toolbar'

export const DEFAULT_LAYOUT: Layout = { leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 }

/** Every toolbar and menu action, on the store. Failures are already in the solver log, so they are not rethrown. */
export function makeCommands(store: AppStore, platform: Platform, createClient: () => Promise<EngineClient>) {
  const st = () => store.getState()
  const quiet = (p: Promise<unknown>) => p.then(() => {}, () => {})
  const layout = (patch: Partial<Layout>) => st().setLayout({ ...st().layout, ...patch })
  return {
    openProject: () => quiet((async () => { const p = await platform.openFileDialog('project'); if (p) await st().openProject(p) })()),
    openBoard: () => quiet((async () => { const p = await platform.openFileDialog('board'); if (p) await st().openBoard(p) })()),
    save: () => quiet(st().saveProject()),
    saveAs: () => quiet((async () => { const p = await platform.saveFileDialog('project'); if (p) await st().saveProject(p) })()),
    exportReport: (kind: 'html' | 'pdf') => quiet(st().exportReport(kind)),
    runDc: () => quiet(st().runDc()),
    runPdn: () => quiet(st().runPdn()),
    runAll: () => quiet(st().runAll()),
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
    /** Status bar Restart (R36): a new engine, the project re-opened with every unsaved edit kept, then its version. */
    async restart() {
      let client: EngineClient
      try { client = await createClient() } catch (e) {
        st().logLine('error', `engine restart failed: ${e instanceof Error ? e.message : String(e)}`)
        throw e
      }
      await st().restartEngine(client)
      await st().fetchEngineVersion()
    },
  }
}
export type Commands = ReturnType<typeof makeCommands>

/** What the menus depend on, picked from the store. */
export function menuState(s: AppState) {
  return {
    hasProject: s.project !== null,
    canRun: !!s.project?.rails[s.activeRail]?.net,
    running: s.running !== null,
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
export function buildMenus(m: MenuState, c: Commands, about: () => void): Menu[] {
  const busy = m.running || !m.canRun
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
    ] },
    { label: 'Edit', items: [
      { label: 'Clear selection', shortcut: 'Esc', onSelect: c.clearSelection, disabled: !m.hasSelection },
      { label: 'Clear probes', onSelect: c.clearProbes, disabled: !m.hasProbes },
    ] },
    { label: 'View', items: [
      { label: 'Net classification', radio: true, checked: m.tab === 'classification', onSelect: () => c.tab('classification') },
      { label: 'Board · DC IR drop', radio: true, checked: m.tab === 'board', onSelect: () => c.tab('board') },
      { label: 'PDN impedance', radio: true, checked: m.tab === 'pdn', onSelect: () => c.tab('pdn') },
      { label: '3D fields', hint: 'M3' },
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
      { label: 'Run DC', onSelect: c.runDc, disabled: busy },
      { label: 'Run PDN', onSelect: c.runPdn, disabled: busy },
      { label: 'Run all', onSelect: c.runAll, disabled: busy },
      'separator',
      { label: 'SI and crosstalk', hint: 'M2' },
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
      'separator',
      { label: 'Stackup editor', hint: 'M2' },
      { label: 'A/B compare', hint: 'M3' },
      { label: 'Near-field map', hint: 'M3' },
    ] },
    { label: 'Window', items: [
      { label: 'Reset layout', onSelect: c.resetLayout },
      { label: 'Restart engine', onSelect: () => { void c.restart().catch(() => {}) }, disabled: m.running },
    ] },
    { label: 'Help', items: [
      { label: 'About EM Solver', onSelect: about },
    ] },
  ]
}
