import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, test } from 'vitest'

// vitest runs from the app folder
const read = (p: string) => readFileSync(resolve(process.cwd(), 'src-tauri', p), 'utf8')

test('the main window capability grants no file system or shell access (R45)', () => {
  const cap = JSON.parse(read('capabilities/default.json')) as { permissions: (string | { identifier: string })[] }
  const ids = cap.permissions.map(p => (typeof p === 'string' ? p : p.identifier))
  expect(ids.filter(i => /^(fs|shell):/.test(i))).toEqual([])
  // the three path commands place the live-board snapshot folder (appCacheDir, join, dirname); they read no file
  expect(ids.sort()).toEqual([
    'core:event:allow-listen', 'core:event:allow-unlisten', 'core:path:allow-dirname', 'core:path:allow-join',
    'core:path:allow-resolve-directory', 'dialog:allow-open', 'dialog:allow-save',
  ])
})

test('the fs plugin is not part of the app, and the shell plugin is Rust-only', () => {
  expect(read('Cargo.toml')).not.toMatch(/tauri-plugin-fs/)
  expect(read('src/lib.rs')).not.toMatch(/plugin_fs|allow_watch/)
  const pkg = JSON.parse(readFileSync(resolve(process.cwd(), 'package.json'), 'utf8')) as { dependencies: Record<string, string> }
  expect(Object.keys(pkg.dependencies).filter(d => /plugin-(fs|shell)$/.test(d))).toEqual([])
})

test('every bundle ships THIRD_PARTY_NOTICES as a resource (R53a)', () => {
  const conf = JSON.parse(read('tauri.conf.json')) as { bundle: { resources: Record<string, string> | string[] } }
  const res = conf.bundle.resources
  const list = Array.isArray(res) ? res : Object.keys(res)
  expect(list).toContain('resources/THIRD_PARTY_NOTICES.txt')
  expect(read('resources/THIRD_PARTY_NOTICES.txt').length).toBeGreaterThan(0)
})
