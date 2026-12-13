// Dev and test only, never bundled: relays one WebSocket connection to one `emsolver serve` process.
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

wss.on('connection', ws => {
  const eng = spawn(py, pyArgs, { stdio: ['pipe', 'pipe', 'pipe'] })
  eng.stdout.setEncoding('utf8')
  eng.stderr.setEncoding('utf8')
  eng.stdin.on('error', () => {})
  let exited = false
  engines.add(eng)

  const out = lineSplitter(line => { if (ws.readyState === ws.OPEN) ws.send(line) })
  eng.stdout.on('data', c => out.push(c))
  const err = lineSplitter(line => console.error(`[engine] ${line}`))
  eng.stderr.on('data', c => err.push(c))

  eng.on('error', e => {
    exited = true
    if (ws.readyState === ws.OPEN) ws.close(1011, `engine failed to start: ${e.message}`.slice(0, 120))
  })
  // 'close' (not 'exit') fires after stdout/stderr are drained, so the engine's last output is not lost.
  eng.on('close', (code, signal) => {
    exited = true
    out.flush()
    err.flush()
    engines.delete(eng)
    if (ws.readyState === ws.OPEN) ws.close(1011, `engine exited with code ${code ?? signal}`)
  })

  const inn = lineSplitter(line => { if (!exited) eng.stdin.write(line + '\n') })
  ws.on('message', data => inn.push(data.toString('utf8') + '\n'))
  ws.on('close', () => { if (!exited) eng.kill() })
})

const shutdown = () => { for (const e of engines) e.kill(); for (const c of wss.clients) c.close(); wss.close(); process.exit(0) }
process.on('SIGTERM', shutdown)
process.on('SIGINT', shutdown)
