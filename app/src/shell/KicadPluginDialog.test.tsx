import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { vi } from 'vitest'
import type { KicadPlatform } from '../platform/platform'
import { KicadPluginDialog } from './KicadPluginDialog'

const T1 = '/home/u/.local/share/kicad/10.0/3rdparty/plugins/dev.copperem.kicad'
const T2 = '/home/u/.local/share/kicad/11.0/3rdparty/plugins/dev.copperem.kicad'
const mk = (over: Partial<KicadPlatform> = {}): KicadPlatform => ({
  startLink: async () => { throw new Error('x') }, onHandoff: () => () => {}, snapshotDir: async () => '/s',
  pluginStatus: vi.fn(async () => ({ installed: [T2], targets: [T1, T2] })),
  installPlugin: vi.fn(async () => ({ installed: [T1, T2] })),
  removePlugin: async () => ({ removed: [] }), ...over,
})

test('install dialog lists targets and installs', async () => {
  const k = mk(), changed = vi.fn()
  render(<KicadPluginDialog kicad={k} onClose={() => {}} onChanged={changed} />)
  const dlg = await screen.findByRole('dialog', { name: 'Install KiCad plugin' })
  await screen.findByText(T1)
  expect(screen.getByText(T2)).toBeTruthy()
  expect(screen.getAllByText('installed').length).toBe(1) // only T2
  expect(dlg.textContent).not.toContain('Restart KiCad')
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  await screen.findByText('Restart KiCad, then press Open in CopperEM on the PCB Editor toolbar. In KiCad, Preferences > Plugins > Enable KiCad API must be on.')
  expect(k.installPlugin).toHaveBeenCalledTimes(1)
  expect(changed).toHaveBeenCalled()
})

test('an install error is shown in the dialog', async () => {
  const k = mk({ installPlugin: async () => { throw new Error('permission denied: ' + T1) } })
  render(<KicadPluginDialog kicad={k} onClose={() => {}} />)
  await screen.findByText(T1)
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toContain('permission denied')
  expect(screen.queryByText(/Restart KiCad/)).toBeNull()
})

test('a platform without plugin support shows the reason and Install is disabled', async () => {
  const k = mk({ pluginStatus: async () => { throw new Error('desktop app only') } })
  render(<KicadPluginDialog kicad={k} onClose={() => {}} />)
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('desktop app only'))
  expect((screen.getByRole('button', { name: 'Install' }) as HTMLButtonElement).disabled).toBe(true)
})

test('closing the dialog mid-install refreshes the status', async () => {
  let finish!: () => void
  const k = mk({ installPlugin: vi.fn(() => new Promise<{ installed: string[] }>(res => { finish = () => res({ installed: [T1] }) })) })
  const changed = vi.fn(), closed = vi.fn()
  render(<KicadPluginDialog kicad={k} onClose={closed} onChanged={changed} />)
  await screen.findByText(T1)
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  await screen.findByRole('button', { name: 'Installing…' })
  expect(changed).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  expect(closed).toHaveBeenCalledTimes(1)
  expect(changed).toHaveBeenCalledTimes(1)
  finish()
})

test('a failed install refreshes the status too', async () => {
  const k = mk({ installPlugin: async () => { throw new Error('permission denied') } })
  const changed = vi.fn()
  render(<KicadPluginDialog kicad={k} onClose={() => {}} onChanged={changed} />)
  await screen.findByText(T1)
  fireEvent.click(screen.getByRole('button', { name: 'Install' }))
  await screen.findByRole('alert')
  expect(changed).toHaveBeenCalled()
})
