import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { vi } from 'vitest'
import { StoreProvider } from '../store/context'
import { FakeClient } from '../store/fakeClient'
import { createAppStore } from '../store/store'
import type { Platform } from '../platform/platform'
import { Caps } from './KicadCaps'

const platform: Platform = { openFileDialog: async () => null, saveFileDialog: async () => null, watchFile: async () => () => {}, printReport: async () => {} }
const cap = (ref: string, over: object = {}) => ({ ref, dist_mm: 7.5, loop_h: 1.4e-9, mount_h: 0.9e-9, planes_h: 0.5e-9, dominant: 'via count', error: null, why_not: 'no room', ...over })
const move = { id: 'CAP-1', kind: 'move', ref: 'C31', text: 'Move C31 to (69.2, 14.0) mm on F.Cu, with 4 new vias beside its pads', layers: ['F.Cu'], at_mm: [69.2, 14], dist_mm: [6.6, 2.8],
  mount_h: [0.6e-9, 0.39e-9], before_ohm: 0.24, after_ohm: 0.232, others: [{ ref: 'U5', before_ohm: 0.1, after_ohm: 0.12 }], vias: [], copper: [] }
function show(result: object, state: object = {}) {
  const store = createAppStore(new FakeClient().asClient(), platform), showCap = vi.fn(async () => {})
  store.setState({ capTarget: () => 'p1', showCap, capRun: { forJob: 'p1', busy: false, result: { load: 'U1', worst_ohm: 0.24, target_ohm: 0.0085, caps: [], fixes: [], together: null, ...result } }, ...state } as any)
  render(<StoreProvider store={store}><Caps busy={false} linked /></StoreProvider>)
  return { box: screen.queryByRole('region', { name: 'Capacitor help' }), showCap }
}

test('a suggestion says what is solved, whom it harms, and that the target is still missed; a click shows it', () => {
  const { box, showCap } = show({ fixes: [move], caps: [cap('C31', { why_not: null }), cap('C10')] })
  expect(box!.textContent).toContain('240 mΩ → 232 mΩ · 6.6 → 2.8 mm · mounting 600 pH → 390 pH')
  expect(box!.textContent).toContain('Worse for U5: 100 mΩ → 120 mΩ')
  expect(box!.textContent).toContain('not enough to meet the target')
  fireEvent.click(within(box!).getByRole('button', { name: /Move C31/ }))
  expect(showCap).toHaveBeenCalledWith('CAP-1')
})

test('without a suggestion every capacitor still says why', () => {
  const { box } = show({ caps: [cap('C56', { mount_h: null, planes_h: null, dominant: null, error: 'not locally connected: no via to In5.Cu within 10 mm of C56.2' }), cap('C48'), cap('C10', { why_not: 'stays' })] })
  expect(box!.textContent).toContain('No change to these capacitors gets closer to the target')
  expect(box!.textContent).toContain('no via to In5.Cu within 10 mm of C56.2')
  expect(box!.textContent).toContain('mounting 900 pH, planes 500 pH: few vias')
  expect(box!.textContent).toContain('close to the supply or to another part')
})

test('advice for an earlier run is not shown, and there is none without a current result', () => {
  const { box } = show({ fixes: [move] }, { capTarget: () => 'p2' })
  expect(box!.textContent).not.toContain('Move C31')
  expect((within(box!).getByRole('button', { name: 'Check capacitors' }) as HTMLButtonElement).disabled).toBe(false)
  cleanup()
  expect(show({}, { capTarget: () => undefined }).box).toBeNull()
})
