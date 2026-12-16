// The 3D view tab (spec §4): the toolbar row over the canvas, which is the largest element as on the Board tab.
// three.js is only imported from here (and the view3d modules this imports): the app loads this module lazily, so the
// main bundle stays small.
//
// Rendering is on change only: camera moves, a new build, a resize each draw one frame (frame.ts). The one animation is
// the slow pulse of vias over 100 % of their limit, and only while one is drawn with current colouring on and not stale.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { useShallow } from 'zustand/react/shallow'
import { COLORMAPS, type ScaleResult } from '../board/colormaps'
import { Legend } from '../board/overlays/Legend'
import { Tag } from '../board/overlays/Tag'
import { Tooltip, type TipLine } from '../board/overlays/Tooltip'
import type { GndCombined, Scene3D as SceneData } from '../engine/decode'
import { dcTags } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import type { AppStore } from '../store/store'
import { BOARD_BACKGROUND } from '../theme/layers'
import { THEME, viaColor } from './colors'
import { applyTo, fit, orbit, pan, preset, STEP_ZOOM, wheelFactor, zoomAt, type Bbox3, type OrbitCamera, type PresetName } from './controls'
import { createFrameLoop, flashLevel, type FrameLoop } from './frame'
import { hoverTip, isClick, pick, rayFrom, toPick3d } from './pick'
import { flashIndices, gapLabels, loopLabels, topViaLabels, type GapLabel, type LoopLabel, type ViaInstance, type ViaLabel } from './labels'
import { applyMinThickness, buildScene, defaultZScale, sceneJMax, type BuiltScene, type ReturnSource } from './scene'
import { Toolbar3D } from './Toolbar3D'
import { mark3d } from './perf'

const FOV = 35
const MIN_THICK_PX = 2
const SCENE_TOO_LARGE = 1006
const DC_EVICTED = 1004
/** Zoom limits relative to the fitted distance, as the board view's 0.5x to 120x of the fit zoom. */
const ZOOM_MIN_REL = 1 / 120, ZOOM_MAX_REL = 2
const VIA_STEPS: { colour: string; label: string }[] = [
  { colour: viaColor(0), label: '< 50 %' },
  { colour: viaColor(0.6), label: '50–80 %' },
  { colour: viaColor(0.9), label: '80–100 %' },
  { colour: viaColor(1.5), label: '> 100 % (flashing)' },
]
const BOX: React.CSSProperties = { background: 'rgba(19,21,24,.86)', border: '1px solid #2B2F36', borderRadius: 4 }

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** The scene's extent in world units at `zScale`: the region, from the top of F.Cu down to the deepest drawn layer. */
function sceneBox(s: SceneData, zScale: number): Bbox3 {
  const [x0, y0, x1, y1] = s.region_mm
  const drawn = new Set(s.layers.map((l) => l.name))
  const cu = s.stackup.copper.filter((c) => drawn.has(c.name))
  const last = cu[cu.length - 1] ?? s.stackup.copper[s.stackup.copper.length - 1]
  const depth = last ? last.z_top_mm + last.thickness_mm : 0
  return { min: [x0, -y1, -depth * zScale], max: [x1, -y0, 0] }
}

const worldPerPx = (c: OrbitCamera, vh: number) => (2 * c.dist * Math.tan((c.fov * Math.PI) / 360)) / Math.max(1, vh)

type Overlay = {
  scale: ScaleResult | null; gaps: GapLabel[]; vias: ViaLabel[]; loops: LoopLabel[]; solvedVias: boolean; returnSource: ReturnSource
  /** a return sheet is coloured (on the rail's |J| scale) */
  returnColoured: boolean
  /** return mode "all rails" without combined via currents: the return vias show this rail's own (said in the legend) */
  viaNote: string | null
}
const NO_OVERLAY: Overlay = { scale: null, gaps: [], vias: [], loops: [], solvedVias: false, returnSource: 'rail', returnColoured: false, viaNote: null }
type Dev = {
  frames: number; builds: number; readonly flashing: boolean; idle: () => boolean; stats: BuiltScene['stats'] | null; camera: () => OrbitCamera
  /** where a board point (mm, depth below the top of F.Cu) is on screen now, px from the view's top left (e2e picking) */
  screenOf: (x: number, y: number, depthMm: number) => [number, number]
}
type Tip = { sx: number; sy: number; title: string; colour: string; lines: TipLine[] }

/** The camera of each store as the tab left it: a tab switch (unmount, mount) keeps the view. */
type Pose = { cam: OrbitCamera; homeDist: number; fitKey: string }
const poses = new WeakMap<AppStore, Pose>()

/** The tab: toolbar row and canvas. Default export for React.lazy. */
export default function View3dTab() {
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <Toolbar3D />
      <div style={{ position: 'relative', flex: '1 1 auto', minHeight: 0 }}>
        <Scene3D />
      </div>
    </div>
  )
}

