import { createFrameLoop, FLASH_FRAME_MS, flashLevel } from './frame'

/** A manual clock: animation frames and timers run only when the test says so. */
function clock() {
  let now = 0, id = 0
  const frames = new Map<number, (t: number) => void>()
  const timers = new Map<number, { at: number; cb: () => void }>()
  return {
    deps: {
      raf: (cb: (t: number) => void) => { frames.set(++id, cb); return id },
      caf: (k: number) => { frames.delete(k) },
      setTimeout: (cb: () => void, ms: number) => { timers.set(++id, { at: now + ms, cb }); return id },
      clearTimeout: (k: number) => { timers.delete(k) },
    },
    get frames() { return frames.size },
    get timers() { return timers.size },
    /** runs the queued animation frames once (those queued meanwhile wait for the next call) */
    frame() {
      const due = [...frames]; frames.clear()
      for (const [, cb] of due) cb(now)
    },
    advance(ms: number) {
      now += ms
      for (const [k, t] of [...timers]) if (t.at <= now) { timers.delete(k); t.cb() }
    },
  }
}

test('renders on change only: one frame per burst of invalidations, nothing while idle', () => {
  const c = clock(), render = vi.fn()
  const loop = createFrameLoop(render, c.deps)
  expect(c.frames).toBe(0)
  loop.invalidate(); loop.invalidate(); loop.invalidate()
  expect(c.frames).toBe(1)
  c.frame()
  expect(render).toHaveBeenCalledTimes(1)
  expect(c.frames + c.timers).toBe(0) // idle: nothing scheduled
  c.advance(10_000); c.frame()
  expect(render).toHaveBeenCalledTimes(1)
})

test('while flashing, frames are scheduled at the pulse rate; they stop when the flash ends', () => {
  const c = clock(), render = vi.fn()
  const loop = createFrameLoop(render, c.deps)
  loop.setFlashing(true)
  expect(c.frames).toBe(1)
  c.frame()
  expect(render).toHaveBeenCalledTimes(1)
  expect(c.frames).toBe(0); expect(c.timers).toBe(1) // the next pulse frame waits FLASH_FRAME_MS, not every vsync
  c.advance(FLASH_FRAME_MS - 1)
  expect(c.frames).toBe(0)
  c.advance(1)
  expect(c.frames).toBe(1)
  c.frame()
  expect(render).toHaveBeenCalledTimes(2)
  loop.setFlashing(false)
  c.advance(FLASH_FRAME_MS); c.frame()
  expect(render).toHaveBeenCalledTimes(2)
  expect(c.frames + c.timers).toBe(0)
  // setting the same state again schedules nothing
  loop.setFlashing(false)
  expect(c.frames + c.timers).toBe(0)
})

test('an invalidation during a flash wait renders at once, and the pulse goes on after it', () => {
  const c = clock(), render = vi.fn()
  const loop = createFrameLoop(render, c.deps)
  loop.setFlashing(true); c.frame()
  loop.invalidate()
  expect(c.frames).toBe(1); expect(c.timers).toBe(0)
  c.frame()
  expect(render).toHaveBeenCalledTimes(2)
  expect(c.timers).toBe(1)
})

test('dispose cancels everything and later calls do nothing', () => {
  const c = clock(), render = vi.fn()
  const loop = createFrameLoop(render, c.deps)
  loop.setFlashing(true)
  loop.dispose()
  expect(c.frames + c.timers).toBe(0)
  loop.invalidate(); loop.setFlashing(true)
  expect(c.frames + c.timers).toBe(0)
  expect(render).not.toHaveBeenCalled()
})

test('the pulse is 1 Hz between a dim and the full colour', () => {
  expect(flashLevel(0)).toBeCloseTo(1, 9)
  expect(flashLevel(500)).toBeCloseTo(0.3, 9)
  expect(flashLevel(1000)).toBeCloseTo(1, 9)
  for (let t = 0; t < 1000; t += 37) { expect(flashLevel(t)).toBeGreaterThanOrEqual(0.3 - 1e-9); expect(flashLevel(t)).toBeLessThanOrEqual(1 + 1e-9) }
})
