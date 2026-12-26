// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { ALLOWED, ENGINE_LINE, missingTexts, parseCrate, renderNotices, spdxAllowed, violations } from '../scripts/notices.mjs'

describe('licence gate (R53a)', () => {
  it('allows the permissive list and rejects everything else', () => {
    for (const l of ['MIT', 'Apache-2.0', 'BSD-2-Clause', 'BSD-3-Clause', 'ISC', 'Zlib', 'Unicode-3.0', 'BSL-1.0', 'CC0-1.0', 'OFL-1.1']) expect(spdxAllowed(l)).toBe(true)
    for (const l of ['GPL-3.0', 'LGPL-2.1-or-later', 'MPL-2.0', 'AGPL-3.0-only', 'UNLICENSED', '', 'SEE LICENSE IN x']) expect(spdxAllowed(l)).toBe(false)
  })

  it('evaluates OR, AND, WITH and parentheses', () => {
    expect(spdxAllowed('MIT OR GPL-3.0')).toBe(true)
    expect(spdxAllowed('(MIT OR Apache-2.0) AND ISC')).toBe(true)
    expect(spdxAllowed('MIT AND GPL-3.0')).toBe(false)
    expect(spdxAllowed('Apache-2.0 WITH LLVM-exception')).toBe(true)
    expect(spdxAllowed('GPL-2.0 WITH Classpath-exception-2.0')).toBe(false)
    expect(spdxAllowed('MIT/Apache-2.0')).toBe(true) // the old crates.io separator
  })

  it('reports each violation with the package', () => {
    expect(violations([{ name: 'a', version: '1', license: 'MIT' }, { name: 'b', version: '2', license: 'GPL-3.0' }]))
      .toEqual(['b@2: GPL-3.0'])
    expect(ALLOWED).toContain('OFL-1.1')
  })

  it('renders each distinct licence text once, with the packages it covers', () => {
    const t = (text: string) => [{ file: 'LICENSE', text }]
    const out = renderNotices([
      { eco: 'npm', name: 'a', version: '1.0.0', license: 'MIT', texts: t('MIT text X') },
      { eco: 'crate', name: 'b', version: '2.0.0', license: 'MIT', texts: t('MIT text X') },
      { eco: 'python', name: 'c', version: '3.0', license: 'BSD-3-Clause', texts: t('BSD text Y') },
    ])
    expect(out).toContain('THIRD-PARTY NOTICES')
    expect(out).toContain('_openems-sources.tar') // openEMS is GPL-3.0: the notices say where its source is
    expect(out.match(/MIT text X/g)).toHaveLength(1)
    expect(out).toMatch(/a 1\.0\.0, b 2\.0\.0/)
    expect(out).toContain('BSD text Y')
    expect(out).not.toContain('LGPL LIBRARIES')
    expect(out).not.toContain(ENGINE_LINE)
  })

  it('tells how to replace an LGPL library and names the engine it was written for', () => {
    const out = renderNotices([{ eco: 'native', name: 'GEOS', version: '3.14.1', license: 'LGPL-2.1-only', texts: [], in_package: 'shapely',
      url: 'https://libgeos.org', replaceable: '_internal/shapely.libs' }], 'abc123')
    expect(out).toContain('GEOS 3.14.1  engine/_internal/shapely.libs/')
    expect(out).toContain('_lgpl-sources.tar.gz')
    expect(out).toContain(`\n${ENGINE_LINE}abc123\n`)
  })

  it('refuses a component without a licence text, unless its package carries it', () => {
    const e = { version: '1', texts: [] }
    expect(missingTexts([{ ...e, name: 'bare' }, { ...e, name: 'geos', in_package: 'shapely' }, { ...e, name: 'ok', texts: [{}] }])).toEqual(['bare 1'])
  })

  it("reads cargo tree lines and leaves out the app's own crate on every OS", () => {
    expect(parseCrate('serde v1.0.2|MIT OR Apache-2.0 (*)', 'app')).toEqual({ name: 'serde', version: '1.0.2', license: 'MIT OR Apache-2.0' })
    expect(parseCrate('serde_derive v1.0.2 (proc-macro)|MIT', 'app')).toEqual({ name: 'serde_derive', version: '1.0.2', license: 'MIT' })
    expect(parseCrate('app v0.1.0 (/home/u/app)|', 'app')).toBeNull()
    expect(parseCrate('app v0.1.0 (D:\\a\\app)|', 'app')).toBeNull()
    expect(parseCrate('', 'app')).toBeNull()
  })
})
