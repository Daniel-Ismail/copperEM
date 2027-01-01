import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { EngineClient } from './engine/rpc'
import type { Platform } from './platform/platform'
import { PathDialog } from './platform/PathDialog'
import { createAppStore, liveCaption, type AppStore, type Tab } from './store/store'
import { StoreProvider, useApp, useAppStore } from './store/context'
import { Shell } from './shell/Shell'
import { MenuBar } from './shell/MenuBar'
import { Toolbar } from './shell/Toolbar'
import { Tabs } from './shell/Tabs'
import { StatusBar } from './shell/StatusBar'
import { StaleBanner } from './shell/StaleBanner'
import { AboutDialog } from './shell/AboutDialog'
import { UnsavedDialog } from './shell/UnsavedDialog'
import { PowerTreeDialog } from './panels/PowerTreeDialog'
import { RailSetupDialog } from './panels/RailSetupDialog'
import { SiPanel } from './panels/SiPanel'
import { SiSetupDialog } from './panels/SiSetupDialog'
import { NoticeDialog } from './shell/NoticeDialog'
import { KicadPanel } from './shell/KicadPanel'
import { KicadPluginDialog } from './shell/KicadPluginDialog'
import { buildMenus, makeCommands, menuState } from './shell/commands'
import { LeftPanel } from './panels/LeftPanel'
import { RightPanel } from './panels/RightPanel'
import { BoardTab } from './views/BoardTab'
import { ClassificationView } from './views/ClassificationView'
import { PdnSide, PdnView } from './views/PdnView'
import { Dock } from './dock/Dock'
import { View3dSide } from './view3d/Layers3D'

// The 3D view (three.js) is loaded when its tab is first shown: the main bundle stays small.
const View3dTab = lazy(() => import('./view3d/Scene3D'))

export interface AppProps {
  /** A new engine client: once at start, again for every Restart (R36). Browser: WebSocket bridge; Tauri (Task 17): sidecar. */
  createClient: () => Promise<EngineClient>
  platform: Platform
  /** Called once with the store when the first client exists (the browser entry opens `?project=` here). */
  onReady?: (store: AppStore) => void
}

const basename = (p: string) => p.split(/[\\/]/).pop() ?? p

/** The application window: one store, created once the first engine client exists, around the docked workbench. */
export default function App({ createClient, platform, onReady }: AppProps) {
  const [store, setStore] = useState<AppStore | null>(null)
  const [error, setError] = useState<string | null>(null)
  const started = useRef(false)
  useEffect(() => {
    if (started.current) return // StrictMode runs effects twice in development: still one client and one store
    started.current = true
    createClient().then((client) => {
      const s = createAppStore(client, platform)
      setStore(s)
      void s.getState().fetchEngineVersion()
      onReady?.(s)
    }, (e: unknown) => {
      // The engine could not start (R48): still show the workbench, with `Engine stopped` and Restart in the status bar and
      // the reason in the solver log, rather than a dead page.
      const reason = e instanceof Error ? e.message : String(e)
      try {
        const s = createAppStore(EngineClient.stopped(reason), platform)
        s.getState().logLine('error', reason)
        setStore(s)
        onReady?.(s)
      } catch (e2) { setError(`${reason} (${e2 instanceof Error ? e2.message : String(e2)})`) }
    })
    // createClient, platform and onReady are fixed for the lifetime of the app
  }, [])
  return (
    <>
      {store
        ? <StoreProvider store={store}><Workbench createClient={createClient} platform={platform} /></StoreProvider>
        : <Starting error={error} />}
      <PathDialog />
      <UnsavedDialog />
    </>
  )
}

function Starting({ error }: { error: string | null }) {
  return (
    <div role="status" style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg)', color: error ? 'var(--fail-text)' : 'var(--muted)' }}>
      {error ? `The engine could not be started: ${error}` : 'Starting engine…'}
    </div>
  )
}

