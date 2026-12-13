// Browser / dev entry (R36): the engine through the WebSocket dev bridge (`?bridge=` URL or port, default
// ws://127.0.0.1:8765), paths through the in-app dialog, `?project=<abs path>` opened on start. Task 17 adds the Tauri
// branch (sidecar client and Tauri platform) here; App only sees `createClient` and `platform`.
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
import { browserPlatform } from './platform/platform'
import type { AppStore } from './store/store'

const q = new URLSearchParams(location.search)
const b = q.get('bridge')
const bridge = !b ? 'ws://127.0.0.1:8765' : /^\d+$/.test(b) ? `ws://127.0.0.1:${b}` : b
const project = q.get('project')

const createClient = async () => new EngineClient(new WebSocketTransport(bridge))

function onReady(store: AppStore) {
  if (import.meta.env.DEV) (window as unknown as { __emsolver: { store: AppStore } }).__emsolver = { store } // Playwright
  if (project) store.getState().openProject(project).catch(() => { /* logged in the solver log */ })
}

createRoot(document.getElementById('root')!).render(
  <StrictMode><App createClient={createClient} platform={browserPlatform} onReady={onReady} /></StrictMode>,
)