export function Scene3D() {
  const store = useAppStore()
  const { hasProject, v, colormap, scaleMode, activeNet, running } = useApp(useShallow((s) => ({
    hasProject: s.project !== null, v: s.view3d, colormap: s.view.colormap, scaleMode: s.view.scale,
    activeNet: s.project?.rails[s.activeRail]?.net ?? '', running: s.running !== null,
  })))
  const rootRef = useRef<HTMLDivElement>(null)
  /** holds the canvas: one made per renderer, so a canvas whose context was given back is never used again */
  const canvasHost = useRef<HTMLDivElement>(null)
  const gfx = useRef<{ renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; loop: FrameLoop } | null>(null)
  const built = useRef<BuiltScene | null>(null)
  const pose = poses.get(store)
  const cam = useRef<OrbitCamera>(pose?.cam ?? { target: [0, 0, 0], dist: 100, ...preset('iso'), fov: FOV, aspect: 1 })
  const homeDist = useRef(pose?.homeDist ?? 100)
  const fitKey = useRef(pose?.fitKey ?? '')
  const box = useRef<Bbox3 | null>(null)
  /** the barrels over 100 %: their instances and world centres (they pulse only while one is in view) */
  const flash = useRef<{ mesh: THREE.InstancedMesh; idx: number[]; at: THREE.Vector3[] } | null>(null)
  const lost = useRef(false)
  const sizeRef = useRef({ w: 0, h: 0 })
  const labelEls = useRef(new Map<string, HTMLDivElement>())
  const labelWorld = useRef(new Map<string, THREE.Vector3>())
  const labelPos = useRef(new Map<string, [number, number] | null>())
  /** each label's box (px), measured once after the labels change: no layout read per frame */
  const labelSize = useRef(new Map<string, [number, number]>())
  const drawRef = useRef<(t: number) => void>(() => {})
  const dev = useRef<Dev | null>(null)
  /** a scene was built and not drawn yet: its first frame sets the `view3d:first-frame` mark */
  const firstFrame = useRef(false)
  const drag = useRef<{ mode: 'orbit' | 'pan'; x: number; y: number; x0: number; y0: number; id: number; moved: boolean } | null>(null)
  /** the last press moved past the click threshold (an orbit or pan): the double-click it ends selects nothing */
  const dragged = useRef(false)
  /** the view's place on the page, read on pointer enter and resize (no layout read per pointer move) */
  const rect = useRef<{ left: number; top: number }>({ left: 0, top: 0 })
  const hoverAt = useRef<{ x: number; y: number } | null>(null)
  const hoverRaf = useRef(0)
  const setTip = useRef<(t: Tip | null) => void>(() => {})
  const staleRef = useRef(false)
  const returnAllRef = useRef(false)
  const [glError, setGlError] = useState<string | null>(null)
  const [contextLost, setContextLost] = useState(false)
  const [restores, setRestores] = useState(0)
  const [size, setSize] = useState<{ w: number; h: number } | null>(null)
  const [overlay, setOverlay] = useState<Overlay>(NO_OVERLAY)
  const [glReady, setGlReady] = useState(false)

  const scene = v.scene
  const rail = v.forRail?.net ?? v.rail ?? activeNet
  const combined = v.returnMode === 'all' ? v.combined : null
  const zScale = v.zScale ?? (scene ? defaultZScale(scene) : 1)
  const zScaleRef = useRef(zScale)
  zScaleRef.current = zScale
  const invalidate = () => gfx.current?.loop.invalidate()
  staleRef.current = v.stale
  returnAllRef.current = v.returnMode === 'all' && v.show.return

  // ---- the renderer: once per mount; WebGL may be missing (message) or lost and restored (rebuild) --------------------
  useLayoutEffect(() => {
    // a fresh canvas per renderer: the cleanup gives the context back (forceContextLoss), and a context once lost that way
    // never comes back on its canvas (StrictMode mounts twice)
    const canvas = document.createElement('canvas')
    canvas.dataset.layer = 'view3d'
    canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block'
    canvasHost.current!.appendChild(canvas)
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true })
    } catch (e) {
      setGlError(msg(e))
      return () => { canvas.remove() }
    }
    renderer.setClearColor(BOARD_BACKGROUND, 1)
    const scene3 = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 1000)
    const color = new THREE.Color()
    const frustum = new THREE.Frustum(), viewProj = new THREE.Matrix4()
    drawRef.current = (t: number) => {
      const g = gfx.current
      if (!g || lost.current) return
      applyTo(cam.current, g.camera)
      if (built.current) applyMinThickness(built.current, MIN_THICK_PX * worldPerPx(cam.current, sizeRef.current.h || 600))
      const f = flash.current
      if (f && f.mesh.instanceColor) {
        // pulse only while a barrel over its limit is in view (no frames spent on what cannot be seen)
        frustum.setFromProjectionMatrix(viewProj.multiplyMatrices(g.camera.projectionMatrix, g.camera.matrixWorldInverse))
        const inView = f.at.some((p) => frustum.containsPoint(p))
        g.loop.setFlashing(inView)
        color.set(THEME.fail).multiplyScalar(inView ? flashLevel(t) : 1)
        for (const k of f.idx) f.mesh.setColorAt(k, color)
        f.mesh.instanceColor.needsUpdate = true
      }
      g.renderer.render(g.scene, g.camera)
      if (firstFrame.current) { firstFrame.current = false; mark3d('first-frame') }
      placeLabels(g.camera)
      if (dev.current) dev.current.frames++
      // the camera or the scene changed under a resting pointer: the tip follows what is under it now (hover draws nothing)
      if (hoverAt.current) hover(hoverAt.current)
    }
    const loop = createFrameLoop((t) => drawRef.current(t))
    gfx.current = { renderer, scene: scene3, camera, loop }
    const onLost = (e: Event) => { e.preventDefault(); lost.current = true; loop.setFlashing(false); setContextLost(true) }
    const onRestored = () => { lost.current = false; setContextLost(false); setRestores((n) => n + 1) }
    canvas.addEventListener('webglcontextlost', onLost)
    canvas.addEventListener('webglcontextrestored', onRestored)
    const measure = () => {
      const el = rootRef.current
      if (!el) return
      const w = el.clientWidth, h = el.clientHeight
      readRect()
      if (w === sizeRef.current.w && h === sizeRef.current.h) return
      sizeRef.current = { w, h }
      renderer.setPixelRatio(window.devicePixelRatio || 1)
      renderer.setSize(w, h, false)
      cam.current = { ...cam.current, aspect: w / Math.max(1, h) }
      setSize({ w, h })
      loop.invalidate()
    }
    measure()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    ro?.observe(rootRef.current!)
    window.addEventListener('resize', measure)
    if (import.meta.env.DEV) {
      const w = window as unknown as { __emsolver3d?: Dev }
      dev.current = w.__emsolver3d = {
        frames: 0, builds: 0, get flashing() { return loop.flashing }, idle: () => loop.idle(), stats: null, camera: () => cam.current,
        screenOf: (x, y, depthMm) => {
          applyTo(cam.current, camera)
          const p = new THREE.Vector3(x, -y, -depthMm * zScaleRef.current).project(camera)
          return [((p.x + 1) / 2) * sizeRef.current.w, ((1 - p.y) / 2) * sizeRef.current.h]
        },
      }
    }
    setGlReady(true)
    return () => {
      loop.dispose()
      cancelAnimationFrame(hoverRaf.current)
      if (built.current) { scene3.remove(built.current.root); built.current.dispose(); built.current = null }
      flash.current = null
      canvas.removeEventListener('webglcontextlost', onLost)
      canvas.removeEventListener('webglcontextrestored', onRestored)
      ro?.disconnect()
      window.removeEventListener('resize', measure)
      poses.set(store, { cam: cam.current, homeDist: homeDist.current, fitKey: fitKey.current })
      // give the GL context back now (browsers cap live contexts), then free three's own state
      try { renderer.forceContextLoss() } catch { /* no WEBGL_lose_context */ }
      renderer.dispose()
      canvas.remove()
      gfx.current = null
      sizeRef.current = { w: 0, h: 0 }
      if (import.meta.env.DEV) delete (window as unknown as { __emsolver3d?: Dev }).__emsolver3d
      dev.current = null
      setGlReady(false)
    }
  }, [])

  /**
   * Puts each label element at its world point's place on screen, in `labelWorld` order (gap labels, then vias by rank):
   * hidden behind the camera, off the view, or where it would cover a label placed before it.
   */
  function placeLabels(camera: THREE.Camera) {
    const { w, h } = sizeRef.current
    const p = new THREE.Vector3()
    const placed: [number, number, number, number][] = []
    for (const [key, at] of labelWorld.current) {
      const el = labelEls.current.get(key)
      if (!el) continue
      p.copy(at).project(camera)
      let shown = p.z > -1 && p.z < 1 && Math.abs(p.x) <= 1.2 && Math.abs(p.y) <= 1.2
      const x = ((p.x + 1) / 2) * w, y = ((1 - p.y) / 2) * h
      if (shown) {
        // the box as the label's CSS transform places it: gaps to the right of the point, vias and loops above it
        let sz = labelSize.current.get(key)
        if (!sz) labelSize.current.set(key, (sz = [el.offsetWidth, el.offsetHeight]))
        const [bw, bh] = sz
        const r: [number, number, number, number] = key.startsWith('gap:')
          ? [x + 8, y - bh / 2, x + 8 + bw, y + bh / 2] : [x - bw / 2, y - bh - 6, x + bw / 2, y - 6]
        if (placed.some((q) => r[0] < q[2] && q[0] < r[2] && r[1] < q[3] && q[1] < r[3])) shown = false
        else placed.push(r)
      }
      labelPos.current.set(key, shown ? [x, y] : null)
      el.style.visibility = shown ? 'visible' : 'hidden'
      el.style.left = `${x}px`
      el.style.top = `${y}px`
    }
  }

  // ---- the scene: loaded when the tab is shown; rebuilt when it or a drawing setting changes ---------------------------
  useEffect(() => {
    if (hasProject && v.status === 'idle') void store.getState().loadScene()
  }, [hasProject, v.status, store])

  useEffect(() => {
    const g = gfx.current
    if (!g || !glReady) return // the renderer's own effect sets glReady: build once, then
    if (built.current) { g.scene.remove(built.current.root); built.current.dispose(); built.current = null }
    flash.current = null
    g.loop.setFlashing(false)
    labelWorld.current.clear()
    setTip.current(null)
    if (!scene || lost.current || scene.empty_reason) {
      box.current = null
      setOverlay(NO_OVERLAY)
      g.loop.invalidate()
      return
    }
    const b3 = sceneBox(scene, zScale)
    box.current = b3
    const key = `${rail} ${scene.region_mm.join(',')}`
    if (fitKey.current !== key) {
      // a new rail or region: the iso view of all of it
      fitKey.current = key
      cam.current = fit({ ...cam.current, ...preset('iso') }, b3)
      homeDist.current = cam.current.dist
    }
    const [x0, , x1, y1] = scene.region_mm
    // the least drawn thickness (about 2 px) follows the zoom and size at each frame: applyMinThickness in the draw
    const b = buildScene(scene, {
      rail, zScale, show: v.show, returnMode: v.returnMode, peeled: v.peeled, jMax: sceneJMax(scene, rail, combined),
      staleCurrents: v.stale, combinedJ: combined, colormap, scaleMode,
      loopRadius: Math.max(0.02, (x1 - x0) * 0.0015),
    })
    g.scene.add(b.root)
    built.current = b
    const vias = b.pickables.find((p) => p.kind === 'via')
    const instances: ViaInstance[] = vias?.kind === 'via' ? vias.instances : []
    const idx = vias?.kind === 'via' ? flashIndices(instances) : []
    if (vias?.kind === 'via' && idx.length) {
      const at = idx.map((k) => {
        const { via, segment } = instances[k]
        return new THREE.Vector3(via.at_mm[0], -via.at_mm[1], -((segment.z0_mm + segment.z1_mm) / 2) * zScale)
      })
      flash.current = { mesh: vias.object, idx, at }
    }
    g.loop.setFlashing(idx.length > 0)
    const gaps = gapLabels(scene, rail)
    const top = topViaLabels(instances)
    for (const gl of gaps) labelWorld.current.set(`gap:${gl.upper}`, new THREE.Vector3(x1, -y1, -gl.depthMm * zScale))
    for (const vl of top) labelWorld.current.set(`via:${vl.name}`, new THREE.Vector3(vl.at[0], -vl.at[1], -vl.depthMm * zScale))
    const loops = v.show.loops ? loopLabels(scene) : []
    for (const ll of loops) labelWorld.current.set(`loop:${ll.name}`, new THREE.Vector3(ll.at[0], -ll.at[1], -ll.depthMm * zScale))
    setOverlay({
      scale: b.scale, gaps, vias: top, loops, solvedVias: instances.some((i) => i.pct !== null), returnSource: b.returnSource,
      returnColoured: b.pickables.some((p) => p.kind === 'sheet' && p.role === 'return' && p.coloured),
      viaNote: v.returnMode === 'all' && v.show.return && b.viaSource === 'rail' && scene.vias.some((x) => x.net !== rail)
        ? `${scene.vias.find((x) => x.net !== rail)!.net} vias: this rail's own` : null,
    })
    if (dev.current) { dev.current.builds++; dev.current.stats = b.stats }
    mark3d('build', b.stats)
    firstFrame.current = true
    g.loop.invalidate()
  }, [glReady, restores, scene, rail, zScale, v.show, v.returnMode, v.peeled, v.stale, combined, colormap, scaleMode])

  // label elements mounted or changed: measure them again and place them; moved (size): place them
  useLayoutEffect(() => { labelSize.current.clear(); invalidate() }, [overlay])
  useLayoutEffect(() => { invalidate() }, [size])

  // ---- camera: left drag orbits, middle / Shift drag pans, the wheel zooms at the cursor -------------------------------
  useEffect(() => {
    const el = rootRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      if (!gfx.current || !box.current) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const ndc: [number, number] = [((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1, 1 - ((e.clientY - r.top) / Math.max(1, r.height)) * 2]
      cam.current = zoomAt(cam.current, ndc, wheelFactor(e, r.height), limits())
      invalidate()
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [])
  const limits = () => ({ min: homeDist.current * ZOOM_MIN_REL, max: homeDist.current * ZOOM_MAX_REL })
  const onPointerDown = (e: React.PointerEvent) => {
    const mode = e.button === 0 && !e.shiftKey ? 'orbit' : e.button === 1 || (e.button === 0 && e.shiftKey) ? 'pan' : null
    if (!mode || !box.current) return
    e.preventDefault()
    drag.current = { mode, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, id: e.pointerId, moved: false }
    hover(null)
    try { rootRef.current?.setPointerCapture?.(e.pointerId) } catch { /* not capturable */ }
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d) { hover(onControls(e.target) ? null : { x: e.clientX, y: e.clientY }); return }
    if (d.id !== e.pointerId) return
    if (!d.moved && !isClick({ x: d.x0, y: d.y0 }, { x: e.clientX, y: e.clientY })) d.moved = true
    const dx = e.clientX - d.x, dy = e.clientY - d.y
    d.x = e.clientX; d.y = e.clientY
    cam.current = d.mode === 'orbit' ? orbit(cam.current, dx, dy) : pan(cam.current, dx, dy, sizeRef.current.h)
    invalidate()
  }
  const endDrag = (e: React.PointerEvent) => {
    if (drag.current?.id !== e.pointerId) return
    dragged.current = drag.current.moved
    drag.current = null
    try { if (rootRef.current?.hasPointerCapture?.(e.pointerId)) rootRef.current.releasePointerCapture(e.pointerId) } catch { /* gone */ }
  }

  // ---- picking: hover shows the value under the cursor, a double-click (not ending a drag) selects ---------------------
  function readRect() {
    const r = rootRef.current?.getBoundingClientRect()
    if (r) rect.current = { left: r.left, top: r.top }
  }
  /** What is under client point (x, y), with the view-relative point; draws nothing (no frame for a hover). */
  function pickAt(x: number, y: number) {
    const g = gfx.current, b = built.current
    const { w, h } = sizeRef.current
    if (!g || !b || lost.current || !w || !h) return null
    const sx = x - rect.current.left, sy = y - rect.current.top
    applyTo(cam.current, g.camera)
    const hit = pick(rayFrom(g.camera, [(sx / w) * 2 - 1, 1 - (sy / h) * 2]), b.pickables)
    return { hit, sx, sy }
  }
  /** Hover at client point `at` (`null`: none): one ray cast per animation frame at most, however fast the pointer moves. */
  function hover(at: { x: number; y: number } | null) {
    hoverAt.current = at
    if (!at) { cancelAnimationFrame(hoverRaf.current); hoverRaf.current = 0; setTip.current(null); return }
    if (hoverRaf.current) return
    hoverRaf.current = requestAnimationFrame(() => {
      hoverRaf.current = 0
      const p = hoverAt.current && pickAt(hoverAt.current.x, hoverAt.current.y)
      setTip.current(p?.hit ? { sx: p.sx, sy: p.sy, ...hoverTip(p.hit, { stale: staleRef.current, returnAll: returnAllRef.current }) } : null)
    })
  }
  const onDoubleClick = (e: React.MouseEvent) => {
    if (onControls(e.target)) return
    if (dragged.current) { dragged.current = false; return }
    const p = pickAt(e.clientX, e.clientY)
    if (!p) return
    store.getState().select3d(p.hit ? toPick3d(p.hit) : null)
  }

  const view = (name: PresetName | 'home') => {
    if (!box.current) return
    cam.current = fit(name === 'home' ? cam.current : { ...cam.current, ...preset(name) }, box.current)
    homeDist.current = cam.current.dist
    invalidate()
  }
  const zoomBy = (f: number) => { cam.current = zoomAt(cam.current, [0, 0], f, limits()); invalidate() }
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const k = e.key
    if (k === 'Home') view('home')
    else if (k === '+' || k === '=') zoomBy(STEP_ZOOM)
    else if (k === '-' || k === '_') zoomBy(1 / STEP_ZOOM)
    else return
    e.preventDefault()
  }

  // ---- Save PNG: the canvas with the legend and labels drawn over it ----------------------------------------------------
  const lut = COLORMAPS[colormap]
  const legendCaption = overlay.returnColoured ? `${scaleMode} · rail and return on one scale` : scaleMode
  const legendH = size ? Math.max(130, Math.min(260, size.h - 210)) : 130
  const savePng = async () => {
    const g = gfx.current
    if (!g || !size) return
    drawRef.current(performance.now()) // a fresh frame in the drawing buffer, read before it is presented
    const src = g.renderer.domElement
    const out = document.createElement('canvas')
    out.width = src.width || size.w
    out.height = src.height || size.h
    const c = out.getContext('2d')
    if (!c) { store.getState().logLine('error', '3D view image not saved: no 2D canvas'); return }
    c.drawImage(src, 0, 0, out.width, out.height)
    c.scale(out.width / size.w, out.height / size.h)
    drawOverlay(c, { size, overlay, labelPos: labelPos.current, lut, caption: legendCaption, stale: v.stale, legendH })
    const blob = await new Promise<Blob | null>((res) => out.toBlob(res, 'image/png'))
    if (!blob) { store.getState().logLine('error', '3D view image not saved: the canvas could not be encoded'); return }
    await store.getState().saveImage(blob, `${rail || 'view'}-3d.png`)
  }

  // ---- status: what the view can and cannot show ------------------------------------------------------------------------
  const runDc = () => {
    const st = store.getState(), i = st.project?.rails.findIndex((r) => r.net === rail) ?? -1
    if (i >= 0 && i !== st.activeRail) st.setActiveRail(i)
    void store.getState().runDc()
  }
  let note: { text: string; run?: boolean } | null = null
  if (glError !== null) note = { text: `3D view needs WebGL, which is not available here (${glError})` }
  else if (!hasProject) note = { text: 'No board loaded' }
  else if (contextLost) note = { text: 'The graphics context was lost · Restoring the 3D view…' }
  else if (!scene && v.status === 'loading') note = { text: 'Loading the 3D scene…' }
  else if (v.status === 'error') {
    note = { text: v.errorCode === SCENE_TOO_LARGE ? `${v.error} · Use the Region tool on the Board tab (R) to view a smaller area` : v.error ?? 'The 3D scene could not be loaded' }
  } else if (scene?.empty_reason) note = { text: scene.empty_reason }
  else if (scene && v.errorCode === DC_EVICTED) note = { text: v.error ?? 'The DC result was evicted: run DC again to see current', run: true }
  else if (scene && !v.forJob) note = { text: 'Run DC to see current', run: true }
  else if (scene && v.stale) note = { text: 'Currents greyed: the DC result is stale · re-run to update', run: true }
  const st = v.forJob ? scene?.dc_status : null
  const tags = st ? dcTags({ stale: v.stale, result: st }) : []
  const retTags = st?.return && v.show.return ? dcTags({ stale: false, result: st.return }) : []
  const showStatus = !!scene && !scene.empty_reason && (tags.length > 0 || retTags.length > 0 || (v.show.return && (!!st?.return_error || v.returnMode === 'all')))
  const legendOn = !!overlay.scale && !!size && !contextLost

  return (
    <div ref={rootRef} role="application" aria-label="3D view" tabIndex={0}
      style={{ position: 'absolute', inset: 0, overflow: 'hidden', background: BOARD_BACKGROUND, outline: 'none', touchAction: 'none', cursor: 'grab' }}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={endDrag} onPointerCancel={endDrag} onKeyDown={onKeyDown}
      onPointerEnter={readRect} onPointerLeave={() => hover(null)} onDoubleClick={onDoubleClick}
      onAuxClick={(e) => e.preventDefault()}>
      <div ref={canvasHost} style={{ position: 'absolute', inset: 0 }} />
      {!contextLost && overlay.gaps.map((g) => (
        <div key={`gap:${g.upper}`} ref={(el) => { if (el) labelEls.current.set(`gap:${g.upper}`, el); else labelEls.current.delete(`gap:${g.upper}`) }}
          data-gap-label={`${g.upper}/${g.lower}`} className="mono"
          title={g.amber ? 'The rail plane\'s nearest reference layer is not adjacent (PLANE-NOT-ADJACENT): see Findings' : `Insulation between ${g.upper} and ${g.lower}`}
          style={{ position: 'absolute', visibility: 'hidden', transform: 'translate(8px, -50%)', fontSize: 10.5, whiteSpace: 'nowrap', pointerEvents: 'none', padding: '0 4px', borderRadius: 2, background: 'rgba(19,21,24,.72)', color: g.amber ? 'var(--warn)' : 'var(--text-2)', border: g.amber ? '1px solid var(--warn)' : '1px solid transparent' }}>
          {g.text}
        </div>
      ))}
      {!contextLost && overlay.vias.map((l) => (
        <div key={`via:${l.name}`} ref={(el) => { if (el) labelEls.current.set(`via:${l.name}`, el); else labelEls.current.delete(`via:${l.name}`) }}
          data-via-label={l.name} className="mono"
          style={{ position: 'absolute', visibility: 'hidden', transform: 'translate(-50%, calc(-100% - 6px))', fontSize: 10.5, whiteSpace: 'nowrap', pointerEvents: 'none', padding: '0 4px', borderRadius: 2, background: 'rgba(19,21,24,.86)', border: `1px solid ${viaColor(l.pct)}`, color: l.over ? 'var(--fail-text)' : 'var(--text)' }}>
          {l.text}
        </div>
      ))}
      {!contextLost && overlay.loops.map((l) => (
        <div key={`loop:${l.name}`} ref={(el) => { if (el) labelEls.current.set(`loop:${l.name}`, el); else labelEls.current.delete(`loop:${l.name}`) }}
          data-loop-label={l.name} className="mono" title={l.title}
          style={{ position: 'absolute', visibility: 'hidden', transform: 'translate(-50%, calc(-100% - 6px))', fontSize: 10.5, whiteSpace: 'nowrap', pointerEvents: 'none', padding: '0 4px', borderRadius: 2, background: 'rgba(19,21,24,.86)', border: '1px solid var(--line)', color: l.fallback ? 'var(--warn)' : 'var(--text-2)' }}>
          {l.text}
        </div>
      ))}
      {legendOn && (
        <Legend title="|J| [A/mm]" lut={lut} ticks={overlay.scale!.ticks} caption={legendCaption} stale={v.stale} height={legendH} />
      )}
      {overlay.solvedVias && size && !contextLost && (
        <div role="note" aria-label="Via current legend" style={{ ...BOX, position: 'absolute', right: 10, top: 28 + (legendOn ? legendH + 6 : 0), padding: '6px 10px', pointerEvents: 'none', whiteSpace: 'nowrap' }}>
          <div style={{ fontSize: 11, color: '#9AA2AD', marginBottom: 4 }}>Via |I| / limit</div>
          {overlay.viaNote && <div style={{ fontSize: 10.5, color: 'var(--warn)', marginBottom: 4 }}>{overlay.viaNote}</div>}
          {VIA_STEPS.map((s) => (
            <div key={s.label} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 10.5, color: '#B8BEC7', lineHeight: '15px' }}>
              <span style={{ width: 10, height: 10, background: s.colour, borderRadius: 2, flex: '0 0 10px' }} />
              <span className="mono">{s.label}</span>
            </div>
          ))}
        </div>
      )}
      {showStatus && (
        <div role="note" aria-label="Result status" style={{ ...BOX, position: 'absolute', left: 10, top: 10, padding: '4px 8px', fontSize: 11, color: 'var(--text-2)', display: 'flex', flexDirection: 'column', gap: 2, maxWidth: '45%' }}>
          {tags.length > 0 && <div style={{ display: 'flex', alignItems: 'center', whiteSpace: 'nowrap' }}><span>{`DC ${rail}`}</span>{tags.map((t) => <Tag key={t} text={t} />)}</div>}
          {retTags.length > 0 && <div style={{ display: 'flex', alignItems: 'center', whiteSpace: 'nowrap' }}><span>GND return</span>{retTags.map((t) => <Tag key={t} text={t} />)}</div>}
          {v.show.return && st?.return_error && <div style={{ color: 'var(--warn)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={st.return_error}>{`GND return not solved: ${st.return_error}`}</div>}
          {v.show.return && v.returnMode === 'all' && <CombinedNote combined={v.combined} error={v.combinedError} stale={v.combinedStale ?? []} source={overlay.returnSource} ownVias={overlay.viaNote !== null} />}
        </div>
      )}
      {size && !contextLost && <HoverTip setter={setTip} w={size.w} h={size.h} />}
      {note && (
        <div role="status" aria-label="3D view status" style={{
          ...BOX, position: 'absolute', top: 28, left: '50%', transform: 'translateX(-50%)', padding: '4px 10px', whiteSpace: 'nowrap',
          color: '#AEB5BF', fontSize: 11.5, display: 'flex', alignItems: 'center', gap: 10, maxWidth: 'calc(100% - 40px)',
        }} onPointerDown={(e) => e.stopPropagation()}>{/* no orbit from here: its pointer capture would take the Run DC click */}
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0 }} title={note.text}>{note.text}</span>
          {note.run && <button type="button" className="btn" style={{ height: 20, padding: '0 8px', flex: '0 0 auto' }} disabled={running} onClick={runDc}>Run DC</button>}
        </div>
      )}
      {glError === null && (
        <div role="toolbar" aria-label="3D camera" data-nowrap style={{ ...BOX, position: 'absolute', left: 10, bottom: 10, display: 'flex', gap: 2, padding: 2, whiteSpace: 'nowrap' }}
          title="Drag: orbit · Shift or middle drag: pan · Wheel: zoom at the cursor"
          onPointerDown={(e) => e.stopPropagation()}>
          {([['home', 'Home'], ['top', 'Top'], ['front', 'Front'], ['iso', 'Iso']] as const).map(([k, label]) => (
            <button key={k} type="button" className="seg" disabled={!box.current} onClick={() => view(k)}>{label}</button>
          ))}
          <span style={{ width: 1, background: 'var(--line)', margin: '2px 4px' }} />
          <button type="button" className="seg" disabled={!box.current} onClick={() => { void savePng() }}>Save PNG</button>
        </div>
      )}
    </div>
  )
}

