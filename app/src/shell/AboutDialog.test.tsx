import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import type { Platform } from '../platform/platform'
import { AboutDialog } from './AboutDialog'
import { buildMenus, makeCommands, menuState } from './commands'

const platform: Platform = {
  openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {},
}

test('About says CopperEM and shows the 64 px mark with the wordmark', () => {
  const store = createAppStore(new FakeClient().asClient(), platform)
  render(<StoreProvider store={store}><AboutDialog onClose={() => {}} /></StoreProvider>)
  const dlg = screen.getByRole('dialog', { name: 'About CopperEM' })
  expect(within(dlg).getByText('About CopperEM')).toBeTruthy()
  const mark = dlg.querySelector('svg[viewBox="0 0 64 64"]')!
  expect(mark.getAttribute('width')).toBe('64')
  expect(mark.querySelectorAll('path')).toHaveLength(3)
  expect(within(dlg).getByText('Copper')).toBeTruthy()
  expect(within(dlg).getByText('EM')).toBeTruthy()
})

test('the Help menu entry is "About CopperEM"', () => {
  const store = createAppStore(new FakeClient().asClient(), platform)
  const about = vi.fn()
  const menus = buildMenus(menuState(store.getState()), makeCommands(store, platform, async () => new FakeClient().asClient()), about)
  const help = menus.find((m) => m.label === 'Help')!
  expect(help.items).toEqual([expect.objectContaining({ label: 'About CopperEM' })])
})

test('About shows the third-party notices from the platform on demand', async () => {
  const store = createAppStore(new FakeClient().asClient(), platform)
  const load = vi.fn(async () => 'numpy 2.5.5 (BSD-3-Clause)\nLicense text')
  render(<StoreProvider store={store}><AboutDialog onClose={() => {}} loadNotices={load} /></StoreProvider>)
  expect(load).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Third-party notices' }))
  const box = await screen.findByRole('region', { name: 'Third-party notices' })
  expect(box.textContent).toContain('numpy 2.5.5 (BSD-3-Clause)')
  expect(load).toHaveBeenCalledTimes(1)
})

test('About says so when the notices cannot be read, and has no button without a loader', async () => {
  const store = createAppStore(new FakeClient().asClient(), platform)
  const { unmount } = render(<StoreProvider store={store}><AboutDialog onClose={() => {}} loadNotices={async () => { throw new Error('missing') }} /></StoreProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Third-party notices' }))
  expect((await screen.findByRole('alert')).textContent).toContain('missing')
  unmount()
  render(<StoreProvider store={store}><AboutDialog onClose={() => {}} /></StoreProvider>)
  expect(screen.queryByRole('button', { name: 'Third-party notices' })).toBeNull()
})

test('about dialog shows link state', () => {
  const store = createAppStore(new FakeClient().asClient(), platform)
  const { rerender } = render(<StoreProvider store={store}><AboutDialog onClose={() => {}} /></StoreProvider>)
  const dlg = screen.getByRole('dialog', { name: 'About CopperEM' })
  expect(within(dlg).getByText('KiCad link').nextSibling!.textContent).toBe('off')
  act(() => { store.setState({ link: { state: 'linked', kicadVersion: '10.0.9', board: { name: 'demo.kicad_pcb', path: '/p/demo.kicad_pcb' }, unsupported: [] } }) })
  rerender(<StoreProvider store={store}><AboutDialog onClose={() => {}} /></StoreProvider>)
  expect(within(dlg).getByText('KiCad link').nextSibling!.textContent).toBe('KiCad 10.0.9 · demo.kicad_pcb')
})
