// Dev and test only, never bundled: relays one WebSocket connection to one `emsolver serve` process, and `/link` to one
// `emsolver link` process (the KiCad link).
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { WebSocketServer } from 'ws'

const appDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const defaultPy = process.platform === 'win32'
  ? path.join(appDir, '..', '.venv', 'Scripts', 'python.exe')
  : path.join(appDir, '..', '.venv', 'bin', 'python')
const py = process.env.EMSOLVER_PY || defaultPy
// EMSOLVER_ARGS (a JSON array) replaces the engine's arguments: tests run a portable node fake as `node fake.js`.
const pyArgs = process.env.EMSOLVER_ARGS ? JSON.parse(process.env.EMSOLVER_ARGS) : ['-m', 'emsolver', 'serve']

// EMSOLVER_LINK_ARGS (a JSON array) replaces the link's arguments, as EMSOLVER_ARGS does for the engine.
const linkArgs = process.env.EMSOLVER_LINK_ARGS ? JSON.parse(process.env.EMSOLVER_LINK_ARGS) : ['-m', 'emsolver', 'link']

// The KiCad token never leaves this process except in the link child's environment: not in argv, not in a log line, not
// to the browser. The child gets the bridge's own KICAD_API_SOCKET / KICAD_API_TOKEN as EMSOLVER_KICAD_SOCKET /
// EMSOLVER_KICAD_TOKEN (the only place the link reads them), and every other inherited EMSOLVER_KICAD_* and KICAD_API_*
// variable is removed. The engine child gets none of them.
const KICAD_VAR = /^(EMSOLVER_KICAD_|KICAD_API_)/i
function cleanEnv() {
  return Object.fromEntries(Object.entries(process.env).filter(([k]) => !KICAD_VAR.test(k)))
}
function linkEnv() {
  const env = cleanEnv()
  const socket = process.env.KICAD_API_SOCKET, token = process.env.KICAD_API_TOKEN
  if (socket) env.EMSOLVER_KICAD_SOCKET = socket
  if (socket && token) env.EMSOLVER_KICAD_TOKEN = token
  return env
}
/** Anything the link says passes through here first: the token, if it ever appeared, is masked. */
function scrub(text) {
  const token = process.env.KICAD_API_TOKEN
  return token ? text.split(token).join('***') : text
}

const argv = process.argv.slice(2)
const pi = argv.indexOf('--port')
const port = pi >= 0 ? Number(argv[pi + 1]) : 8765

/** Split a byte stream into lines; chunks may hold part of a line or several lines. */
function lineSplitter(onLine) {
  let buf = ''
  return {
    push(chunk) {
      buf += chunk
      let i
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i)
        buf = buf.slice(i + 1)
        if (line.trim()) onLine(line)
      }
    },
    /** Emit a buffered last line that has no newline. */
    flush() {
      const line = buf
      buf = ''
      if (line.trim()) onLine(line)
    },
  }
}

// Any web page open in the developer's browser can open a WebSocket to 127.0.0.1, and through the engine write files
// (project.save) anywhere. Accept only the local Vite dev server (5173) and the e2e server (5179), extra origins named in
// BRIDGE_ORIGINS (comma separated, exact `scheme://host:port`), and clients that send no Origin (node test clients;
// a browser always sends one).
const ALLOWED = new Set([
  ...['localhost', '127.0.0.1'].flatMap((h) => [5173, 5179].map((p) => `http://${h}:${p}`)),
  ...(process.env.BRIDGE_ORIGINS ?? '').split(',').map((o) => o.trim()).filter(Boolean),
])
function originAllowed(origin) {
  return origin === undefined || ALLOWED.has(origin)
}

const engines = new Set()
const wss = new WebSocketServer({
  host: '127.0.0.1', port,
  verifyClient: ({ origin }, done) => {
    if (originAllowed(origin)) return done(true)
    console.error(`[bridge] refused a connection from origin ${JSON.stringify(origin)}`)
    done(false, 403, 'Forbidden origin')
  },
})
wss.on('listening', () => {
  console.log(`bridge listening on ws://127.0.0.1:${wss.address().port}`)
})

wss.on('connection', (ws, req) => {
  const isLink = new URL(req.url ?? '/', 'http://localhost').pathname === '/link'
  const eng = spawn(py, isLink ? linkArgs : pyArgs, { stdio: ['pipe', 'pipe', 'pipe'], env: isLink ? linkEnv() : cleanEnv() })
  const tag = isLink ? 'link' : 'engine'
  eng.stdout.setEncoding('utf8')
  eng.stderr.setEncoding('utf8')
  eng.stdin.on('error', () => {})
  let exited = false
  engines.add(eng)

  const out = lineSplitter(line => { if (ws.readyState === ws.OPEN) ws.send(isLink ? scrub(line) : line) })
  eng.stdout.on('data', c => out.push(c))
  const err = lineSplitter(line => console.error(`[${tag}] ${isLink ? scrub(line) : line}`))
  eng.stderr.on('data', c => err.push(c))

  eng.on('error', e => {
    exited = true
    if (ws.readyState === ws.OPEN) ws.close(1011, `${tag} failed to start: ${e.message}`.slice(0, 120))
  })
  // 'close' (not 'exit') fires after stdout/stderr are drained, so the engine's last output is not lost.
  eng.on('close', (code, signal) => {
    exited = true
    out.flush()
    err.flush()
    engines.delete(eng)
    if (ws.readyState === ws.OPEN) ws.close(1011, `${tag} exited with code ${code ?? signal}`)
  })

  const inn = lineSplitter(line => { if (!exited) eng.stdin.write(line + '\n') })
  ws.on('message', data => inn.push(data.toString('utf8') + '\n'))
  ws.on('close', () => { if (!exited) eng.kill() })
})

const shutdown = () => { for (const e of engines) e.kill(); for (const c of wss.clients) c.close(); wss.close(); process.exit(0) }
process.on('SIGTERM', shutdown)
process.on('SIGINT', shutdown)
