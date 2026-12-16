// The 3D view's camera: an orbit camera around a target, as plain numbers (pure, unit-tested without a GPU). The tab
// applies it to a three.js PerspectiveCamera (`applyTo`) before each frame.
//
// World axes as view3d/scene.ts: x = board x, y = -board y, z up. Left drag orbits, middle or Shift drag pans, the wheel
// zooms at the cursor with the board view's zoom step (board/camera.ts).
import type * as THREE from 'three'
import { STEP_ZOOM, WHEEL_BASE } from '../board/camera'

export { STEP_ZOOM, WHEEL_BASE }

type V3 = [number, number, number]

export interface OrbitCamera {
  /** the point looked at and orbited about (world) */
  target: V3
  /** eye to target distance (world units) */
  dist: number
  /** azimuth: the eye's direction from the target in the xy plane, radians from +x toward +y */
  az: number
  /** elevation above the xy plane, radians, within ±MAX_ELEVATION */
  el: number
  /** vertical field of view, degrees */
  fov: number
  /** viewport width / height */
  aspect: number
}

export interface Bbox3 { min: V3; max: V3 }
export type PresetName = 'top' | 'front' | 'iso'

const DEG = Math.PI / 180
export const MAX_ELEVATION = 89 * DEG
/** Orbit speed: radians per pixel dragged. */
export const ORBIT_RAD_PER_PX = 0.008

const add = (a: V3, b: V3, k = 1): V3 => [a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2]]
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
const norm = (a: V3): V3 => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l] }
const clampEl = (el: number) => Math.max(-MAX_ELEVATION, Math.min(MAX_ELEVATION, el))

/** The eye position and the view's right and up directions (world, unit). */
export function basis(c: OrbitCamera): { eye: V3; forward: V3; right: V3; up: V3 } {
  const ce = Math.cos(c.el)
  const back: V3 = [ce * Math.cos(c.az), ce * Math.sin(c.az), Math.sin(c.el)] // target -> eye
  const eye = add(c.target, back, c.dist)
  const forward: V3 = [-back[0], -back[1], -back[2]]
  const right = norm(cross(forward, [0, 0, 1]))
  const up = cross(right, forward)
  return { eye, forward, right, up }
}

/** Half the view's height and width at the target's distance (world units). */
function halfExtent(c: OrbitCamera): [number, number] {
  const h = c.dist * Math.tan((c.fov * DEG) / 2)
  return [h * c.aspect, h]
}

/** Turns the view by a drag of (dx, dy) px: right turns the scene left to right, up raises the eye. */
export function orbit(c: OrbitCamera, dx: number, dy: number): OrbitCamera {
  return { ...c, az: c.az - dx * ORBIT_RAD_PER_PX, el: clampEl(c.el + dy * ORBIT_RAD_PER_PX) }
}

/** Moves the view by a drag of (dx, dy) px in a `vh` px tall viewport: the point under the cursor follows it. */
export function pan(c: OrbitCamera, dx: number, dy: number, vh: number): OrbitCamera {
  const { right, up } = basis(c)
  const perPx = (2 * halfExtent(c)[1]) / Math.max(1, vh)
  return { ...c, target: add(add(c.target, right, -dx * perPx), up, dy * perPx) }
}

/**
 * Zooms by `factor` (> 1 closer) keeping the point under the cursor (NDC, y up) fixed; that point is taken on the plane
 * through the target facing the camera. `lim` bounds the distance.
 */
export function zoomAt(c: OrbitCamera, cursorNdc: [number, number], factor: number, lim?: { min: number; max: number }): OrbitCamera {
  let dist = c.dist / factor
  if (lim) dist = Math.min(lim.max, Math.max(lim.min, dist))
  const { right, up } = basis(c)
  const [hw, hh] = halfExtent(c)
  const k = 1 - dist / c.dist // the target moves this share of the way to the point under the cursor
  const [u, v] = cursorNdc
  return { ...c, dist, target: add(add(c.target, right, u * hw * k), up, v * hh * k) }
}

/** The zoom factor of a wheel event, as the board view: WHEEL_BASE per pixel (16 px a line, `vh` a page). */
export function wheelFactor(e: { deltaY: number; deltaMode: number }, vh: number): number {
  const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * vh : e.deltaY
  return WHEEL_BASE ** -dy
}

/** Centres the box and backs off until its bounding sphere fits the view (the direction is kept). */
export function fit(c: OrbitCamera, b: Bbox3, margin = 0.04): OrbitCamera {
  const target: V3 = [(b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2]
  const r = Math.max(1e-6, Math.hypot(b.max[0] - b.min[0], b.max[1] - b.min[1], b.max[2] - b.min[2]) / 2)
  const halfV = (c.fov * DEG) / 2
  const halfH = Math.atan(Math.tan(halfV) * c.aspect)
  const dist = (r / Math.sin(Math.min(halfV, halfH))) / (1 - 2 * margin)
  return { ...c, target, dist }
}

/** The view direction of a preset: Top looks down (board as in the Board tab), Front along board +y, Iso between. */
export function preset(name: PresetName): { az: number; el: number } {
  switch (name) {
    case 'top': return { az: -90 * DEG, el: MAX_ELEVATION }
    case 'front': return { az: -90 * DEG, el: 0 }
    case 'iso': return { az: -60 * DEG, el: 35 * DEG }
  }
}

/** Sets a three.js camera to the orbit camera (position, orientation, lens, clip planes). */
export function applyTo(c: OrbitCamera, cam: THREE.PerspectiveCamera): void {
  const { eye, up } = basis(c)
  cam.fov = c.fov
  cam.aspect = c.aspect
  cam.near = c.dist / 100
  cam.far = c.dist * 100
  cam.position.set(...eye)
  cam.up.set(...up)
  cam.lookAt(...c.target)
  cam.updateProjectionMatrix()
  cam.updateMatrixWorld()
}
