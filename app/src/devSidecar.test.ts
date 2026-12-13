// @vitest-environment node
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { MARKER, releaseCheck, sidecarPath, targetTriple } from '../scripts/dev-sidecar.mjs'

describe('dev sidecar release check (R53b)', () => {
  it('uses TAURI_ENV_TARGET_TRIPLE when set and the host triple otherwise', () => {
    const host = () => 'x86_64-unknown-linux-gnu'
    expect(targetTriple({ TAURI_ENV_TARGET_TRIPLE: 'x86_64-pc-windows-msvc' }, host)).toBe('x86_64-pc-windows-msvc')
    expect(targetTriple({}, host)).toBe('x86_64-unknown-linux-gnu')
    expect(targetTriple({ TAURI_ENV_TARGET_TRIPLE: '' }, host)).toBe('x86_64-unknown-linux-gnu')
  })

  it('names the binary after the triple, with .exe for windows targets', () => {
    expect(sidecarPath('/b', 'x86_64-pc-windows-msvc')).toBe(join('/b', 'emsolver-x86_64-pc-windows-msvc.exe'))
    expect(sidecarPath('/b', 'aarch64-apple-darwin')).toBe(join('/b', 'emsolver-aarch64-apple-darwin'))
  })

  it('refuses a missing sidecar and the dev shim, accepts a real binary', () => {
    const dir = mkdtempSync(join(tmpdir(), 'sidecar-'))
    const t = 'x86_64-unknown-linux-gnu'
    expect(releaseCheck(dir, t)).toMatch(/missing/)
    writeFileSync(sidecarPath(dir, t), `#!/bin/sh\n# ${MARKER}\n`)
    expect(releaseCheck(dir, t)).toMatch(/dev shim/)
    writeFileSync(sidecarPath(dir, t), Buffer.from([0x7f, 0x45, 0x4c, 0x46, 0, 0]))
    expect(releaseCheck(dir, t)).toBeNull()
  })
})
