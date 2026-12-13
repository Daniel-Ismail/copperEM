import { readFileSync } from 'node:fs'
import { render, screen } from '@testing-library/react'
import { Shell, type Layout } from './Shell'
import { Tabs } from './Tabs'

const open: Layout = { leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 }
const props = {
  menu: <div />, toolbar: <div />, left: <div />, right: <div />, center: <div />, dock: <div />, status: <div />,
  onLayout: () => {},
}

test('collapsing the left panel gives its width to the centre', () => {
  const { container, rerender } = render(<Shell {...props} layout={open} />)
  const main = container.querySelector('[data-region="main"]') as HTMLElement
  expect(main.style.gridTemplateColumns).toBe('264px minmax(0px, 1fr) 300px')
  rerender(<Shell {...props} layout={{ ...open, leftOpen: false }} />)
  expect(main.style.gridTemplateColumns).toBe('0px minmax(0px, 1fr) 300px')
})
test('shell rows are menu 24, toolbar 30, main, status 22', () => {
  const { container } = render(<Shell {...props} layout={open} />)
  const root = container.querySelector('[data-region="shell"]') as HTMLElement
  expect(root.style.gridTemplateRows).toBe('24px 30px minmax(0px, 1fr) 22px')
})
test('dock height follows dockPx, minimum 96 open, 26 collapsed', () => {
  const { container, rerender } = render(<Shell {...props} layout={{ ...open, dockPx: 50 }} />)
  const centre = container.querySelector('[data-region="centre"]') as HTMLElement
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 5px 96px')
  rerender(<Shell {...props} layout={{ ...open, dockOpen: false }} />)
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 0px 26px')
})
test('global stylesheet pins the page', () => {
  const css = readFileSync('src/theme/tokens.css', 'utf8')
  expect(css).toMatch(/html,\s*body,\s*#root\s*\{[^}]*overflow:\s*hidden/)
})
test('tab labels are the mockup labels', () => {
  render(<Tabs active="board" onChange={() => {}} />)
  for (const t of ['Net classification', 'Board · DC IR drop', 'PDN impedance', '3D fields · M3']) expect(screen.getByRole('tab', { name: new RegExp(t) })).toBeTruthy()
  expect(screen.getByRole('tab', { name: /3D fields/ }).getAttribute('aria-disabled')).toBe('true')
})
