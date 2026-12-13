import { readFileSync } from 'node:fs'
import { fireEvent, render, screen } from '@testing-library/react'
import { Shell, type Layout } from './Shell'
import { Tabs } from './Tabs'
import App from '../App'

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
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 5px minmax(96px, min(96px, 40%))')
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
test('an oversized dockPx is capped to 40% so the board row keeps the larger share', () => {
  const { container } = render(<Shell {...props} layout={{ ...open, dockPx: 5000 }} />)
  const centre = container.querySelector('[data-region="centre"]') as HTMLElement
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 5px minmax(96px, min(5000px, 40%))')
})
test('dragging the splitter far up is clamped', () => {
  const onLayout = vi.fn()
  render(<Shell {...props} layout={open} onLayout={onLayout} />)
  const sep = screen.getByRole('separator')
  sep.setPointerCapture = () => {}
  fireEvent.pointerDown(sep, { clientY: 500, pointerId: 1 })
  fireEvent.pointerMove(sep, { clientY: -100000, pointerId: 1 })
  expect(onLayout).toHaveBeenLastCalledWith({ ...open, dockPx: 4000 })
})
test('the default app shell makes no board, engine or KiCad link claims', () => {
  render(<App />)
  expect(screen.getByText('No engine')).toBeTruthy()
  expect(screen.getByText('KiCad link: off')).toBeTruthy()
  expect(screen.getAllByText('No board loaded').length).toBeGreaterThan(0)
  expect(document.body.textContent).not.toMatch(/IPC linked|Ready|demo_board|rev B|\+0V85|GND|PWR/)
})
test('Tabs shows the rail net only when given', () => {
  const { rerender } = render(<Tabs active="board" onChange={() => {}} />)
  expect(screen.queryByText('+0V85_CORE')).toBeNull()
  rerender(<Tabs active="board" onChange={() => {}} railNet="+0V85_CORE" />)
  expect(screen.getAllByText('+0V85_CORE')).toHaveLength(2)
})
