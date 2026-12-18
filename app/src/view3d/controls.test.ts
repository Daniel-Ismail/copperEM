import * as THREE from 'three'
import { STEP_ZOOM, WHEEL_BASE } from '../board/camera'
import {
  applyTo, fit, MAX_ELEVATION, orbit, pan, preset, WHEEL_BASE as WHEEL_3D, STEP_ZOOM as STEP_3D, wheelFactor, zoomAt, type Bbox3, type OrbitCamera,
} from './controls'

const DEG = Math.PI / 180
const cam0 = (o: Partial<OrbitCamera> = {}): OrbitCamera => ({ target: [5, -5, -1], dist: 40, az: -60 * DEG, el: 30 * DEG, fov: 40, aspect: 16 / 9, ...o })

/** NDC of world point p seen by camera c (three's own projection: what the renderer will draw). */
function ndc(c: OrbitCamera, p: [number, number, number]): [number, number, number] {
  const cam = new THREE.PerspectiveCamera()
  applyTo(c, cam)
  const v = new THREE.Vector3(...p).project(cam)
  return [v.x, v.y, v.z]
}

/** The world point on the plane through the target facing the camera, under NDC (u, v). */
function underCursor(c: OrbitCamera, u: number, v: number): [number, number, number] {
  const cam = new THREE.PerspectiveCamera()
  applyTo(c, cam)
  const dir = new THREE.Vector3(u, v, 0.5).unproject(cam).sub(cam.position).normalize()
  const fwd = new THREE.Vector3(...c.target).sub(cam.position).normalize()
  const t = c.dist / dir.dot(fwd)
  const p = cam.position.clone().addScaledVector(dir, t)
  return [p.x, p.y, p.z]
}

test('zoom at the cursor keeps the point under the cursor fixed and moves closer', () => {
  for (const [u, v] of [[0.6, -0.3], [-0.9, 0.8], [0, 0]] as const) {
    for (const factor of [1.5, 1 / 1.5, WHEEL_BASE ** -120]) {
      const c = cam0()
      const p = underCursor(c, u, v)
      const z = zoomAt(c, [u, v], factor)
      const [x, y] = ndc(z, p)
      expect(x).toBeCloseTo(u, 6); expect(y).toBeCloseTo(v, 6)
      expect(z.dist).toBeCloseTo(c.dist / factor, 9)
      expect([z.az, z.el]).toEqual([c.az, c.el])
    }
  }
})

test('zoom honours distance limits', () => {
  const z = zoomAt(cam0(), [0.2, 0.2], 1000, { min: 1, max: 100 })
  expect(z.dist).toBe(1)
  expect(zoomAt(cam0(), [0, 0], 1e-6, { min: 1, max: 100 }).dist).toBe(100)
})

test('the zoom steps are the board camera\'s', () => {
  expect(WHEEL_3D).toBe(WHEEL_BASE); expect(STEP_3D).toBe(STEP_ZOOM)
  expect(wheelFactor({ deltaY: 100, deltaMode: 0 }, 600)).toBeCloseTo(WHEEL_BASE ** -100, 12)
  expect(wheelFactor({ deltaY: 3, deltaMode: 1 }, 600)).toBeCloseTo(WHEEL_BASE ** -48, 12) // lines: 16 px
  expect(wheelFactor({ deltaY: 1, deltaMode: 2 }, 600)).toBeCloseTo(WHEEL_BASE ** -600, 12) // pages: the view height
})

test('fit puts every corner of the box inside the view, for any view direction and aspect', () => {
  const box: Bbox3 = { min: [-3, -20, -4], max: [37, 2, 0] }
  const corners: [number, number, number][] = []
  for (const x of [box.min[0], box.max[0]]) for (const y of [box.min[1], box.max[1]]) for (const z of [box.min[2], box.max[2]]) corners.push([x, y, z])
  for (const aspect of [0.5, 1, 2.4]) {
    for (const name of ['top', 'front', 'iso'] as const) {
      const c = fit({ ...cam0({ aspect }), ...preset(name) }, box)
      // the pivot near the box centre (moved across the view to balance the perspective)
      expect(Math.hypot(c.target[0] - 17, c.target[1] + 9, c.target[2] + 2)).toBeLessThan(23)
      for (const p of corners) {
        const [x, y, z] = ndc(c, p)
        expect(Math.abs(x)).toBeLessThanOrEqual(1); expect(Math.abs(y)).toBeLessThanOrEqual(1)
        expect(z).toBeGreaterThan(-1); expect(z).toBeLessThan(1) // inside the near and far planes
      }
    }
  }
})