/** The camera toolbar, notes and their buttons over the canvas: no hover or pick through them. With pointer capture the
 * target may be the view itself, never one of these. */
const onControls = (t: EventTarget) => !!(t as HTMLElement).closest?.('button, input, [role=toolbar], [role=status], [role=note]')

/** The hover tooltip: its own state, so a pointer move re-renders only it (not the tab, not the canvas). */
function HoverTip({ setter, w, h }: { setter: React.MutableRefObject<(t: Tip | null) => void>; w: number; h: number }) {
  const [tip, set] = useState<Tip | null>(null)
  useLayoutEffect(() => {
    setter.current = set
    return () => { setter.current = () => {} }
  }, [setter])
  return tip && <Tooltip sx={tip.sx} sy={tip.sy} w={w} h={h} title={tip.title} colour={tip.colour} lines={tip.lines} />
}

/** Return "all rails": which rails' returns are added, which are left out and why. */
function CombinedNote({ combined, error, stale, source, ownVias }: { combined: GndCombined | null; error?: string; stale: string[]; source: ReturnSource; ownVias: boolean }) {
  // stale results are never added (spec §6.2: rails that have a current, not stale, return result)
  const staleText = stale.map((r) => `${r} (stale: re-run)`)
  if (error) {
    const text = `GND return of all rails: ${error}${staleText.length ? ` · left out: ${staleText.join('; ')}` : ''}`
    return <div style={{ color: 'var(--warn)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={text}>{text}</div>
  }
  if (!combined) return <div style={{ whiteSpace: 'nowrap' }}>GND return of all rails: loading…</div>
  const left = [...combined.skipped.map((s) => `${s.rail} (${s.reason})`), ...staleText].join('; ')
  return (
    <div style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={left ? `Left out: ${left}` : undefined}>
      {`GND return of all rails: ${combined.included.join(', ') || 'none'}${left ? ` · left out: ${left}` : ''}${source === 'mixed' ? ' · some layers show this rail only' : ''}${ownVias ? " · vias: this rail's own return" : ''}`}
    </div>
  )
}

/** The legend, via legend and labels as on screen, onto the 2D context of the saved image (CSS px). */
function drawOverlay(c: CanvasRenderingContext2D, o: {
  size: { w: number; h: number }; overlay: Overlay; labelPos: Map<string, [number, number] | null>; lut: Uint8Array; caption: string
  stale: boolean; legendH: number
}) {
  const { w } = o.size
  c.textBaseline = 'middle'
  c.font = '10.5px "JetBrains Mono", monospace'
  // labels
  for (const g of o.overlay.gaps) {
    const p = o.labelPos.get(`gap:${g.upper}`)
    if (!p) continue
    c.fillStyle = g.amber ? THEME.warn : '#AEB5BF'
    c.fillText(g.text, p[0] + 12, p[1])
  }
  c.textAlign = 'center'
  for (const l of o.overlay.vias) {
    const p = o.labelPos.get(`via:${l.name}`)
    if (!p) continue
    c.fillStyle = l.over ? THEME.failText : THEME.text
    c.fillText(l.text, p[0], p[1] - 13)
  }
  for (const l of o.overlay.loops) {
    const p = o.labelPos.get(`loop:${l.name}`)
    if (!p) continue
    c.fillStyle = l.fallback ? THEME.warn : '#AEB5BF'
    c.fillText(l.text, p[0], p[1] - 13)
  }
  c.textAlign = 'left'
  let y = 28
  const panel = (x: number, top: number, bw: number, bh: number) => {
    c.fillStyle = 'rgba(19,21,24,.86)'; c.fillRect(x, top, bw, bh)
    c.strokeStyle = '#2B2F36'; c.strokeRect(x + 0.5, top + 0.5, bw - 1, bh - 1)
  }
  const s = o.overlay.scale
  if (s) {
    const bw = 120, x = w - 10 - bw, bar = o.legendH - 62
    panel(x, y, bw, o.legendH)
    c.font = '11px Inter, sans-serif'; c.fillStyle = '#9AA2AD'
    c.fillText(o.stale ? '|J| [A/mm]  STALE' : '|J| [A/mm]', x + 10, y + 16)
    const grad = c.createLinearGradient(0, y + 30 + bar, 0, y + 30)
    for (let i = 0; i <= 16; i++) {
      const k = Math.round((i / 16) * 255) * 4
      grad.addColorStop(i / 16, `rgb(${o.lut[k]},${o.lut[k + 1]},${o.lut[k + 2]})`)
    }
    c.fillStyle = grad; c.fillRect(x + 10, y + 30, 12, bar)
    c.font = '10.5px "JetBrains Mono", monospace'; c.fillStyle = '#B8BEC7'
    for (const t of s.ticks) c.fillText(t.label, x + 28, y + 30 + (1 - t.t) * bar)
    c.font = '10.5px Inter, sans-serif'; c.fillStyle = '#7C848F'
    c.fillText(o.caption, x + 10, y + o.legendH - 12)
    y += o.legendH + 6
  }
  if (o.overlay.solvedVias) {
    const note = o.overlay.viaNote, dy = note ? 15 : 0
    const bw = note ? 170 : 140, x = w - 10 - bw, bh = 24 + dy + 15 * VIA_STEPS.length
    panel(x, y, bw, bh)
    c.font = '11px Inter, sans-serif'; c.fillStyle = '#9AA2AD'
    c.fillText('Via |I| / limit', x + 10, y + 13)
    if (note) { c.font = '10.5px Inter, sans-serif'; c.fillStyle = THEME.warn; c.fillText(note, x + 10, y + 28) }
    VIA_STEPS.forEach((st, i) => {
      const ry = y + 28 + dy + 15 * i
      c.fillStyle = st.colour; c.fillRect(x + 10, ry - 5, 10, 10)
      c.font = '10.5px "JetBrains Mono", monospace'; c.fillStyle = '#B8BEC7'
      c.fillText(st.label, x + 26, ry)
    })
  }
}
