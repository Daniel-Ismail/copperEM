import { act, fireEvent, render, screen } from '@testing-library/react'
import { PathDialog } from './PathDialog'
import { askPath, browserPlatform } from './platform'

let prompt: ReturnType<typeof vi.fn>
beforeEach(() => {
  prompt = vi.fn(() => '/never/used')
  vi.stubGlobal('prompt', prompt)
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

test('askPath shows an in-app dialog; Enter answers with the trimmed path', async () => {
  render(<PathDialog />)
  expect(screen.queryByRole('dialog')).toBeNull()
  let answer: Promise<string | null> = Promise.resolve(null)
  act(() => { answer = askPath('Save report as (absolute path, .html)', '/tmp/r.html') })
  const dialog = screen.getByRole('dialog', { name: 'Save report as (absolute path, .html)' })
  const input = screen.getByRole('textbox', { name: 'Path' }) as HTMLInputElement
  expect(input.value).toBe('/tmp/r.html')
  expect(document.activeElement).toBe(input)
  fireEvent.change(input, { target: { value: '  /home/d/report.html ' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  await expect(answer).resolves.toBe('/home/d/report.html')
  expect(dialog.isConnected).toBe(false)
  expect(prompt).not.toHaveBeenCalled()
})

test('Esc and Cancel answer null; OK answers the path', async () => {
  render(<PathDialog />)
  let a: Promise<string | null> = Promise.resolve('x')
  act(() => { a = askPath('Path of the board file') })
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Path' }), { key: 'Escape' })
  await expect(a).resolves.toBeNull()

  act(() => { a = askPath('Path of the board file') })
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await expect(a).resolves.toBeNull()

  act(() => { a = askPath('Path of the board file') })
  const ok = screen.getByRole('button', { name: 'OK' }) as HTMLButtonElement
  expect(ok.disabled).toBe(true) // nothing typed yet
  fireEvent.change(screen.getByRole('textbox', { name: 'Path' }), { target: { value: '/b/board.kicad_pcb' } })
  expect(ok.disabled).toBe(false)
  fireEvent.click(ok)
  await expect(a).resolves.toBe('/b/board.kicad_pcb')
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a second request replaces an open one, which answers null', async () => {
  render(<PathDialog />)
  let first: Promise<string | null> = Promise.resolve('x')
  let second: Promise<string | null> = Promise.resolve(null)
  act(() => { first = askPath('First') })
  act(() => { second = askPath('Second', '/s') })
  await expect(first).resolves.toBeNull()
  expect(screen.getByRole('dialog', { name: 'Second' })).toBeTruthy()
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Path' }), { key: 'Enter' })
  await expect(second).resolves.toBe('/s')
})

test('browserPlatform dialogs use the in-app dialog, never window.prompt; open project is prefilled from ?project=', async () => {
  window.history.replaceState(null, '', '/?project=%2Fp%2Fdemo.project.toml')
  render(<PathDialog />)
  let open: Promise<string | null> = Promise.resolve(null)
  act(() => { open = browserPlatform.openFileDialog('project') })
  expect((screen.getByRole('textbox', { name: 'Path' }) as HTMLInputElement).value).toBe('/p/demo.project.toml')
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Path' }), { key: 'Enter' })
  await expect(open).resolves.toBe('/p/demo.project.toml')

  let save: Promise<string | null> = Promise.resolve('x')
  act(() => { save = browserPlatform.saveFileDialog('report-html') })
  expect(screen.getByRole('dialog', { name: /Save report as/ })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await expect(save).resolves.toBeNull()
  expect(prompt).not.toHaveBeenCalled()
})
