// Browser / dev entry (R36): the engine through the WebSocket dev bridge (`?bridge=` URL or port, default
// ws://127.0.0.1:8765), paths through the in-app dialog, `?project=<abs path>` opened on start. Under Tauri (Task 17) the
// engine is the sidecar process owned by the Rust shell and the platform is native; App only sees `createClient` and `platform`.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { invoke } from '@tauri-apps/api/core'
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
import { TauriTransport, attachEngineLog } from './engine/tauriTransport'
import { browserPlatform, tauriPlatform } from './platform/platform'
import type { AppStore } from './store/store'

const q = new URLSearchParams(location.search)
const b = q.get('bridge')
const bridge = !b ? 'ws://127.0.0.1:8765' : /^\d+$/.test(b) ? `ws://127.0.0.1:${b}` : b
const project = q.get('project')

const tauri = '__TAURI_INTERNALS__' in window

/** The Rust shell spawns the engine at start-up; every client after the first restarts it (old process killed, new one spawned). */
let firstTauriClient = true
async function createTauriClient() {
  const transport = await TauriTransport.create() // listening before the engine is (re)started
  try {
    if (!firstTauriClient) await invoke('engine_restart')
    firstTauriClient = false
  } catch (e) {
    transport.close()
    throw e instanceof Error ? e : new Error(String(e))
  }
  return new EngineClient(transport)
}

const createClient = tauri ? createTauriClient : async () => new EngineClient(new WebSocketTransport(bridge))
const platform = tauri ? tauriPlatform : browserPlatform

function onReady(store: AppStore) {
  if (import.meta.env.DEV) (window as unknown as { __emsolver: { store: AppStore } }).__emsolver = { store } // Playwright
  // Engine stderr goes to the solver log for the life of the app (the store outlives every engine client).
  if (tauri) attachEngineLog((level, text) => store.getState().logLine(level, text)).catch(() => { /* no event system: no log */ })
  if (project) store.getState().openProject(project).catch(() => { /* logged in the solver log */ })
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><App createClient={createClient} platform={platform} onReady={onReady} /></StrictMode>,
)
