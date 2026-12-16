// The 3D view's render loop: a frame only when something changed (camera, scene, size), never a continuous animation.
// The one exception is the flash of vias over 100 % of their limit: while one is drawn (current colouring on and not
// stale) the loop draws a slow 1 Hz pulse at FLASH_FRAME_MS intervals, and stops as soon as none is.

/** The interval between pulse frames while flashing (about 20 fps: smooth for a 1 Hz pulse, light on the GPU). */
export const FLASH_FRAME_MS = 50
const FLASH_PERIOD_MS = 1000
const FLASH_LOW = 0.3

/** The flash brightness at time `t` (ms): 1 Hz between FLASH_LOW and 1, full at t = 0. */
export function flashLevel(t: number): number {
  return FLASH_LOW + (1 - FLASH_LOW) * (0.5 + 0.5 * Math.cos((2 * Math.PI * t) / FLASH_PERIOD_MS))
}

export interface FrameDeps {
  raf: (cb: (t: number) => void) => number
  caf: (id: number) => void
  setTimeout: (cb: () => void, ms: number) => number
  clearTimeout: (id: number) => void
}

export interface FrameLoop {
  /** Draw once on the next animation frame (several calls before it: one frame). */
  invalidate(): void
  /** Start or stop the flash pulse frames. */
  setFlashing(on: boolean): void
  readonly flashing: boolean
  /** True when no frame or pulse is waiting. */
  idle(): boolean
  dispose(): void
}

const browserDeps = (): FrameDeps => ({
  raf: cb => requestAnimationFrame(cb),
  caf: id => cancelAnimationFrame(id),
  setTimeout: (cb, ms) => window.setTimeout(cb, ms),
  clearTimeout: id => window.clearTimeout(id),
})

export function createFrameLoop(render: (t: number) => void, deps: FrameDeps = browserDeps()): FrameLoop {
  let frame: number | null = null
  let pulse: number | null = null
  let flashing = false
  let disposed = false
  const tick = (t: number) => {
    frame = null
    render(t)
    if (flashing && !disposed && pulse === null) pulse = deps.setTimeout(() => { pulse = null; invalidate() }, FLASH_FRAME_MS)
  }
  const invalidate = () => {
    if (disposed || frame !== null) return
    if (pulse !== null) { deps.clearTimeout(pulse); pulse = null }
    frame = deps.raf(tick)
  }
  return {
    invalidate,
    setFlashing(on) {
      if (disposed || on === flashing) return
      flashing = on
      if (on) invalidate()
      else if (pulse !== null) { deps.clearTimeout(pulse); pulse = null }
    },
    get flashing() { return flashing },
    idle: () => frame === null && pulse === null,
    dispose() {
      disposed = true
      if (frame !== null) deps.caf(frame)
      if (pulse !== null) deps.clearTimeout(pulse)
      frame = pulse = null
    },
  }
}
