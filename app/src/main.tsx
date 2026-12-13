// Browser / dev entry (R36): the engine through the WebSocket dev bridge (`?bridge=` URL or port, default
// ws://127.0.0.1:8765), paths through the in-app dialog, `?project=<abs path>` opened on start. Under Tauri (Task 17) the
// engine is the sidecar process owned by the Rust shell and the platform is native; App only sees `createClient` and `platform`.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import '@fontsource/space-grotesk/500.css'
import '@fontsource/space-grotesk/700.css'
import './theme/tokens.css'
import App from './App'
import { EngineClient } from './engine/rpc'
import { WebSocketTransport } from './engine/transport'
import { TauriTransport, createLogRelay } from './engine/tauriTransport'
import { browserPlatform, tauriPlatform } from './platform/platform'
import type { AppStore } from './store/store'

const q = new URLSearchParams(location.search)
const b = q.get('bridge')
const bridge = !b ? 'ws://127.0.0.1:8765' : /^\d+$/.test(b) ? `ws://127.0.0.1:${b}` : b
const project = q.get('project')

const tauri = '__TAURI_INTERNALS__' in window

/**
 * The Rust shell starts no engine by itself (R48): the first client starts it (`engine_start`) once its listeners are
 * attached, every later one replaces it (`engine_restart`). A spawn failure rejects with `Engine could not start: …`, which
 * the app shows in the status bar and the solver log. The engine's stderr is held by the relay until the store exists.
 */
const engineLog = createLogRelay()
let engineStarted = false
async function createTauriClient() {
  const transport = await TauriTransport.start(engineStarted ? 'engine_restart' : 'engine_start', { onLog: engineLog.push })
  engineStarted = true
  return new EngineClient(transport, engineLog.pushLog)
}

const createClient = tauri ? createTauriClient : async () => new EngineClient(new WebSocketTransport(bridge), engineLog.pushLog)
const platform = tauri ? tauriPlatform : browserPlatform

function onReady(store: AppStore) {
  if (import.meta.env.DEV) (window as unknown as { __emsolver: { store: AppStore } }).__emsolver = { store } // Playwright
  // Engine stderr and the clients' own warnings go to the solver log for the life of the app (the store outlives every client).
  engineLog.attach((level, text) => store.getState().logLine(level, text))
  if (project) store.getState().openProject(project).catch(() => { /* logged in the solver log */ })
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><App createClient={createClient} platform={platform} onReady={onReady} /></StrictMode>,
)
