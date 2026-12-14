import { fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { Toolbar } from './Toolbar'

test('Solve live board renders as a toolbar button, disabled while a run is in progress', () => {
  const base = { layout: { leftOpen: true, rightOpen: true, dockOpen: true, dockPx: 150 }, onLayout: () => {}, tool: 'select' as const, onTool: () => {},
    onOpenBoard: () => {}, onZoom: () => {}, onExport: () => {}, onRun: () => {}, running: false, canRun: true, hasBoard: true }
  const onClick = vi.fn()
  const { rerender } = render(<Toolbar {...base} />)
  expect(screen.queryByRole('button', { name: 'Solve live board' })).toBeNull()
  rerender(<Toolbar {...base} solveLive={{ disabled: false, onClick }} />)
  fireEvent.click(screen.getByRole('button', { name: 'Solve live board' }))
  expect(onClick).toHaveBeenCalledTimes(1)
  rerender(<Toolbar {...base} solveLive={{ disabled: true, onClick }} />)
  expect((screen.getByRole('button', { name: 'Solve live board' }) as HTMLButtonElement).disabled).toBe(true)
})
