import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import type { Footprint, GridInfo, LayerGeometry } from '../engine/types'
import { dcTags, isLive, isStale } from '../nets/status'
import { useApp, useAppStore } from '../store/context'
import type { DcResult, Tool } from '../store/store'
import { CLASS_COLOURS, CLASS_LABELS } from '../theme/classes'
import { layerColor, SILKSCREEN } from '../theme/layers'
import { fit, screenToWorld, STEP_ZOOM, WHEEL_BASE, worldToScreen, zoomAt, zoomLimits, type Box, type Camera } from './camera'
import { budgetToT, COLORMAPS, formatTick, scaleValues } from './colormaps'
import { drawDecor } from './decor'
import { pickPiece, pieceZ, shownPick, targetsByNet } from '../store/si'
import { siScene, traceLut } from './siDraw'
import { hitIndexFor, type Hit } from './hit'
import { buildLayerMesh, netIdsFor, type LayerMesh } from './mesh'
import { BoardRenderer, NET_HIDDEN } from './renderer'
import { sampleGrid } from './sample'
import {
  boardBox, buildNetColours, buildNetState, fitClear, fitInArea, fpBox, navSpace, normalisedBox, regionOfSelection, selectionBox, viewArea, zoneNets, type Area,
} from './view'
import { ContextMenu } from './overlays/ContextMenu'
import { Legend } from './overlays/Legend'
import { FindingMark } from './overlays/FindingMark'
import { SiLegend } from './overlays/SiLegend'
import { Measure } from './overlays/Measure'
import { Navigator, type NavHeat } from './overlays/Navigator'
import { RegionBox } from './overlays/RegionBox'
import { Probes, type ProbeMark } from './overlays/Probes'
import { Crosshair, Rulers } from './overlays/Rulers'
import { Tooltip, type TipLine } from './overlays/Tooltip'
import { ZoomControl } from './overlays/ZoomControl'

const HEAT_OPACITY = 0.85
const CLICK_SLOP_PX = 3
const HIT_TOL_PX = 4
const PAN_FRACTION = 0.1
const NAV_MIN_REL = 1.05
const VIA_COLOUR = '#D2D2D2'
const NO_LIMITS = { min: 1e-9, max: 1e9 }
const EMPTY: string[] = []
const EMPTY_GRID: GridInfo = { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1 }
const EMPTY_T = new Float32Array(1)

export const HINTS: Record<Tool, string> = {
  select: 'Wheel zoom · drag pan · click select · Shift add · double-click bus',
  probe: 'Click to place a probe · wheel zoom · middle-drag pan · S select',
  measure: 'Click two points to measure · wheel zoom · middle-drag pan · Esc cancel',
  region: 'Drag a box to view in 3D · wheel zoom · middle-drag pan · Esc cancel',
}

type Size = { w: number; h: number; dpr: number }
type Hover = { sx: number; sy: number; x: number; y: number; hit: Hit | null }
type Menu = { sx: number; sy: number; x: number; y: number; net: string | null }
type Drag = { id: number; button: number; sx: number; sy: number; cam: Camera; pan: boolean; moved: boolean; region?: [number, number] }
/** The Region tool's box in board mm, corners as dragged; `done` once released (the Open in 3D tag shows). */
type Region = { a: [number, number]; b: [number, number]; done: boolean }
type Heat =
  | { kind: 'none' }
  | { kind: 'hint'; text: string }
  | {
    kind: 'map'; layer: string; grid: GridInfo; t: Float32Array; ticks: { t: number; label: string }[]
    /**
     * Voltage drop with the contour on: the map's values and the DC budget in mV (the renderer's line), the budget's t
     * on the legend's scale and its label (the legend mark); else null.
     */
    contour: { values: Float32Array; level: number; t: number; label: string } | null
  }

const netOf = (h: Hit | null): string | null => (h && h.kind !== 'part' && h.net ? h.net : null)
/** The copper layer of a track, pad or zone hit; null for vias and parts. */
const layerOf = (h: Hit | null): string | null => (h && (h.kind === 'track' || h.kind === 'pad' || h.kind === 'zone') ? h.layer : null)
const inside = (b: Box, x: number, y: number) => x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1
const isUi = (t: EventTarget | null) => t instanceof Element && t.closest('[data-ui]') !== null

/** The map of the result for `layer` (drop in mV or |J| in A/mm), or undefined when the layer has none. */
function mapOf(r: DcResult, layer: string, j: boolean): Float32Array | undefined {
  const k = r.grid.layers.indexOf(layer)
  return k < 0 ? undefined : (j ? r.j : r.drop)[k]
}

/**
 * The board canvas: WebGL copper and heatmap, a 2-D layer for edge / silkscreen / outlines, and the DOM overlays.
 * KiCad-like interaction; camera, selection, tool, probes, cursor and hint live in the store.
 */
/** DEV only: count one rendered frame for the e2e tests' "frame rendered" wait. */
function devFrameDone() {
  const b = (window as unknown as { __emsolverBoard?: { frames: number } }).__emsolverBoard
  if (b) b.frames++
}

/** The smallest part around a point: what the rail setup takes a click on a trace across a part for. */
function partAt(footprints: Footprint[], x: number, y: number): string | undefined {
  const area = (f: Footprint) => (f.bbox_mm[2] - f.bbox_mm[0]) * (f.bbox_mm[3] - f.bbox_mm[1])
  return footprints.filter(({ bbox_mm: [x0, y0, x1, y1] }) => inside({ x0, y0, x1, y1 }, x, y)).sort((a, b) => area(a) - area(b))[0]?.ref
}

