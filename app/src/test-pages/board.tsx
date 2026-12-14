// Dev harness for the board view (dev server only, not part of the production build): a real store on a real
// engine through the dev bridge. ?project=<abs path> opens a project, ?bridge=<port> (default 8765),
// ?run=dc also runs DC and PDN and shows the Voltage drop overlay, ?view=classification shows the Net classification
// tab and ?view=pdn the PDN impedance tab (which brings its own right column) in place of the board tab. window.__board exposes the store for Playwright.
import { createRoot } from 'react-dom/client'
import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import '../theme/tokens.css'
import { EngineClient } from '../engine/rpc'
import { WebSocketTransport } from '../engine/transport'
import { browserPlatform } from '../platform/platform'
import { StoreProvider } from '../store/context'
import { createAppStore } from '../store/store'
import { LeftPanel } from '../panels/LeftPanel'
import { RightPanel } from '../panels/RightPanel'
import { BoardTab } from '../views/BoardTab'
import { ClassificationView } from '../views/ClassificationView'
import { PdnView } from '../views/PdnView'

const q = new URLSearchParams(location.search)
const view = q.get('view')
const client = new EngineClient(new WebSocketTransport(`ws://127.0.0.1:${q.get('bridge') ?? '8765'}`))
const store = createAppStore(client, browserPlatform)
const h = { store, ready: false, error: '' }
;(window as unknown as { __board: typeof h }).__board = h

createRoot(document.getElementById('root')!).render(
  <StoreProvider store={store}>
    <div style={{ position: 'absolute', inset: 0, display: 'flex', background: 'var(--bg)' }}>
      <div style={{ flex: '0 0 280px', minHeight: 0 }}><LeftPanel /></div>
      <div style={{ flex: '1 1 auto', minWidth: 0, position: 'relative' }}>{view === 'classification' ? <ClassificationView /> : view === 'pdn' ? <PdnView /> : <BoardTab />}</div>
      {view !== 'pdn' && <div style={{ flex: '0 0 300px', minWidth: 0, minHeight: 0 }}><RightPanel /></div>}
    </div>
  </StoreProvider>,
)

void (async () => {
  try {
    const project = q.get('project')
    if (project) await store.getState().openProject(project)
    if (q.get('run') === 'dc') {
      await store.getState().runAll()
      store.getState().setView({ overlay: 'drop' })
    }
  } catch (e) {
    h.error = e instanceof Error ? e.message : String(e)
  }
  h.ready = true
})()
