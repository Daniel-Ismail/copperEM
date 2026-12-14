import { act, fireEvent, render, screen } from '@testing-library/react'
import { FakeClient } from '../store/fakeClient'
import { createAppStore } from '../store/store'
import { StoreProvider } from '../store/context'
import { NoticeDialog } from './NoticeDialog'

test('a store notice shows in a dialog and closes', () => {
  const store = createAppStore(new FakeClient().asClient(), { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} })
  render(<StoreProvider store={store}><NoticeDialog /></StoreProvider>)
  expect(screen.queryByRole('dialog')).toBeNull()
  act(() => { store.setState({ notice: { title: 'Place markers in KiCad', text: 'User.Comments is off on this board' } }) })
  expect(screen.getByRole('dialog', { name: 'Place markers in KiCad' }).textContent).toContain('User.Comments is off on this board')
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  expect(store.getState().notice).toBeNull()
})
