// @vitest-environment node
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { ENGINE_LINE } from '../scripts/notices.mjs'
import { MARKER, constraintPins, constraintsHash, manifestPath, openemsBuildId, openemsCheck, releaseCheck, sidecarPath, sourceHash, targetTriple, treeHash } from '../scripts/dev-sidecar.mjs'

describe('dev sidecar release check (R53b)', () => {
  it('uses TAURI_ENV_TARGET_TRIPLE when set and the host triple otherwise', () => {
    const host = () => 'x86_64-unknown-linux-gnu'
    expect(targetTriple({ TAURI_ENV_TARGET_TRIPLE: 'x86_64-pc-windows-msvc' }, host)).toBe('x86_64-pc-windows-msvc')
    expect(targetTriple({}, host)).toBe('x86_64-unknown-linux-gnu')
    expect(targetTriple({ TAURI_ENV_TARGET_TRIPLE: '' }, host)).toBe('x86_64-unknown-linux-gnu')
  })

  it('finds the engine in its folder, with .exe for windows targets', () => {
    expect(sidecarPath('/b', 'x86_64-pc-windows-msvc')).toBe(join('/b', 'engine', 'emsolver.exe'))
    expect(sidecarPath('/b', 'aarch64-apple-darwin')).toBe(join('/b', 'engine', 'emsolver'))
  })

  // The same fixture and digests as engine/tests/test_packaging.py: the two implementations must agree.
  const SRC_SHA = '8d0af646a178ede48f801a92e2032614c02b2b11686261f8a7b7eb78629e1085'
  const CONSTRAINTS_SHA = '52067b38f485e99270078a6abc810ac9b4b064db1b7b0d5e25d59b74b02a5ef9'
  const T = 'x86_64-unknown-linux-gnu'

  function repo() {
    const root = mkdtempSync(join(tmpdir(), 'repo-'))
    mkdirSync(join(root, 'engine', 'src', 'pkg', 'sub'), { recursive: true })
    mkdirSync(join(root, 'engine', 'src', 'pkg', '__pycache__'))
    mkdirSync(join(root, 'engine', 'packaging'), { recursive: true })
    writeFileSync(join(root, 'engine', 'src', 'pkg', 'a.py'), 'a = 1\n')
    writeFileSync(join(root, 'engine', 'src', 'pkg', 'sub', 'b.py'), 'b = 2\n')
    writeFileSync(join(root, 'engine', 'src', 'pkg', '__pycache__', 'a.pyc'), 'junk')
    writeFileSync(join(root, 'engine', 'packaging', 'sidecar-constraints.txt'), 'numpy==1.0\n')
    const dir = join(root, 'binaries')
    mkdirSync(join(dir, 'engine', '_internal'), { recursive: true })
    mkdirSync(join(root, 'resources'))
    writeFileSync(join(dir, 'engine', '_internal', 'lib.so'), 'lib')
    return { root, dir }
  }
  const ELF = Buffer.from([0x7f, 0x45, 0x4c, 0x46, 0, 0])
  const writeNotices = (dir: string, hash: string) => writeFileSync(join(dir, '..', 'resources', 'THIRD_PARTY_NOTICES.txt'), `NOTICES\n\n${ENGINE_LINE}${hash}\n`)
  const writeManifest = (dir: string, root: string, patch: Record<string, unknown> = {}) => {
    writeNotices(dir, treeHash(join(dir, 'engine')))
    writeFileSync(manifestPath(dir), JSON.stringify({
      triple: T,
      source_sha256: sourceHash(root),
      constraints_sha256: constraintsHash(root),
      tree_sha256: treeHash(join(dir, 'engine')),
      dependencies: { numpy: '1.0' },
      ...patch,
    }))
  }

  it('hashes the tree exactly like build_sidecar.py', () => {
    const { root } = repo()
    expect(sourceHash(root)).toBe(SRC_SHA)
    expect(constraintsHash(root)).toBe(CONSTRAINTS_SHA)
  })

  it('hashes the frozen folder exactly like build_sidecar.py', () => {
    const { dir } = repo()
    expect(treeHash(join(dir, 'engine'))).toBe('b43d6c55fd47d27d04d9e0e633dc962aef438e6f8cd92da185be938567221eef')
  })

  it('refuses installers without openEMS, with one for another system or an outdated one, or without its licences', () => {
    const { root, dir } = repo()
    const scripts = join(root, 'tools', 'openems', 'bundle')
    mkdirSync(scripts, { recursive: true })
    for (const f of ['sources.sh', 'build.sh', 'static.patch', 'utf8.manifest']) writeFileSync(join(scripts, f), f)
    expect(openemsCheck(dir, T, root)).toMatch(/openEMS is missing/)
    const place = join(dir, 'openems')
    mkdirSync(place)
    writeFileSync(join(place, 'openEMS'), ELF)
    for (const f of ['COPYING.txt', 'COPYING.LESSER.txt', 'LICENSES.txt', 'README.txt']) {
      expect(openemsCheck(dir, T, root)).toContain(f)
      writeFileSync(join(place, f), 'text')
    }
    writeFileSync(join(place, 'BUILD.txt'), `${openemsBuildId(root)}\n`)
    expect(openemsCheck(dir, T, root)).toBeNull()
    writeFileSync(join(place, 'openEMS.exe'), ELF)
    expect(openemsCheck(dir, 'x86_64-pc-windows-msvc', root)).toMatch(/not a program for/)
    writeFileSync(join(scripts, 'build.sh'), 'changed')
    expect(openemsCheck(dir, T, root)).toMatch(/built by other scripts/)
  })

  it('refuses a missing sidecar and the dev shim', () => {
    const { root, dir } = repo()
    expect(releaseCheck(dir, T, root)).toMatch(/missing/)
    writeFileSync(sidecarPath(dir, T), `#!/bin/sh\n# ${MARKER}\n`)
    expect(releaseCheck(dir, T, root)).toMatch(/dev shim/)
  })

  it('refuses a real binary without a manifest', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    expect(releaseCheck(dir, T, root)).toMatch(/manifest.*missing/)
  })

  it('accepts a binary whose manifest matches the tree', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root)
    expect(releaseCheck(dir, T, root)).toBeNull()
  })

  it('refuses a stale engine source, stale constraints and an unreadable manifest', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root)
    writeFileSync(join(root, 'engine', 'src', 'pkg', 'a.py'), 'a = 2\n')
    expect(releaseCheck(dir, T, root)).toMatch(/engine source changed/)
    writeFileSync(join(root, 'engine', 'src', 'pkg', 'a.py'), 'a = 1\n')
    expect(releaseCheck(dir, T, root)).toBeNull()
    writeFileSync(join(root, 'engine', 'packaging', 'sidecar-constraints.txt'), 'numpy==2.0\n')
    expect(releaseCheck(dir, T, root)).toMatch(/sidecar constraints.*changed/)
    writeFileSync(manifestPath(dir), '{not json')
    expect(releaseCheck(dir, T, root)).toMatch(/manifest.*unreadable/)
  })

  it('refuses an engine folder that is not the one the manifest describes', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root)
    writeFileSync(join(dir, 'engine', '_internal', 'lib.so'), 'another')
    expect(releaseCheck(dir, T, root)).toMatch(/does not match/)
    writeManifest(dir, root, { tree_sha256: '' })
    expect(releaseCheck(dir, T, root)).toMatch(/tree_sha256/)
  })

  it('refuses an engine built for another target', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root, { triple: 'x86_64-pc-windows-msvc' })
    expect(releaseCheck(dir, T, root)).toMatch(/built for x86_64-pc-windows-msvc/)
  })

  it('refuses notices written for another engine', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root)
    writeNotices(dir, '0'.repeat(64))
    expect(releaseCheck(dir, T, root)).toMatch(/THIRD_PARTY_NOTICES.*not written for this engine/)
  })

  it('refuses installed dependencies that differ from the pins, or a pinned package that is missing', () => {
    const { root, dir } = repo()
    writeFileSync(sidecarPath(dir, T), ELF)
    writeManifest(dir, root, { dependencies: { numpy: '1.1' } })
    expect(releaseCheck(dir, T, root)).toMatch(/numpy.*1\.1.*1\.0/)
    writeManifest(dir, root, { dependencies: {} })
    expect(releaseCheck(dir, T, root)).toMatch(/numpy.*not installed/)
    writeManifest(dir, root, { dependencies: undefined })
    expect(releaseCheck(dir, T, root)).toMatch(/dependencies/)
    // extra packages (pip, wheel, ...) are not pinned and are fine; names compare normalised
    writeManifest(dir, root, { dependencies: { NumPy: '1.0', pip: '99' } })
    expect(releaseCheck(dir, T, root)).toBeNull()
  })

  it('reads the pins, applying win32-only markers to windows targets only', () => {
    const text = '# c\nnumpy==1.0\nPyWin32_Ctypes==0.2.3; sys_platform == "win32"\n\n'
    expect(constraintPins(text, false)).toEqual({ numpy: '1.0' })
    expect(constraintPins(text, true)).toEqual({ numpy: '1.0', 'pywin32-ctypes': '0.2.3' })
  })
})
