// @vitest-environment node
// The dev bridge's /link: the KiCad token reaches the link child in its environment only (EMSOLVER_KICAD_TOKEN), never
// in argv, never in a line sent to the browser, and no other inherited KiCad variable reaches it.
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { createServer } from 'node:net'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'
import WebSocket from 'ws'

const appDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')
const TOKEN = 'tok-SECRET-0123456789'

// A stand-in for `emsolver link`: reports what it received (env names and values of the KiCad variables, argv) as a
// link.state notification, so the test can see exactly what crossed the process boundary.
const FAKE = `
const sha = (s) => require('node:crypto').createHash('sha256').update(s).digest('hex')
const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => /^(EMSOLVER_KICAD_|KICAD_API_)/i.test(k)).map(([k, v]) => [k, /TOKEN/.test(k) ? 'sha256:' + sha(v) : v]))
process.stdout.write(JSON.stringify({ jsonrpc: '2.0', method: 'link.state', params: { state: 'off', reason: JSON.stringify({ env, argv: process.argv.slice(2) }) } }) + '\\n')
process.stdin.resume()
`

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const s = createServer()
    s.listen(0, '127.0.0.1', () => { const { port } = s.address() as { port: number }; s.close(() => resolve(port)) })
    s.on('error', reject)
  })
}

let bridge: ChildProcess | undefined
afterEach(() => { bridge?.kill(); bridge = undefined })

async function start(env: Record<string, string>) {
  const dir = mkdtempSync(path.join(tmpdir(), 'bridge-link-'))
  const script = path.join(dir, 'fake-link.js')
  writeFileSync(script, FAKE)
  const port = await freePort()
  const base = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^(EMSOLVER_KICAD_|KICAD_API_)/i.test(k)))
  const proc = spawn(process.execPath, [path.join(appDir, 'dev', 'bridge.mjs'), '--port', String(port)], {
    cwd: appDir, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...base, EMSOLVER_PY: process.execPath, EMSOLVER_LINK_ARGS: JSON.stringify([script, '--flag']), ...env },
  })
  bridge = proc
  let logs = ''
  proc.stderr!.on('data', d => { logs += d })
  await new Promise<void>((resolve, reject) => {
    proc.stdout!.on('data', d => { if (/bridge listening/.test(String(d))) resolve() })
    proc.on('exit', c => reject(new Error(`bridge exited early: ${c}`)))
  })
  const ws = new WebSocket(`ws://127.0.0.1:${port}/link`)
  const first = await new Promise<string>((resolve, reject) => { ws.on('message', d => resolve(String(d))); ws.on('error', reject) })
  ws.close()
  await new Promise(r => setTimeout(r, 100))
  return { first, report: JSON.parse(JSON.parse(first).params.reason) as { env: Record<string, string>; argv: string[] }, logs: () => logs }
}

test('/link gives the child the bridge socket and token as EMSOLVER_KICAD_* and strips every other KiCad variable', async () => {
  const r = await start({
    KICAD_API_SOCKET: 'ipc:///tmp/kicad/api.sock', KICAD_API_TOKEN: TOKEN,
    EMSOLVER_KICAD_SOCKET: 'ipc:///evil', EMSOLVER_KICAD_TOKEN: 'inherited', EMSOLVER_KICAD_EXTRA: 'x', KICAD_API_OTHER: 'y',
  })
  expect(r.report.env).toEqual({ EMSOLVER_KICAD_SOCKET: 'ipc:///tmp/kicad/api.sock', EMSOLVER_KICAD_TOKEN: `sha256:${createHash('sha256').update(TOKEN).digest('hex')}` })
  expect(r.report.argv).toEqual(['--flag']) // the token is not on the command line
})

test('the token never reaches the browser side or the bridge log, even if the link echoes it', async () => {
  const r = await start({ KICAD_API_SOCKET: 'ipc:///tmp/kicad/api.sock', KICAD_API_TOKEN: TOKEN })
  // a link that echoed the token would be masked on the way to the browser, and nothing is logged with it
  expect(r.first).not.toContain(TOKEN)
  expect(r.logs()).not.toContain(TOKEN)
})

test('without a bridge socket the child gets no token', async () => {
  const r = await start({ KICAD_API_TOKEN: TOKEN })
  expect(r.report.env).toEqual({})
  expect(r.first).not.toContain(TOKEN)
})

test('the bridge masks a token a link line carries', async () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bridge-link-'))
  const script = path.join(dir, 'echo-link.js')
  writeFileSync(script, `process.stdout.write(JSON.stringify({ jsonrpc: '2.0', method: 'link.state', params: { state: 'lost', reason: 'oops ' + process.env.EMSOLVER_KICAD_TOKEN } }) + '\\n'); process.stderr.write('err ' + process.env.EMSOLVER_KICAD_TOKEN + '\\n'); process.stdin.resume()`)
  const port = await freePort()
  const proc = spawn(process.execPath, [path.join(appDir, 'dev', 'bridge.mjs'), '--port', String(port)], {
    cwd: appDir, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, EMSOLVER_PY: process.execPath, EMSOLVER_LINK_ARGS: JSON.stringify([script]), KICAD_API_SOCKET: 'ipc:///s', KICAD_API_TOKEN: TOKEN },
  })
  bridge = proc
  let logs = ''
  proc.stderr!.on('data', d => { logs += d })
  await new Promise<void>(resolve => proc.stdout!.on('data', d => { if (/bridge listening/.test(String(d))) resolve() }))
  const ws = new WebSocket(`ws://127.0.0.1:${port}/link`)
  const first = await new Promise<string>((resolve, reject) => { ws.on('message', d => resolve(String(d))); ws.on('error', reject) })
  // The stderr line reaches the bridge log on its own schedule, and closing the socket kills the link, which can lose a
  // line it has not flushed yet (Windows pipes): wait for the line, masked or not, before closing.
  const t0 = Date.now()
  while (!logs.includes('[link] err ') && Date.now() - t0 < 10_000) await new Promise(r => setTimeout(r, 20))
  ws.close()
  expect(first).toContain('oops ***'); expect(first).not.toContain(TOKEN)
  expect(logs).toContain('err ***'); expect(logs).not.toContain(TOKEN)
})