export function BoardView({ rendererFactory }: { rendererFactory?: (c: HTMLCanvasElement) => BoardRenderer }) {
  const store = useAppStore()
  const { project, geometry, classes, buses, view, camera, tool, selection, probes, dc, si, siColour, siPick } = useApp(useShallow((s) => ({
    project: s.project, geometry: s.geometry, classes: s.classes, buses: s.buses, view: s.view, camera: s.camera,
    tool: s.tool, selection: s.selection, probes: s.probes, dc: s.dc,
    // the Signal integrity tab shows the same board, coloured by its own result
    si: s.tab === 'si' ? s.siRun : null, siColour: s.siColour, siPick: s.siPick,
  })))
  const board = project?.board
  const layers = board?.layers ?? EMPTY
  const nets = board?.nets ?? EMPTY
  const footprints = board?.footprints

  const rootRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const decorRef = useRef<HTMLCanvasElement>(null)
  const rendererRef = useRef<BoardRenderer | null>(null)
  const drag = useRef<Drag | null>(null)
  const [glError, setGlError] = useState<string | null>(null)
  /** I13: the heat map is drawn reduced by this factor (longer than the GPU's texture limit); 1 when drawn whole. */
  const [heatScale, setHeatScale] = useState(1)
  const [size, setSize] = useState<Size | null>(null)
  const [hover, setHover] = useState<Hover | null>(null)
  const [measure, setMeasure] = useState<[number, number][]>([])
  const [menu, setMenu] = useState<Menu | null>(null)
  const [region, setRegion] = useState<Region | null>(null)
  const [dragging, setDragging] = useState(false)

  // ---- derived data ---------------------------------------------------------------------------------------------
  const loaded = Object.keys(geometry).length > 0
  const index = useMemo(() => (board && loaded ? hitIndexFor(geometry, board.footprints) : null), [geometry, board, loaded])
  const bbox = useMemo(() => boardBox(board, index), [board, index])
  const legendOn = si ? !!si.result : view.overlay !== 'none'
  const area: Area | null = size ? viewArea(size.w, size.h, legendOn) : null
  const fitZoom = bbox && area ? fit(bbox, area.w, area.h).zoom : null
  const limits = bbox && area ? zoomLimits(bbox, area.w, area.h) : NO_LIMITS
  // Review Focus 2: a result is drawn only on the geometry it was solved on.
  const result = dc.result && dc.forGeometry === geometry ? dc.result : undefined

  // Provenance (Global Constraint): every solved number on screen sits next to its convergence state.
  const tags = dcTags({ stale: dc.stale, live: dc.live, result })

  const netIds = useMemo(() => netIdsFor(nets), [nets])
  const meshes = useMemo(() => {
    const out: Record<string, LayerMesh> = {}
    for (const l of layers) if (geometry[l]) out[l] = buildLayerMesh(geometry[l], netIds)
    return out
  }, [geometry, netIds, layers])
  const zoneNet = useMemo(() => zoneNets(geometry), [geometry])
  const netState = useMemo(() => buildNetState(nets, selection, zoneNet, view.dimUnselected), [nets, selection, zoneNet, view.dimUnselected])
  const netColours = useMemo(() => (view.traceColour === 'class' ? buildNetColours(nets, classes) : null), [view.traceColour, nets, classes])
  const lut = COLORMAPS[view.colormap]

  const heat = useMemo((): Heat => {
    if (si || view.overlay === 'none') return { kind: 'none' }
    if (!dc.result) return { kind: 'hint', text: 'No DC result · Run to compute one' }
    if (!result) return { kind: 'hint', text: 'Result is from an earlier load of the board · run DC again' }
    const map = mapOf(result, view.activeLayer, view.overlay === 'j')
    const sc = map ? scaleValues(map, view.scale) : null
    if (!sc || !sc.ticks.length) return { kind: 'hint', text: `No result on ${view.activeLayer}` }
    // Threshold contour at the rail's DC budget (the drop map is in mV): the renderer draws it on the drop values, so it
    // agrees with the cursor readout on any scale (R39); the legend marks it through its own scale.
    const budgetMv = result.budget_v * 1000
    const ct = view.overlay === 'drop' && view.contour ? budgetToT(budgetMv, sc) : null
    // R9: the map is the rail's drop alone; with the GND return in the budget the contour is where the rail drop alone
    // reaches the budget, and its mark says so (`25.5 mV budget` over `(rail)`; the per-load totals are in Loads)
    const railPart = result.budget_mode === 'rail+return' ? ' (rail)' : ''
    const contour = ct === null || !map ? null : { values: map, level: budgetMv, t: ct, label: `${formatTick(budgetMv)} mV budget${railPart}` }
    return { kind: 'map', layer: view.activeLayer, grid: result.grid, t: sc.t, ticks: sc.ticks, contour }
  }, [view.overlay, view.activeLayer, view.scale, view.contour, dc.result, result, !!si])
  const siResult = si?.result && si.forGeometry === geometry ? si.result : undefined
  const siLut = useMemo(() => traceLut(lut), [lut])
  const siShown = useMemo(() => (siResult ? siScene(siResult, si?.forSpec, siColour, siLut) : null), [siResult, si?.forSpec, siColour, siLut])
  const siAt = shownPick(siResult, siPick, selection.nets)
  const siPiece = siAt ? siResult!.nets.find((n) => n.net === siAt.net)?.pieces[siAt.piece] ?? null : null
  const navHeat = useMemo((): NavHeat | null => (heat.kind === 'map' ? { grid: heat.grid, t: heat.t, lut, opacity: HEAT_OPACITY } : null), [heat, lut])
  // The layers whose tracks and pads are drawn above the shown heatmap, front to back (F.Cu first): hits take them
  // first, in draw order (R35); none without a map or with traces over the heatmap off.
  const heatShown = heat.kind === 'map' && view.visible[view.activeLayer] !== false
  const above = useMemo(
    () => (heatShown && view.tracesOverHeat ? layers.filter((l) => l !== view.activeLayer && view.visible[l] !== false) : EMPTY),
    [heatShown, view.tracesOverHeat, view.activeLayer, view.visible, layers],
  )

  // Everything the rAF frame, native listeners and pointer handlers read; refreshed after every commit.
  const live = useRef({ size, area, limits, bbox, legendOn, above })
  const decor = useRef<Omit<Parameters<typeof drawDecor>[1], 'cam' | 'w' | 'h' | 'dpr'> | null>(null)

  // ---- rendering: one frame per animation frame, only when something changed -------------------------------------
  const raf = useRef(0)
  const dirty = useRef(false)
  const frame = useCallback(() => {
    raf.current = 0
    if (!dirty.current) return
    dirty.current = false
    const cam = store.getState().camera
    const sz = live.current.size
    if (!cam || !sz || sz.w <= 0 || sz.h <= 0) return
    rendererRef.current?.render(cam, sz.w, sz.h, sz.dpr)
    if (import.meta.env.DEV) devFrameDone()
    const ctx = decorRef.current?.getContext('2d')
    if (ctx && decor.current) drawDecor(ctx, { ...decor.current, cam, w: sz.w, h: sz.h, dpr: sz.dpr })
  }, [store])
  // DEV only (Playwright): `frames` counts rendered frames, `idle()` is true when no frame is pending.
  useEffect(() => {
    if (!import.meta.env.DEV) return
    const w = window as unknown as { __emsolverBoard?: { frames: number; idle: () => boolean } }
    w.__emsolverBoard = { frames: 0, idle: () => !dirty.current && !raf.current }
    return () => { delete w.__emsolverBoard }
  }, [])
  const invalidate = useCallback(() => {
    dirty.current = true
    if (!raf.current) raf.current = requestAnimationFrame(frame)
  }, [frame])

  useLayoutEffect(() => {
    const c = canvasRef.current
    if (!c) return
    try {
      rendererRef.current = (rendererFactory ?? ((x: HTMLCanvasElement) => new BoardRenderer(x)))(c)
      setGlError(null)
    } catch (e) {
      setGlError(e instanceof Error ? e.message : String(e))
    }
    return () => {
      cancelAnimationFrame(raf.current)
      raf.current = 0
      rendererRef.current?.dispose()
      rendererRef.current = null
    }
    // The renderer lives as long as the canvas; a new rendererFactory prop is not picked up.
  }, [])

  useLayoutEffect(() => {
    const el = rootRef.current
    if (!el) return
    const measureView = () => {
      const w = el.clientWidth, h = el.clientHeight, dpr = window.devicePixelRatio || 1
      for (const c of [canvasRef.current, decorRef.current]) {
        if (!c) continue
        const bw = Math.max(1, Math.round(w * dpr)), bh = Math.max(1, Math.round(h * dpr))
        if (c.width !== bw) c.width = bw
        if (c.height !== bh) c.height = bh
      }
      setSize((s) => (s && s.w === w && s.h === h && s.dpr === dpr ? s : { w, h, dpr }))
    }
    measureView()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measureView)
    ro?.observe(el)
    window.addEventListener('resize', measureView) // devicePixelRatio changes (browser zoom, other monitor)
    return () => { ro?.disconnect(); window.removeEventListener('resize', measureView) }
  }, [])

  const hoverPart = tool === 'select' && hover?.hit?.kind === 'part' ? footprints?.find((f) => f.ref === (hover.hit as { ref: string }).ref) : undefined
  useLayoutEffect(() => {
    live.current = { size, area, limits, bbox, legendOn, above }
    decor.current = {
      outline: board?.outline_mm ?? [],
      footprints: footprints ?? [],
      silk: view.silk,
      dim: view.dimUnselected && (selection.nets.length > 0 || selection.zones.length > 0),
      selParts: selection.parts.flatMap((r) => { const f = footprints?.find((x) => x.ref === r); return f ? [fpBox(f)] : [] }),
      priorityRefs: hoverPart ? [...selection.parts, hoverPart.ref] : selection.parts,
      selZones: selection.zones.flatMap((id) => { const r = zoneRings(geometry, id); return r ? [r] : [] }),
      si: siShown && { scene: siShown, layers, visible: view.visible, active: view.activeLayer, pick: siPiece },
      hoverBox: hoverPart && !selection.parts.includes(hoverPart.ref) ? fpBox(hoverPart) : null,
      hoverRings: tool === 'select' && hover?.hit?.kind === 'zone' && !selection.zones.includes(hover.hit.id) ? zoneRings(geometry, hover.hit.id) : null,
    }
  })

  // ---- renderer feed: each upload runs only when its inputs change --------------------------------------------------
  useEffect(() => {
    const r = rendererRef.current
    if (!r) return
    r.setLayers(meshes, [...layers].reverse()) // back to front: B.Cu ... F.Cu (R17)
    r.setOutline(board?.outline_mm ?? [])
    invalidate()
  }, [meshes, layers, board, invalidate])

  useEffect(() => {
    const r = rendererRef.current
    if (!r) return
    for (const l of layers) r.setLayerStyle(l, { visible: view.visible[l] ?? true })
    r.setActiveLayer(view.activeLayer || null)
    // Traces over the heatmap: every other layer, back to front, goes above the map (R35); none keeps them under it.
    r.setOverlayLayers(view.tracesOverHeat ? [...layers].reverse().filter((l) => l !== view.activeLayer) : [])
    invalidate()
  }, [layers, view.visible, view.activeLayer, view.tracesOverHeat, invalidate])

  useEffect(() => { rendererRef.current?.setNetState(netState); invalidate() }, [netState, invalidate])
  useEffect(() => { rendererRef.current?.setNetColors(netColours); invalidate() }, [netColours, invalidate])

  useEffect(() => {
    const r = rendererRef.current
    if (!r) return
    const c = heat.kind === 'map' ? heat.contour : null
    if (heat.kind === 'map') r.setHeatmap(heat.layer, heat.grid, heat.t, lut, HEAT_OPACITY, c && { values: c.values, level: c.level })
    else r.setHeatmap(null, EMPTY_GRID, EMPTY_T, lut, 0, null)
    setHeatScale(heat.kind === 'map' ? r.heatDownsample() : 1)
    invalidate()
  }, [heat, lut, invalidate])

  const hoverKey = hover?.hit ? (hover.hit.kind === 'part' ? `p:${hover.hit.ref}` : hover.hit.kind === 'zone' ? `z:${hover.hit.id}` : '') : ''
  useEffect(invalidate, [camera, size, view.silk, view.dimUnselected, selection, hoverKey, tool, board, siShown, siPiece, view.visible, view.activeLayer, invalidate])

  // Fit once the board's geometry and the view size are known (the store clears the camera on open). A view that is
  // still exactly the last fit stays fitted when the legend appears or goes, or the view is resized.
  const fitted = useRef<Camera | null>(null)
  useEffect(() => {
    if (!loaded || !bbox || !size || size.w <= 0 || size.h <= 0) return
    if (camera && camera !== fitted.current) return
    const c = fitInArea(bbox, size.w, size.h, viewArea(size.w, size.h, legendOn))
    if (camera && c.zoom === camera.zoom && c.cx === camera.cx && c.cy === camera.cy) return
    fitted.current = c
    store.getState().setCamera(c)
  }, [camera, loaded, bbox, size, legendOn, store])

  useEffect(() => {
    store.getState().setHint(HINTS[tool])
    if (tool !== 'region') setRegion(null)
  }, [tool, store])
  useEffect(() => () => { store.getState().setHint(''); store.getState().setCursor(null) }, [store])

  // ---- camera operations ------------------------------------------------------------------------------------------
  const setCam = useCallback((c: Camera) => store.getState().setCamera(c), [store])
  const zoomBy = useCallback((f: number, sx?: number, sy?: number) => {
    const cam = store.getState().camera, { size: sz, area: a, limits: lim } = live.current
    if (!cam || !sz || !a) return
    setCam(zoomAt(cam, sx ?? a.x + a.w / 2, sy ?? a.y + a.h / 2, f, sz.w, sz.h, lim))
  }, [store, setCam])
  const zoomToBox = useCallback((b: Box | null) => {
    const { size: sz, area: a, limits: lim } = live.current
    if (b && sz && a) setCam(fitInArea(b, sz.w, sz.h, a, lim))
  }, [setCam])
  /** (x, y) mm in the middle of the view area, which is `widthMm` wide (clamped to the zoom limits). */
  const centreAt = useCallback((x: number, y: number, widthMm: number) => {
    const { size: sz, area: a, limits: lim } = live.current
    if (!sz || !a || !(widthMm > 0)) return
    const zoom = Math.min(lim.max, Math.max(lim.min, a.w / widthMm))
    setCam({ zoom, cx: x - (a.x + a.w / 2 - sz.w / 2) / zoom, cy: y - (a.y + a.h / 2 - sz.h / 2) / zoom })
  }, [setCam])
  const fitBoard = useCallback(() => {
    const { size: sz, area: a, bbox: b } = live.current
    if (!b || !sz || !a) return
    fitted.current = fitInArea(b, sz.w, sz.h, a)
    setCam(fitted.current)
  }, [setCam])
  // Zoom requests from outside the view (net tree, R22) take the same paths as Home, + / - and Z. A request stays
  // pending in the store until this view is mounted and sized (R25), then is applied once and consumed.
  const zoomRequest = useApp((s) => s.zoomRequest)
  useEffect(() => {
    if (!zoomRequest || !size || size.w <= 0 || size.h <= 0) return
    const t = zoomRequest.target
    if ((t.kind === 'in' || t.kind === 'out') && !camera) return
    if (t.kind === 'fit' && !bbox) return
    store.getState().consumeZoom(zoomRequest.seq)
    switch (t.kind) {
      case 'box': {
        const a = live.current.area, sel = store.getState().selection.parts
        if (!a || !bbox) break
        const keep = (footprints ?? []).filter((f) => sel.includes(f.ref)).map(fpBox).filter((k) => inside(t.box, k.x0, k.y0) && inside(t.box, k.x1, k.y1))
        setCam(fitClear(t.box, keep, size.w, size.h, a, live.current.limits, navSpace(bbox)))
        break
      }
      case 'center': centreAt(t.x, t.y, t.widthMm); break
      case 'fit': fitBoard(); break
      case 'in': zoomBy(STEP_ZOOM); break
      case 'out': zoomBy(1 / STEP_ZOOM); break
      case 'selection': zoomToBox(selectionBox(store.getState().selection, index, footprints ?? [])); break
    }
  }, [zoomRequest, size, camera, bbox, setCam, zoomToBox, centreAt, fitBoard, zoomBy, store, index, footprints])
  // The status bar shows the zoom relative to this fit.
  useEffect(() => { store.getState().setFitZoom(fitZoom) }, [fitZoom, store])
  const centreOn = useCallback((x: number, y: number) => {
    const cam = store.getState().camera, { size: sz, area: a } = live.current
    if (cam && sz && a) setCam({ ...cam, cx: x - (a.x + a.w / 2 - sz.w / 2) / cam.zoom, cy: y - (a.y + a.h / 2 - sz.h / 2) / cam.zoom })
  }, [store, setCam])

  useEffect(() => {
    const el = rootRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      setMenu(null)
      const cam = store.getState().camera, { size: sz, limits: lim } = live.current
      if (!cam || !sz) return
      const r = el.getBoundingClientRect()
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * sz.h : e.deltaY
      setCam(zoomAt(cam, e.clientX - r.left, e.clientY - r.top, WHEEL_BASE ** -dy, sz.w, sz.h, lim))
    }
    el.addEventListener('wheel', onWheel, { passive: false }) // passive listeners cannot preventDefault the page scroll
    return () => el.removeEventListener('wheel', onWheel)
  }, [store, setCam])

  // ---- pointer, keyboard, menu --------------------------------------------------------------------------------------
  const local = (e: { clientX: number; clientY: number }): [number, number] => {
    const r = rootRef.current!.getBoundingClientRect()
    return [e.clientX - r.left, e.clientY - r.top]
  }
  // Handlers read tool, layer and camera from the store, never from a possibly stale render.
  const pick = (sx: number, sy: number) => {
    const { camera: cam, view: v } = store.getState()
    if (!cam || !size) return null
    const [x, y] = screenToWorld(cam, size.w, size.h, sx, sy)
    // Parts are hittable on any active layer when their (outer) side is visible. A hidden active layer gives no copper hit.
    // Over a heatmap, the layers drawn above it are hit first (traces over the heatmap).
    const partSides = ['F.Cu', 'B.Cu'].filter((l) => v.visible[l] !== false)
    // I9: nets the state texture hides (Isolate) take no hit; the hit goes to the visible copper under them
    const hidden = (net: string) => netState[netIds.get(net) ?? 0] === NET_HIDDEN
    const h = index?.hit(v.activeLayer, x, y, HIT_TOL_PX / cam.zoom, { partSides, above: live.current.above, hidden }) ?? null
    const hit = v.visible[v.activeLayer] === false && h?.kind !== 'part' ? null : h
    return { x, y, layer: v.activeLayer, hit }
  }

  const click = (sx: number, sy: number, add: boolean) => {
    const p = pick(sx, sy)
    if (!p) return
    const st = store.getState()
    if (st.tool === 'probe') {
      if (!bbox || inside(bbox, p.x, p.y)) st.addProbe(p.layer, p.x, p.y)
      return
    }
    if (st.tool === 'measure') {
      setMeasure((m) => (m.length >= 2 ? [[p.x, p.y]] : [...m, [p.x, p.y]]))
      return
    }
    const h = p.hit
    const part = !st.railSetupOpen || !h ? undefined : h.kind === 'pad' ? h.ref : partAt(st.project?.board.footprints ?? [], p.x, p.y)
    if (!h) { if (!add) { st.clearSelection(); st.pickSi(null) } return }
    if (st.tab === 'si') st.pickSi('net' in h ? h.net : null, { x: p.x, y: p.y, layer: 'layer' in h ? h.layer : p.layer })
    if (h.kind === 'part') st.select('part', h.ref, { add })
    else if (h.kind === 'zone') st.select('zone', h.id, { add, part })
    else if (h.kind === 'via' && !st.railSetupOpen) { // the rail setup asks for its net, or the part it is under
      // R29: a via selects itself and its net; Shift adds both, and never toggles an already selected net off
      st.select('via', String(h.index), { add })
      if (!store.getState().selection.nets.includes(h.net)) st.select('net', h.net, { add: true })
    } else if (h.net) st.select('net', h.net, { add, part })
    else if (h.kind === 'pad') st.select('part', h.ref, { add })
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const t = e.target as HTMLElement
    if (t.closest?.('input, select, textarea, [contenteditable="true"]') || e.ctrlKey || e.metaKey || e.altKey) return
    const st = store.getState()
    const sz = live.current.size
    const cam = st.camera
    switch (e.key) {
      case 'Home': case 'f': case 'F': fitBoard(); break
      case '+': case '=': zoomBy(STEP_ZOOM); break
      case '-': case '_': case '−': zoomBy(1 / STEP_ZOOM); break
      case 'z': case 'Z': zoomToBox(selectionBox(st.selection, index, footprints ?? [])); break
      case 'Escape': {
        st.clearSelection(); setMeasure([]); setMenu(null); setRegion(null)
        const d = drag.current
        if (d?.region) { // a region drag in progress ends here: the next pointer move must not draw the box again
          drag.current = null
          if (rootRef.current) capture(rootRef.current, d.id, false)
        }
        break
      }
      case 's': case 'S': st.setTool('select'); setMeasure([]); break
      case 'p': case 'P': st.setTool('probe'); setMeasure([]); break
      case 'm': case 'M': st.setTool('measure'); break
      case 'r': case 'R': st.setTool('region'); setMeasure([]); break
      case 'ArrowLeft': case 'ArrowRight': case 'ArrowUp': case 'ArrowDown': {
        if (!cam || !sz) return
        const dx = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0
        const dy = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0
        setCam({ ...cam, cx: cam.cx + (dx * PAN_FRACTION * sz.w) / cam.zoom, cy: cam.cy + (dy * PAN_FRACTION * sz.h) / cam.zoom })
        break
      }
      default: return
    }
    e.preventDefault()
  }

  const onPointerDown = (e: React.PointerEvent) => {
    if (isUi(e.target)) return
    rootRef.current?.focus({ preventScroll: true })
    setMenu(null)
    const cam = store.getState().camera
    if ((e.button !== 0 && e.button !== 1) || !cam) return
    const [sx, sy] = local(e)
    const regionTool = e.button === 0 && store.getState().tool === 'region'
    const start = regionTool && size ? screenToWorld(cam, size.w, size.h, sx, sy) : null
    drag.current = {
      id: e.pointerId, button: e.button, sx, sy, cam, pan: e.button === 1 || store.getState().tool === 'select', moved: false,
      ...(start ? { region: start } : {}),
    }
    if (e.button === 1) e.preventDefault() // no autoscroll
    capture(e.currentTarget as HTMLElement, e.pointerId, true)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    const [sx, sy] = local(e)
    const d = drag.current
    if (d && d.id === e.pointerId) {
      if (!d.moved && Math.hypot(sx - d.sx, sy - d.sy) > CLICK_SLOP_PX) {
        d.moved = true
        if (d.pan) { setDragging(true); setHover(null) }
      }
      if (d.moved && d.region && size) setRegion({ a: d.region, b: screenToWorld(d.cam, size.w, size.h, sx, sy), done: false })
      if (d.moved && d.pan) {
        setCam({ ...d.cam, cx: d.cam.cx - (sx - d.sx) / d.cam.zoom, cy: d.cam.cy - (sy - d.sy) / d.cam.zoom })
        return
      }
    }
    if (isUi(e.target)) { setHover(null); return }
    const p = pick(sx, sy)
    if (!p) return
    setHover({ sx, sy, x: p.x, y: p.y, hit: p.hit })
    const net = netOf(p.hit)
    const on = layerOf(p.hit)
    store.getState().setCursor({ x: p.x, y: p.y, layer: p.layer, ...(net ? { net } : {}), ...(net && on && on !== p.layer ? { netLayer: on } : {}) })
  }

  const endDrag = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d || d.id !== e.pointerId) return null
    drag.current = null
    capture(e.currentTarget as HTMLElement, e.pointerId, false)
    if (d.moved && d.pan) setDragging(false)
    return d
  }
  const onPointerUp = (e: React.PointerEvent) => {
    const d = endDrag(e)
    if (d?.region) {
      // a release with no area (a click, or a drag along one axis) leaves no box
      setRegion((r) => (r && d.moved && normalisedBox(r.a, r.b) ? { ...r, done: true } : null))
      return
    }
    if (!d || d.moved || d.button !== 0) return
    const [sx, sy] = local(e)
    click(sx, sy, e.shiftKey)
  }

  const onPointerLeave = () => {
    if (drag.current) return
    setHover(null)
    store.getState().setCursor(null)
  }

  const onDoubleClick = (e: React.MouseEvent) => {
    if (isUi(e.target) || store.getState().tool !== 'select') return
    const [sx, sy] = local(e)
    const p = pick(sx, sy)
    if (!p) return
    const st = store.getState()
    if (p.hit?.kind === 'track' && p.hit.net) {
      const net = p.hit.net
      const bus = buses.find((b) => b.nets.includes(net))
      // The clicks before a dblclick already ran select(), and `add` toggles: so never toggle here. Shift unions the bus
      // (selectBus's add is a union); a plain double-click replaces the selection.
      if (bus) st.selectBus(bus.name, { add: e.shiftKey })
      else if (!e.shiftKey) st.select('net', net)
      else if (!st.selection.nets.includes(net)) st.select('net', net, { add: true })
      return
    }
    zoomBy(2, sx, sy)
  }

  const onContextMenu = (e: React.MouseEvent) => {
    e.preventDefault() // never the browser menu
    if (isUi(e.target)) return
    const [sx, sy] = local(e)
    const p = pick(sx, sy)
    if (p) setMenu({ sx, sy, x: p.x, y: p.y, net: netOf(p.hit) })
  }

  const selRegion = menu ? regionOfSelection(selection, index, footprints ?? [], geometry) : null
  const menuItems = menu ? [
    { label: 'Highlight net', disabled: !menu.net, onSelect: () => { const st = store.getState(); st.select('net', menu.net!); st.setIsolate(false) } },
    { label: 'Isolate net', disabled: !menu.net, onSelect: () => { const st = store.getState(); st.select('net', menu.net!); st.setIsolate(true) } },
    { label: 'Zoom to net', disabled: !menu.net || !index?.netBox(menu.net), onSelect: () => zoomToBox(index?.netBox(menu.net!) ?? null) },
    {
      label: '3D view of selection',
      disabled: !selRegion,
      onSelect: () => { if (selRegion) store.getState().openRegionIn3d(selRegion) },
    },
    {
      label: 'Copy coordinates',
      onSelect: () => {
        const text = `${menu.x.toFixed(3)}, ${menu.y.toFixed(3)} mm`
        const cb = typeof navigator === 'undefined' ? undefined : navigator.clipboard
        cb?.writeText(text).catch(() => {})
      },
    },
  ] : []

  // ---- overlay content -----------------------------------------------------------------------------------------
  const toScreen = (x: number, y: number): [number, number] => (camera && size ? worldToScreen(camera, size.w, size.h, x, y) : [0, 0])

  const probeMarks: ProbeMark[] = probes.map((p, i) => {
    let val = ''
    let solved = false
    if (result) {
      const map = mapOf(result, p.layer, view.overlay === 'j')
      const v = map ? sampleGrid(result.grid, map, p.x, p.y) : null
      solved = !!map && v !== null
      val = !map ? 'no result' : v === null ? 'off Cu' : view.overlay === 'j' ? `${v.toFixed(2)} A/mm` : `${v.toFixed(1)} mV`
    }
    return { id: p.id, x: p.x, y: p.y, label: val ? `P${i + 1} ${val}` : `P${i + 1}`, tags: solved ? tags : [] }
  })

  const tip = hover?.hit && !dragging && !menu ? describe(hover.hit, hover.x, hover.y) : null
  function describe(h: Hit, x: number, y: number) {
    const clsOf = (net: string) => classes.find((c) => c.net === net)?.cls
    const layerLabel = (l: string) => { const i = layers.indexOf(l); return i < 0 ? l : `L${i + 1} ${l}` }
    let title: string, kind: string, layer: string, colour: string, cls: string | undefined
    if (h.kind === 'part') {
      const f = footprints?.find((p) => p.ref === h.ref)
      title = f ? `${f.ref} · ${f.value}` : h.ref
      kind = 'Footprint'; layer = layerLabel(f?.layer ?? ''); colour = SILKSCREEN
    } else {
      title = h.net || '(no net)'
      const c = clsOf(h.net)
      cls = c ? CLASS_LABELS[c] : undefined
      if (h.kind === 'via') {
        const v = geometry[view.activeLayer]?.vias[h.index]
        kind = 'Via'; layer = v ? `${v.layers[0]}–${v.layers[1]}` : view.activeLayer; colour = VIA_COLOUR
      } else {
        kind = h.kind === 'track' ? 'Track' : h.kind === 'zone' ? 'Zone' : `Pad ${h.ref}.${h.number}`
        layer = layerLabel(h.layer); colour = layerColor(h.layer)
      }
      if (view.traceColour === 'class' && c) colour = CLASS_COLOURS[c]
    }
    const lines: TipLine[] = [[kind, layer, cls].filter(Boolean).join(' · ')]
    if (siResult && h.kind !== 'part') {
      const at = pickPiece(siResult, h.net, { x, y, layer: 'layer' in h ? h.layer : view.activeLayer })
      const t = targetsByNet(si?.forSpec).get(h.net)
      const z = at && h.kind === 'track' ? pieceZ(siResult.nets.find((n) => n.net === at.net)!.pieces[at.piece], t) : null
      if (z !== null) lines.push({ text: `${z.toFixed(1)} Ω${t ? ` · target ${t.ohm} Ω ±${t.tol_pct} %` : ''}`, tags: isStale(si!) ? ['STALE'] : [] })
    } else if (result && !si) {
      // the active layer's map under the pointer; over copper of another layer (drawn above the map) it names the layer
      const drop = mapOf(result, view.activeLayer, false), j = mapOf(result, view.activeLayer, true)
      const dv = drop ? sampleGrid(result.grid, drop, x, y) : null
      const jv = j ? sampleGrid(result.grid, j, x, y) : null
      const on = layerOf(h)
      const where = on && on !== view.activeLayer ? `${layerLabel(view.activeLayer)} · ` : ''
      if (dv !== null) lines.push({ text: `${where}${dv.toFixed(2)} mV drop${jv !== null ? ` · |J| ${jv.toFixed(2)} A/mm` : ''}`, tags })
    }
    return { title, colour, lines }
  }

  const pct = camera && fitZoom ? Math.round((camera.zoom / fitZoom) * 100) : 100
  const activeRings = useMemo(() => Object.values(geometry[view.activeLayer]?.nets ?? {}).flat(), [geometry, view.activeLayer])
  const cursorStyle = dragging ? 'grabbing' : tool === 'select' ? (hover?.hit ? 'pointer' : 'default') : 'crosshair'
  const ready = camera && size && size.w > 0

  return (
    <div ref={rootRef} role="application" aria-label="Board view" tabIndex={0}
      style={{ position: 'absolute', inset: 0, overflow: 'hidden', background: '#001023', outline: 'none', touchAction: 'none', cursor: cursorStyle }}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={(e) => { if (endDrag(e)?.region) setRegion((r) => (r?.done ? r : null)) /* an unfinished box goes with the drag */ }}
      onPointerLeave={onPointerLeave} onDoubleClick={onDoubleClick} onContextMenu={onContextMenu} onKeyDown={onKeyDown}>
      <canvas ref={canvasRef} data-layer="copper" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block' }} />
      <canvas ref={decorRef} data-layer="decor" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', display: 'block', pointerEvents: 'none' }} />
      {ready && hover && !dragging && !menu && <Crosshair sx={hover.sx} sy={hover.sy} w={size.w} h={size.h} />}
      {ready && <Probes probes={probeMarks} toScreen={toScreen} w={size.w} h={size.h} />}
      {ready && selection.mark && <FindingMark mark={selection.mark} toScreen={toScreen} w={size.w} h={size.h} />}
      {ready && measure.length > 0 && (
        <Measure a={measure[0]} b={measure[1] ?? (tool === 'measure' && hover ? [hover.x, hover.y] : null)} toScreen={toScreen} w={size.w} h={size.h} />
      )}
      {ready && region && normalisedBox(region.a, region.b) && (
        <RegionBox a={region.a} b={region.b} toScreen={toScreen} w={size.w} h={size.h}
          onOpen={region.done ? () => { const b = normalisedBox(region.a, region.b); setRegion(null); if (b) store.getState().openRegionIn3d(b) } : undefined} />
      )}
      {ready && <Rulers cam={camera} w={size.w} h={size.h} cursor={hover && !dragging ? hover : null} />}
      {heat.kind === 'map' && size && (
        <Legend title={view.overlay === 'j' ? '|J| [A/mm]' : 'Drop [mV]'} lut={lut} ticks={heat.ticks}
          caption={view.scale} stale={isStale(dc)} live={isLive(dc)} height={Math.max(130, Math.min(260, size.h - 90))} mark={heat.contour} />
      )}
      {siShown && size && <SiLegend legend={siShown.legend} lut={siLut} stale={isStale(si!)} live={isLive(si!)} />}
      {heat.kind === 'map' && heatScale > 1 && size && (
        // under the legend (the navigator and zoom control hold the bottom corners)
        <div role="note" aria-label="Heat map resolution" style={{
          position: 'absolute', right: 10, top: 28 + Math.max(130, Math.min(260, size.h - 90)) + 6, padding: '3px 8px', whiteSpace: 'nowrap', background: 'rgba(19,21,24,.86)',
          border: '1px solid #2B2F36', borderRadius: 4, color: '#E3B341', fontSize: 11, pointerEvents: 'none',
        }}>{`Map drawn at 1/${heatScale} resolution (GPU texture limit) · readouts use the full map`}</div>
      )}
      {glError ? <Pill text={`WebGL2 is not available: ${glError}`} />
        : !project ? <Pill text="No board loaded" />
          : si ? !siResult && <Pill text={si.result ? 'The result is from an earlier load of the board · run again' : project.si ? 'No signal integrity result · Run to compute one' : 'Set up the signals to check'} />
            : heat.kind === 'hint' && <Pill text={heat.text} />}
      {ready && bbox && area && pct > NAV_MIN_REL * 100 && (
        <Navigator box={bbox} outline={board?.outline_mm ?? []} rings={activeRings} colour={layerColor(view.activeLayer)} visible={view.visible[view.activeLayer] !== false}
          heat={navHeat} cam={camera} w={size.w} h={size.h} area={area} onCentre={centreOn} />
      )}
      {ready && <ZoomControl pct={pct} onOut={() => zoomBy(1 / STEP_ZOOM)} onIn={() => zoomBy(STEP_ZOOM)} onFit={fitBoard} />}
      {tip && size && <Tooltip sx={hover!.sx} sy={hover!.sy} w={size.w} h={size.h} title={tip.title} colour={tip.colour} lines={tip.lines} />}
      {menu && size && <ContextMenu sx={menu.sx} sy={menu.sy} w={size.w} h={size.h} items={menuItems} onClose={() => setMenu(null)} />}
    </div>
  )
}

/** Best-effort pointer capture: the browser throws for a pointer it no longer tracks; the drag works without it. */
function capture(el: HTMLElement, id: number, on: boolean): void {
  try {
    if (on) el.setPointerCapture?.(id)
    else if (el.hasPointerCapture?.(id)) el.releasePointerCapture(id)
  } catch { /* not capturable */ }
}

function zoneRings(geometry: Record<string, LayerGeometry>, id: string): [number, number][][] | null {
  const k = id.lastIndexOf('#')
  return k < 0 ? null : geometry[id.slice(0, k)]?.zones[Number(id.slice(k + 1))]?.rings ?? null
}

/** A short note centred under the top ruler. */
function Pill({ text }: { text: string }) {
  return (
    <div role="status" style={{
      position: 'absolute', top: 28, left: '50%', transform: 'translateX(-50%)', padding: '4px 10px', whiteSpace: 'nowrap',
      background: 'rgba(19,21,24,.86)', border: '1px solid #2B2F36', borderRadius: 4, color: '#AEB5BF', fontSize: 11.5, pointerEvents: 'none',
    }}>{text}</div>
  )
}