function Workbench({ createClient, platform }: { createClient: () => Promise<EngineClient>; platform: Platform }) {
  const store = useAppStore()
  const cmds = useMemo(() => makeCommands(store, platform, createClient), [store, platform, createClient])
  const m = useApp(useShallow(menuState))
  const [about, setAbout] = useState(false)
  const [pluginDialog, setPluginDialog] = useState(false)
  const menus = useMemo(() => buildMenus(m, cmds, () => setAbout(true), () => setPluginDialog(true)), [m, cmds])
  useEffect(() => { void store.getState().refreshPlugin() }, [store, platform])
  // I7: closing the window with unsaved changes asks Save / Discard / Cancel (desktop) or the browser's leave-page question
  useEffect(() => platform.guardClose?.({
    dirty: () => store.getState().project?.dirty === true,
    subscribe: (cb) => store.subscribe((s, prev) => { if (s.project?.dirty !== prev.project?.dirty) cb() }),
    confirm: cmds.confirmClose,
  }), [store, platform, cmds])
  // The question before unsaved changes would be lost, for a hand-off from KiCad that opens another board
  useEffect(() => { store.getState().setCloseGuard(cmds.confirmClose); return () => store.getState().setCloseGuard(null) }, [store, cmds])
  // KiCad's "Open in CopperEM" button: the platform attaches its listener first, then takes a hand-off that came earlier.
  useEffect(() => platform.kicad?.onHandoff((socket) => { store.getState().setKicadPanel(true); void store.getState().handoff(socket) }), [store, platform])
  const { panel, setup, tree } = useApp(useShallow((s) => ({ panel: s.kicadPanel, setup: s.railSetupOpen, tree: s.treeOpen })))
  const sized = useRef(false) // the window opens as the workbench: nothing to size until the small window was asked for
  useEffect(() => {
    if (!panel && !sized.current) return
    sized.current = true
    platform.windowMode?.(panel ? (tree ? 'tree' : setup ? 'setup' : 'panel') : 'full').catch((e: unknown) => store.getState().logLine('warn', `window size not set: ${String(e)}`))
  }, [store, platform, panel, setup, tree])
  const { railNet, board, project, hasPdn, hasBoard, linkState, crossProbe } = useApp(useShallow((s) => ({
    railNet: s.project?.rails[s.activeRail]?.net || undefined,
    board: s.project ? `${liveCaption(s.project)} · ${s.project.board.layers.length} layers` : 'No board loaded',
    project: !s.project ? 'No board loaded' : `${s.project.path ? basename(s.project.path) : 'No project file'}${s.project.dirty ? ' · unsaved changes' : ''}`,
    hasPdn: s.pdn.result !== undefined,
    hasBoard: !!s.project?.board.board_id,
    linkState: s.link.state,
    crossProbe: s.crossProbe,
  })))
  if (panel) return <><KicadPanel onRestart={cmds.restart} /><NoticeDialog /><RailSetupDialog /><PowerTreeDialog /></>
  return (
    <>
      <Shell layout={m.layout} onLayout={(l) => store.getState().setLayout(l)}
        menu={<MenuBar menus={menus} caption={board} onOpen={(l) => { if (l === 'Tools') void store.getState().refreshPlugin() }} />}
        toolbar={(
          <Toolbar layout={m.layout} onLayout={(l) => store.getState().setLayout(l)} tool={m.tool} onTool={cmds.tool}
            onOpenBoard={cmds.openBoard} onZoom={cmds.zoom} onExport={() => (m.tab === 'si' ? cmds.exportSi() : cmds.exportReport('html'))} onRun={m.tab === 'si' ? cmds.runSi : cmds.runAll} runs={m.tab === 'si' ? 'si' : 'power'}
            running={m.running} canRun={m.tab === 'si' ? m.hasSi : m.canRun} hasBoard={m.hasProject} caption={project}
            solveLive={linkState === 'off' ? undefined : { disabled: m.running || m.refilling || !(linkState === 'linked' || linkState === 'other-board'), onClick: cmds.solveLive }}
            crossProbe={linkState === 'linked' || linkState === 'other-board' ? { on: crossProbe, onChange: (on) => store.getState().setCrossProbe(on) } : undefined} />
        )}
        left={<LeftPanel />}
        rightWidth={setup && hasBoard ? 'clamp(440px, 34vw, 560px)' : undefined}
        right={setup && hasBoard ? <RailSetupDialog docked /> : m.tab === 'pdn' && hasPdn ? <PdnSide /> : m.tab === 'view3d' ? <View3dSide /> : m.tab === 'si' ? <SiPanel /> : <RightPanel />}
        tabs={<Tabs active={m.tab} onChange={cmds.tab} railNet={railNet} />}
        center={<Centre tab={m.tab} />}
        dock={<Dock />}
        status={<StatusBar onRestart={cmds.restart} />} />
      <NoticeDialog />
      <PowerTreeDialog />
      <SiSetupDialog />
      {pluginDialog && platform.kicad && <KicadPluginDialog kicad={platform.kicad} onClose={() => setPluginDialog(false)} onChanged={() => { void store.getState().refreshPlugin() }} />}
      {about && <AboutDialog onClose={() => setAbout(false)} loadNotices={platform.thirdPartyNotices} />}
    </>
  )
}

/**
 * The centre: the stale banner over the active view. The board tab stays mounted (hidden) on the other tabs so its WebGL
 * meshes and camera survive a tab switch; the other views mount when shown.
 */
function Centre({ tab }: { tab: Tab }) {
  const board = tab === 'board' || tab === 'si' // the Signal integrity tab is the same board, coloured by its own result
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <StaleBanner />
      <div style={{ position: 'relative', flex: '1 1 auto', minHeight: 0 }}>
        <div inert={!board} aria-hidden={board ? undefined : true} style={{ position: 'absolute', inset: 0, visibility: board ? 'visible' : 'hidden' }}>
          <BoardTab />
        </div>
        {tab === 'classification' && <ClassificationView />}
        {tab === 'pdn' && <PdnView side={false} />}
        {tab === 'view3d' && (
          <Suspense fallback={<div role="status" style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#001023', color: 'var(--muted)' }}>Loading the 3D view…</div>}>
            <View3dTab />
          </Suspense>
        )}
      </div>
    </div>
  )
}
