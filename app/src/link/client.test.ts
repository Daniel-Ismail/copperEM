import { LinkClient, LinkError } from './client'
import { FakeLink } from './fakeLink'

test('connect sends the socket only and returns the typed result', async () => {
  const t = new FakeLink(), c = new LinkClient(t)
  const r = await c.connect('ipc:///tmp/kicad/api.sock')
  expect(t.sent[0]).toMatchObject({ method: 'link.connect', params: { socket: 'ipc:///tmp/kicad/api.sock' } })
  expect(Object.keys(t.sent[0].params)).toEqual(['socket']) // no token parameter exists
  expect(r.kicad_version).toBe('10.0.9')
})

test('link errors carry the link code and message', async () => {
  const t = new FakeLink(), c = new LinkClient(t)
  t.fail('link.select', 2007, 'not connected')
  await expect(c.select({ nets: ['GND'] })).rejects.toMatchObject({ name: 'LinkError', code: 2007, message: 'not connected' })
  await expect(c.select({})).rejects.toBeInstanceOf(LinkError)
})

test('state and selection notifications reach their listeners, which can unsubscribe', async () => {
  const t = new FakeLink(), c = new LinkClient(t)
  const states: string[] = [], items: number[] = []
  const off = c.onState(n => states.push(n.state))
  c.onSelection(n => items.push(n.items.length))
  t.notify('link.state', { state: 'lost', reason: 'x' })
  t.notify('link.selection', { items: [{ kind: 'via', uuid: 'u', net: 'GND', ref: '', layer: '' }] })
  off()
  t.notify('link.state', { state: 'linked' })
  expect(states).toEqual(['lost']); expect(items).toEqual([1])
})

test('a closed link rejects calls and reports the close once', async () => {
  const t = new FakeLink(), c = new LinkClient(t)
  const closes: string[] = []
  c.onClose(r => closes.push(r))
  const p = c.status()
  t.exit('link exited (code 3)')
  await expect(p).rejects.toMatchObject({ code: -1 })
  expect(closes).toEqual(['link exited (code 3)'])
  await expect(c.refill()).rejects.toMatchObject({ code: -1, message: 'link stopped: link exited (code 3)' })
})

test('the typed methods map to the link methods', async () => {
  const t = new FakeLink(), c = new LinkClient(t)
  for (const m of ['link.snapshot', 'link.board_hash', 'link.refill', 'link.netclasses', 'link.stackup', 'link.markers.place', 'link.markers.clear', 'link.clear_selection', 'link.disconnect'])
    if (m !== 'link.disconnect') t.on(m, {})
  await c.snapshot('/tmp/s'); await c.boardHash(); await c.refill(); await c.netclasses(); await c.stackup()
  await c.placeMarkers([{ label: 'CopperEM x', at_mm: [1, 2] }]); await c.clearMarkers(); await c.clearSelection(); await c.disconnect()
  expect(t.sent.map(m => m.method)).toEqual(['link.snapshot', 'link.board_hash', 'link.refill', 'link.netclasses', 'link.stackup', 'link.markers.place', 'link.markers.clear', 'link.clear_selection', 'link.disconnect'])
  expect(t.sent[0].params).toEqual({ dir: '/tmp/s' })
})
