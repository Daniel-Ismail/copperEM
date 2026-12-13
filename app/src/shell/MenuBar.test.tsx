import { fireEvent, render, screen, within } from '@testing-library/react'
import { MenuBar, type Menu } from './MenuBar'

function menus(onSelect = vi.fn()): Menu[] {
  return [
    { label: 'File', items: [{ label: 'Open project…', onSelect }, 'separator', { label: 'Export report (PDF)…', onSelect, disabled: true }] },
    { label: 'Tools', items: [
      { label: 'Select', shortcut: 'S', checked: true, onSelect },
      'separator',
      { label: 'Stackup editor', hint: 'M2' },
      { label: 'Near-field map', hint: 'M3' },
    ] },
  ]
}

test('a menu item with no M1 feature behind it is disabled with its milestone hint', () => {
  const onSelect = vi.fn()
  render(<MenuBar menus={menus(onSelect)} />)
  fireEvent.click(screen.getByRole('menuitem', { name: 'Tools' }))
  const menu = screen.getByRole('menu', { name: 'Tools' })
  const stackup = within(menu).getByRole('menuitem', { name: /Stackup editor/ })
  expect(stackup.getAttribute('aria-disabled')).toBe('true')
  expect(within(stackup).getByText('M2')).toBeTruthy()
  expect(within(menu).getByRole('menuitem', { name: /Near-field map/ }).textContent).toContain('M3')
  fireEvent.click(stackup)
  expect(onSelect).not.toHaveBeenCalled()
  expect(screen.getByRole('menu', { name: 'Tools' })).toBeTruthy() // a disabled item keeps the menu open
})

test('an enabled item runs and closes the menu; a checked item says so', () => {
  const onSelect = vi.fn()
  render(<MenuBar menus={menus(onSelect)} />)
  fireEvent.click(screen.getByRole('menuitem', { name: 'Tools' }))
  const select = screen.getByRole('menuitemcheckbox', { name: /Select/ })
  expect(select.getAttribute('aria-checked')).toBe('true')
  expect(within(select).getByText('S')).toBeTruthy()
  fireEvent.click(select)
  expect(onSelect).toHaveBeenCalledTimes(1)
  expect(screen.queryByRole('menu')).toBeNull()
})

test('a disabled M1 item has no hint and does nothing', () => {
  const onSelect = vi.fn()
  render(<MenuBar menus={menus(onSelect)} />)
  fireEvent.click(screen.getByRole('menuitem', { name: 'File' }))
  const pdf = screen.getByRole('menuitem', { name: 'Export report (PDF)…' })
  expect(pdf.getAttribute('aria-disabled')).toBe('true')
  fireEvent.click(pdf)
  expect(onSelect).not.toHaveBeenCalled()
})

test('Esc closes, hovering another title switches while open, clicking outside closes', () => {
  render(<><MenuBar menus={menus()} /><div data-testid="outside" /></>)
  const file = screen.getByRole('menuitem', { name: 'File' })
  fireEvent.mouseEnter(screen.getByRole('menuitem', { name: 'Tools' }))
  expect(screen.queryByRole('menu')).toBeNull() // hover alone opens nothing
  fireEvent.click(file)
  expect(file.getAttribute('aria-expanded')).toBe('true')
  fireEvent.mouseEnter(screen.getByRole('menuitem', { name: 'Tools' }))
  expect(screen.getByRole('menu', { name: 'Tools' })).toBeTruthy()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('menu')).toBeNull()
  fireEvent.click(file)
  fireEvent.pointerDown(screen.getByTestId('outside'))
  expect(screen.queryByRole('menu')).toBeNull()
})

test('the menu bar never wraps', () => {
  render(<MenuBar menus={menus()} caption="demo.kicad_pcb · 4 layers" />)
  const bar = screen.getByRole('menubar')
  expect(bar.style.whiteSpace).toBe('nowrap')
  expect(bar.hasAttribute('data-nowrap')).toBe(true)
  expect(screen.getByText('demo.kicad_pcb · 4 layers')).toBeTruthy()
})

test('the menu bar carries the CopperEM brand: the 16 px mark (C trace only) and "Copper" + "EM"', () => {
  render(<MenuBar menus={menus()} />)
  const bar = screen.getByRole('menubar')
  expect(within(bar).getByText('Copper')).toBeTruthy()
  expect(within(bar).getByText('EM')).toBeTruthy()
  expect(within(bar).queryByText('EM Solver')).toBeNull()
  const mark = bar.querySelector('svg[viewBox="0 0 64 64"]')!
  expect(mark.getAttribute('width')).toBe('16')
  expect(mark.querySelectorAll('path')).toHaveLength(1)
})