test('orbit turns with the drag and clamps the elevation to ±89°', () => {
  expect(MAX_ELEVATION).toBeCloseTo(89 * DEG, 12)
  const c = cam0()
  const o = orbit(c, 50, 0)
  expect(o.az).not.toBe(c.az); expect(o.el).toBe(c.el); expect(o.dist).toBe(c.dist); expect(o.target).toEqual(c.target)
  expect(orbit(c, 0, 1e6).el).toBeCloseTo(89 * DEG, 12)
  expect(orbit(c, 0, -1e6).el).toBeCloseTo(-89 * DEG, 12)
  // dragging down raises the eye (the view tilts to look down on the board), as three.js OrbitControls
  expect(orbit(c, 0, 20).el).toBeGreaterThan(c.el)
})

test('pan moves the target in the view plane by the pixels dragged (the point under the cursor follows it)', () => {
  const c = cam0()
  const vh = 600
  const p = underCursor(c, 0, 0)
  const moved = pan(c, 60, -30, vh)
  const [x, y] = ndc(moved, p)
  // 60 px right, 30 px up in a 600 px tall view: NDC y is 2 / vh per px, x is 2 / (vh * aspect)
  expect(x).toBeCloseTo((60 * 2) / (vh * c.aspect), 6)
  expect(y).toBeCloseTo((30 * 2) / vh, 6)
  expect(moved.dist).toBe(c.dist)
})

test('presets: Top looks down with board +x to the right, Front looks along board +y (toward the back edge), Iso between', () => {
  const top = fit({ ...cam0(), ...preset('top') }, { min: [0, -10, -1], max: [10, 0, 0] })
  const [ax] = ndc(top, [10, -5, 0]), [bx] = ndc(top, [0, -5, 0])
  expect(ax).toBeGreaterThan(bx) // +x to the right
  const [, yTop] = ndc(top, [5, 0, 0]), [, yBottom] = ndc(top, [5, -10, 0])
  expect(yTop).toBeGreaterThan(yBottom) // board y down = screen down (world y = -board y)
  expect(preset('top').el).toBeCloseTo(89 * DEG, 12)
  expect(preset('front').el).toBe(0)
  const iso = preset('iso')
  expect(iso.el).toBeGreaterThan(0); expect(iso.el).toBeLessThan(89 * DEG)
  const front = fit({ ...cam0(), ...preset('front') }, { min: [0, -10, -1], max: [10, 0, 0] })
  const [, zUp] = ndc(front, [5, -5, 0]), [, zDown] = ndc(front, [5, -5, -1])
  expect(zUp).toBeGreaterThan(zDown) // F.Cu (z = 0) above the deeper layers
})

test('fit frames tightly: a 2:1 flat box at aspect 1.9 in iso fills at least 85 % of the limiting viewport axis', () => {
  const box: Bbox3 = { min: [0, -50, -1.6 * 20], max: [100, 0, 0] } // 100 x 50 mm board, stack drawn x20
  for (const name of ['iso', 'top', 'front'] as const) {
    const c = fit({ ...cam0({ aspect: 1.9 }), ...preset(name) }, box)
    const pts: [number, number][] = []
    for (const x of [box.min[0], box.max[0]]) for (const y of [box.min[1], box.max[1]]) for (const z of [box.min[2], box.max[2]]) {
      const [u, v] = ndc(c, [x, y, z]); pts.push([u, v])
    }
    const xs = pts.map(p => p[0]), ys = pts.map(p => p[1])
    for (const p of pts) { expect(Math.abs(p[0])).toBeLessThanOrEqual(1); expect(Math.abs(p[1])).toBeLessThanOrEqual(1) }
    const fill = Math.max((Math.max(...xs) - Math.min(...xs)) / 2, (Math.max(...ys) - Math.min(...ys)) / 2)
    expect(fill, name).toBeGreaterThanOrEqual(0.85)
  }
})
