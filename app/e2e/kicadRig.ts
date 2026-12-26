import type { Page } from '@playwright/test'
import { execFile, spawn, type ChildProcess } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

// Real KiCad 10.0.9 for the kicad*.spec.ts files, through kicadHelper.py (rig only, never product code).
const APP = fileURLToPath(new URL('..', import.meta.url))
const PY = process.env.EMSOLVER_PY
  || path.join(APP, '..', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const HELPER = fileURLToPath(new URL('./kicadHelper.py', import.meta.url))

export interface Rig { socket: string; display: string; board: string }
export interface KicadItem { uuid: string; kind: string; ref?: string }

/** One kicadHelper.py subcommand; its JSON answer. */
export async function helper<T>(...args: string[]): Promise<T> {
  const { stdout } = await promisify(execFile)(PY, [HELPER, ...args], { timeout: 60_000 })
  return JSON.parse(stdout) as T
}

/** Starts the rig on `board` (its folder mounted at its own path, so KiCad's board path is the app's) and waits for its API. */
export function startRig(board: string): Promise<{ proc: ChildProcess; rig: Rig }> {
  return new Promise((resolve, reject) => {
    const proc = spawn(PY, [HELPER, 'rig', board], { stdio: ['pipe', 'pipe', 'inherit'] })
    let buf = ''
    const fail = (why: string) => { proc.kill(); reject(new Error(why)) }
    const timer = setTimeout(() => fail('the KiCad rig was not ready within 300 s'), 300_000)
    proc.on('exit', (code) => { clearTimeout(timer); reject(new Error(`the KiCad rig exited (${code}) before it was ready`)) })
    proc.stdout!.setEncoding('utf8')
    proc.stdout!.on('data', (chunk: string) => {
      buf += chunk
      const nl = buf.indexOf('\n')
      if (nl < 0) return
      clearTimeout(timer)
      try { resolve({ proc, rig: JSON.parse(buf.slice(0, nl)) as Rig }) } catch (e) { fail(`the KiCad rig said ${buf.slice(0, nl)}`) }
    })
  })
}

/** Closes the rig's stdin (it stops KiCad and exits), or kills it after 90 s. */
export function stopRig(proc: ChildProcess): Promise<void> {
  return new Promise((resolve) => {
    if (proc.exitCode !== null) return resolve()
    const t = setTimeout(() => { proc.kill('SIGTERM'); resolve() }, 90_000)
    proc.on('exit', () => { clearTimeout(t); resolve() })
    proc.stdin!.end()
  })
}

/** The app's store state, read in the page (DEV builds expose it as `window.__emsolver`). */
export function state<T>(page: Page, read: (s: any) => T): Promise<T> {
  return page.evaluate(`(${read.toString()})(window.__emsolver.store.getState())`) as Promise<T>
}
