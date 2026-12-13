import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { render } from '@testing-library/react'
import { BRAND, Logo, MARK_PATHS } from './Logo'

const OUTER = 'M53.21 10.79 A30 30 0 1 0 53.21 53.21'
const MIDDLE = 'M48.97 15.03 A24 24 0 1 0 48.97 48.97'
const TRACE = 'M44.02 19.98 A17 17 0 1 0 44.02 44.02'

test('the mark at 64 px: the two field arcs and the C trace, exactly as specified', () => {
  const { container } = render(<Logo size={64} />)
  const svg = container.querySelector('svg')!
  expect(svg.getAttribute('viewBox')).toBe('0 0 64 64')
  expect(svg.getAttribute('width')).toBe('64')
  const paths = [...svg.querySelectorAll('path')]
  expect(paths.map((p) => p.getAttribute('d'))).toEqual([OUTER, MIDDLE, TRACE])
  expect(paths.map((p) => p.getAttribute('stroke-width'))).toEqual(['1.75', '1.75', '7'])
  expect(paths.map((p) => p.getAttribute('stroke-opacity'))).toEqual(['0.35', '0.65', null])
  for (const p of paths) {
    expect(p.getAttribute('fill')).toBe('none')
    expect(p.getAttribute('stroke-linecap')).toBe('round')
    expect(p.getAttribute('stroke')).toBe('#D08A4A')
  }
  expect(MARK_PATHS.trace).toBe(TRACE)
})

test('at 16 px only the C trace is drawn', () => {
  const { container } = render(<Logo size={16} />)
  const paths = [...container.querySelectorAll('path')]
  expect(paths.map((p) => p.getAttribute('d'))).toEqual([TRACE])
})

test('on a light background the mark is the darker copper', () => {
  const { container } = render(<Logo size={64} tone="light" />)
  for (const p of container.querySelectorAll('path')) expect(p.getAttribute('stroke')).toBe('#A35A22')
})

test('wordmark: "Copper" 500 in the primary text colour, "EM" 700 in copper, Space Grotesk', () => {
  const { container, getByText } = render(<Logo size={64} wordmark />)
  const copper = getByText('Copper'), em = getByText('EM')
  expect(copper.style.fontWeight).toBe('500')
  expect(copper.style.color).toBe('var(--text)')
  expect(em.style.fontWeight).toBe('700')
  expect(em.style.color).toBe('rgb(208, 138, 74)') // #D08A4A
  const word = copper.parentElement!
  expect(word.style.fontFamily).toContain('Space Grotesk')
  expect(word.style.letterSpacing).toBe('-0.5px')
  expect(container.textContent).toBe(BRAND)
  expect(BRAND).toBe('CopperEM')
})

test('the menu-size wordmark has no negative letter-spacing', () => {
  const { getByText } = render(<Logo size={16} wordmark />)
  expect(getByText('Copper').parentElement!.style.letterSpacing).toBe('')
})

test('index.html: the document title is CopperEM and the favicon is the bundled mark', () => {
  const html = readFileSync(join(__dirname, '../../index.html'), 'utf8')
  expect(html).toMatch(/<title>CopperEM<\/title>/)
  expect(html).toMatch(/<link rel="icon" type="image\/svg\+xml" href="\/copperem\.svg" \/>/)
  expect(html).not.toMatch(/fonts\.googleapis|fonts\.gstatic/)
  const svg = readFileSync(join(__dirname, '../../public/copperem.svg'), 'utf8')
  for (const d of [OUTER, MIDDLE, TRACE]) expect(svg).toContain(`d="${d}"`)
})
