// `npm run build:launcher`: builds the std-only KiCad launcher (release) and copies it to
// src-tauri/binaries/copperem-kicad-<target triple>[.exe], the same naming as the engine sidecar (Tauri externalBin).
import { spawnSync } from 'node:child_process'
import { copyFileSync, mkdirSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const crate = resolve(here, '..', 'kicad-launcher')
const outDir = resolve(here, '..', 'src-tauri', 'binaries')

const rv = spawnSync('rustc', ['-vV'], { encoding: 'utf8' })
if (rv.error || rv.status !== 0) { console.error('cannot run rustc -vV'); process.exit(1) }
const triple = /^host:\s*(\S+)/m.exec(rv.stdout)?.[1]
if (!triple) { console.error('no host triple in rustc -vV'); process.exit(1) }
const ext = triple.includes('windows') ? '.exe' : ''

const b = spawnSync('cargo', ['build', '--release', '--manifest-path', join(crate, 'Cargo.toml')], { stdio: 'inherit' })
if (b.error || b.status !== 0) process.exit(b.status ?? 1)

mkdirSync(outDir, { recursive: true })
const dest = join(outDir, `copperem-kicad-${triple}${ext}`)
copyFileSync(join(crate, 'target', 'release', `copperem-kicad${ext}`), dest)
console.log(`launcher -> ${dest}`)
