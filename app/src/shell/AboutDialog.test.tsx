import { render, screen, within } from '@testing-library/react'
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
