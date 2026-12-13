// Playwright harness for BoardRenderer (dev server only, not part of the production build).
import { COLORMAPS, type ColormapName } from '../board/colormaps'
import type { LayerMesh } from '../board/mesh'
import { BoardRenderer } from '../board/renderer'

type Rect = { x0: number; y0: number; x1: number; y1: number; net: number }
type Scene = {
  /** `zones`: pour copper of the layer, after `rects` in the mesh (never drawn above the heatmap) */
  layers: { name: string; rects?: Rect[]; zones?: Rect[]; fill?: { n: number; net: number } }[]
  nNets: number
  active?: string | null
  vias?: { layer: string; x: number; y: number; r: number; net: number }[]
}
type Cam = { cx: number; cy: number; zoom: number; w: number; h: number; dpr: number }

function meshOf(rects: Rect[], zones: Rect[], vias: number[]): LayerMesh {
  const all = [...rects, ...zones]
  const positions = new Float32Array(all.length * 8)
  const netId = new Float32Array(all.length * 4)
  const indices = new Uint32Array(all.length * 6)
  all.forEach((r, i) => {
    positions.set([r.x0, r.y0, r.x1, r.y0, r.x1, r.y1, r.x0, r.y1], i * 8)
    netId.fill(r.net, i * 4, i * 4 + 4)
    indices.set([0, 1, 2, 0, 2, 3].map((k) => i * 4 + k), i * 6)
  })
  return { positions, netId, indices, signalCount: rects.length * 6, vias: new Float32Array(vias) }
}

const canvas = document.getElementById('c') as HTMLCanvasElement
let r = new BoardRenderer(canvas)
let cam: Cam = { cx: 0, cy: 0, zoom: 1, w: 100, h: 100, dpr: 1 }
let loseExt: WEBGL_lose_context | null = null

function render(c: Cam = cam) {
  cam = c
  canvas.style.width = `${c.w}px`
  canvas.style.height = `${c.h}px`
  r.render({ cx: c.cx, cy: c.cy, zoom: c.zoom }, c.w, c.h, c.dpr)
  return r.stats()
}

const h = {
  ready: true,
  load(scene: Scene, c: Cam) {
    const meshes: Record<string, LayerMesh> = {}
    for (const l of scene.layers) {
      let rects = l.rects ?? []
      if (l.fill) {
        // n tiny squares on a grid across 0..20 mm
        const side = Math.ceil(Math.sqrt(l.fill.n))
        const cell = 20 / side
        rects = Array.from({ length: l.fill.n }, (_, i) => {
          const x = (i % side) * cell
          const y = Math.floor(i / side) * cell
          return { x0: x, y0: y, x1: x + cell * 0.6, y1: y + cell * 0.6, net: l.fill!.net }
        })
      }
      const vias = (scene.vias ?? []).filter((v) => v.layer === l.name).flatMap((v) => [v.x, v.y, v.r, v.net])
      meshes[l.name] = meshOf(rects, l.zones ?? [], vias)
    }
    r.setLayers(meshes, scene.layers.map((l) => l.name))
    r.setOutline([[0, 0], [20, 0], [20, 20], [0, 20]])
    r.setActiveLayer(scene.active ?? null)
    r.setNetState(new Uint8Array(scene.nNets + 1))
    r.setOverlayLayers([])
    r.setHeatmap(null, { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1 }, new Float32Array(1), COLORMAPS.turbo, 0)
    return render(c)
  },
  render,
  style: (layer: string, s: { visible: boolean; color: string; alpha: number }) => r.setLayerStyle(layer, s),
  netState: (s: number[]) => r.setNetState(Uint8Array.from(s)),
  /** RGBA per net id (alpha 0 = keep the layer colour), or null for layer colours only. */
  netColors: (c: number[] | null) => r.setNetColors(c === null ? null : Uint8Array.from(c)),
  /**
   * `contour`: the level of the threshold contour in the unit of `values` (the map's values; default: `cells`), or null /
   * absent for none.
   */
  heatmap(o: {
    layer: string; x0: number; y0: number; h: number; nx: number; ny: number; cells: (number | null)[]; cmap: ColormapName; opacity: number
    contour?: number | null; values?: (number | null)[]
  }) {
    const arr = (a: (number | null)[]) => Float32Array.from(a, (v) => (v === null ? NaN : v))
    const t = arr(o.cells)
    const contour = o.contour === null || o.contour === undefined ? null : { values: arr(o.values ?? o.cells), level: o.contour }
    r.setHeatmap(o.layer, { x0_mm: o.x0, y0_mm: o.y0, h_mm: o.h, nx: o.nx, ny: o.ny }, t, COLORMAPS[o.cmap], o.opacity, contour)
  },
  clearHeatmap: () => r.setHeatmap(null, { x0_mm: 0, y0_mm: 0, h_mm: 1, nx: 1, ny: 1 }, new Float32Array(1), COLORMAPS.turbo, 0),
  /** The layers drawn above the heatmap (traces over the heatmap). */
  overlay: (names: string[]) => r.setOverlayLayers(names),
  lut: (cmap: ColormapName) => Array.from(COLORMAPS[cmap]),
  /** RGBA at device pixel (x, y) from the top-left of the canvas. */
  pixel(x: number, y: number): number[] {
    const gl = canvas.getContext('webgl2') as WebGL2RenderingContext
    const out = new Uint8Array(4)
    gl.readPixels(x, canvas.height - 1 - y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, out)
    return [...out]
  },
  size: () => [canvas.width, canvas.height],
  loseContext() {
    loseExt = (canvas.getContext('webgl2') as WebGL2RenderingContext).getExtension('WEBGL_lose_context')
    loseExt!.loseContext()
    return new Promise<void>((res) => setTimeout(res, 50))
  },
  restoreContext() {
    loseExt!.restoreContext()
    return new Promise<void>((res) => setTimeout(res, 200))
  },
  disposeAndCount() {
    r.dispose()
    const n = r.liveObjects()
    r = new BoardRenderer(document.createElement('canvas'))
    return n
  },
}
;(window as unknown as { __h: typeof h }).__h = h
