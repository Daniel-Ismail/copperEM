import { readFileSync } from 'node:fs'
import { fireEvent, render, screen } from '@testing-library/react'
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
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 5px minmax(96px, min(96px, 40%))')
  rerender(<Shell {...props} layout={{ ...open, dockOpen: false }} />)
  expect(centre.style.gridTemplateRows).toBe('26px minmax(0px, 1fr) 0px 26px')
})
test('global stylesheet pins the page', () => {
  const css = readFileSync('src/theme/tokens.css', 'utf8')
  expect(css).toMatch(/html,\s*body,\s*#root\s*\{[^}]*overflow:\s*hidden/)
})
test('tab labels are the mockup labels; the 3D view tab replaces the disabled 3D fields placeholder', () => {
  const onChange = vi.fn()
  render(<Tabs active="board" onChange={onChange} railNet="VDD" />)
  for (const t of ['Net classification', 'Board · DC IR drop', 'PDN impedance', '3D view']) expect(screen.getByRole('tab', { name: new RegExp(t) })).toBeTruthy()
  expect(screen.queryByRole('tab', { name: /3D fields/ })).toBeNull()
  const v3 = screen.getByRole('tab', { name: /3D view/ })
  expect(v3.getAttribute('aria-disabled')).toBeNull()
  expect(v3.textContent).toContain('VDD') // with the rail net, as Board and PDN
  fireEvent.click(v3)
  expect(onChange).toHaveBeenCalledWith('view3d')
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
test('Tabs shows the rail net only when given', () => {
  const { rerender } = render(<Tabs active="board" onChange={() => {}} />)
  expect(screen.queryByText('+0V85_CORE')).toBeNull()
  rerender(<Tabs active="board" onChange={() => {}} railNet="+0V85_CORE" />)
  expect(screen.getAllByText('+0V85_CORE')).toHaveLength(3) // Board, PDN and 3D view
})

// ---- Task 16 ---------------------------------------------------------------------------------------------------------

test('the splitter clamps the stored dockPx to the rendered cap, 40 % of the centre', () => {
  const onLayout = vi.fn()
  const { container } = render(<Shell {...props} layout={open} onLayout={onLayout} />)
  const centre = container.querySelector('[data-region="centre"]') as HTMLElement
  Object.defineProperty(centre, 'clientHeight', { configurable: true, value: 600 })
  const sep = screen.getByRole('separator')
  sep.setPointerCapture = () => {}
  fireEvent.pointerDown(sep, { clientY: 500, pointerId: 1 })
  fireEvent.pointerMove(sep, { clientY: -100000, pointerId: 1 })
  expect(onLayout).toHaveBeenLastCalledWith({ ...open, dockPx: 240 })
})

test('dragging down from an oversized dockPx starts at the rendered height: no dead zone', () => {
  const onLayout = vi.fn()
  const { container } = render(<Shell {...props} layout={{ ...open, dockPx: 5000 }} onLayout={onLayout} />)
  Object.defineProperty(container.querySelector('[data-region="centre"]'), 'clientHeight', { configurable: true, value: 600 })
  const sep = screen.getByRole('separator')
  sep.setPointerCapture = () => {}
  fireEvent.pointerDown(sep, { clientY: 500, pointerId: 1 })
  fireEvent.pointerMove(sep, { clientY: 520, pointerId: 1 })
  expect(onLayout).toHaveBeenLastCalledWith({ ...open, dockPx: 220 })
})

test('closed panels are inert', () => {
  const { container, rerender } = render(<Shell {...props} layout={open} />)
  const left = container.querySelector('[data-region="left"]') as HTMLElement
  const right = container.querySelector('[data-region="right"]') as HTMLElement
  expect(left.hasAttribute('inert')).toBe(false); expect(right.hasAttribute('inert')).toBe(false)
  rerender(<Shell {...props} layout={{ ...open, leftOpen: false, rightOpen: false }} />)
  expect(left.hasAttribute('inert')).toBe(true); expect(right.hasAttribute('inert')).toBe(true)
})
