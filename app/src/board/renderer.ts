import earcut from 'earcut'
import type { GridInfo } from '../engine/types'
import { BOARD_BACKGROUND, layerColor } from '../theme/layers'
import type { Camera } from './camera'
import { downsampleGrid, HEAT_FILTER_GLSL, heatFactor, heatTexels, type HeatContour } from './heat'
import { ringsAtLeast, type LayerMesh } from './mesh'

export type LayerStyle = { visible: boolean; color: string; alpha: number }
/**
 * `passes`: what the last frame drew, in order: `outline`, `layer:<name>` (under the heatmap, or the plain layout),
 * `heat`, `over:<name>` (copper drawn above the heatmap) and its `edge:<name>`, `vias`.
 */
export type RenderStats = {
  drawCalls: number; triangles: number; passes: string[]
  /** Triangles per pass of the last frame. */
  passTriangles: Record<string, number>
  /** Line segments drawn (copper under 1 px over the heatmap, drawn as its outline). */
  lines: number
}

/** Net states for setNetState. */
export const NET_NORMAL = 0
export const NET_HIGHLIGHT = 1
export const NET_DIM = 2
export const NET_HIDDEN = 3

const OUTLINE_FILL = '#06182E'
const VIA_COLOR = '#D2D2D2'
const INACTIVE_ALPHA = 0.35
/**
 * Other layers' copper drawn above the heatmap: their KiCad colour lifted OVER_HEAT_LIFT toward white, at
 * OVER_HEAT_ALPHA so the map reads through, cased by a dark edge EDGE_PX CSS px wide (constant on screen) so the routing
 * stays legible at both ends of every colormap (R38).
 */
export const OVER_HEAT_ALPHA = 0.55
export const OVER_HEAT_LIFT = 0.25
const EDGE_PX = 1
/** The edge pass draws the copper this many times, offset EDGE_PX in directions 45 degrees apart. */
const EDGE_DIRS = 8
/**
 * I10: over the heatmap, copper thinner than EDGE_MIN_PX on screen gets no edge (it would be all casing and costs 8 more
 * draws of it), and copper thinner than BODY_MIN_PX is also drawn as its 1 px outline, so it never vanishes.
 */
const EDGE_MIN_PX = 1.5
const BODY_MIN_PX = 1
/** Threshold contour: width in CSS px (constant on screen at any zoom) and colour. */
const CONTOUR_PX = 1.5
const NET_TEX_W = 4096

const COMMON_VS = `#version 300 es
precision highp float;
precision highp int;
uniform vec2 u_center;
uniform float u_zoom;
uniform vec2 u_view;
uniform sampler2D u_state;
uniform int u_stateW;
uniform bool u_useState;
uniform sampler2D u_netColor;
uniform int u_colorW;
uniform bool u_useColor;
vec4 toClip(vec2 w) { return vec4((w.x - u_center.x) * u_zoom / (u_view.x * 0.5), -(w.y - u_center.y) * u_zoom / (u_view.y * 0.5), 0.0, 1.0); }
float netState(float id) {
  if (!u_useState) return 0.0;
  int i = int(id + 0.5);
  return floor(texelFetch(u_state, ivec2(i % u_stateW, i / u_stateW), 0).r * 255.0 + 0.5);
}
vec4 netColor(float id) {
  if (!u_useColor) return vec4(0.0);
  int i = int(id + 0.5);
  return texelFetch(u_netColor, ivec2(i % u_colorW, i / u_colorW), 0);
}
`

const SHADE_FS = `
vec3 shade(vec3 c, float s) {
  if (s > 2.5) discard;
  if (s > 1.5) return c * 0.25;
  if (s > 0.5) return c + (1.0 - c) * 0.45;
  return c;
}
`

// u_edgePx > 0: the edge pass, instance i offset u_edgePx CSS px in direction i x 45 degrees.
const COPPER_VS = `${COMMON_VS}
uniform float u_edgePx;
layout(location = 0) in vec2 a_pos;
layout(location = 1) in float a_net;
flat out float v_state;
flat out vec4 v_color;
void main() {
  v_state = netState(a_net);
  v_color = netColor(a_net);
  gl_Position = toClip(a_pos);
  if (u_edgePx > 0.0) {
    float a = float(gl_InstanceID) * ${(2 * Math.PI / EDGE_DIRS).toFixed(9)};
    gl_Position.xy += vec2(cos(a), sin(a)) * u_edgePx * 2.0 / u_view;
  }
}
`
// u_lift: mix toward white before the net state shading; u_edge: the dark edge (outside the copper, by the stencil).
const COPPER_FS = `#version 300 es
precision highp float;
uniform vec4 u_color;
uniform float u_lift;
uniform bool u_edge;
flat in float v_state;
flat in vec4 v_color;
out vec4 o;
${SHADE_FS}
void main() {
  vec3 base = v_color.a > 0.5 ? v_color.rgb : u_color.rgb;
  vec3 c = shade(base + (1.0 - base) * u_lift, v_state);
  o = u_edge ? vec4(0.0, 0.0, 0.0, v_state > 1.5 ? 0.3 : 0.75) : vec4(c, u_color.a);
}
`

const VIA_VS = `${COMMON_VS}
layout(location = 0) in vec2 a_corner;
layout(location = 1) in vec4 a_via;
flat out float v_state;
flat out vec4 v_color;
out vec2 v_uv;
void main() { v_state = netState(a_via.w); v_color = netColor(a_via.w); v_uv = a_corner; gl_Position = toClip(a_via.xy + a_corner * a_via.z); }
`
// A disc in the via colour (or its net's class colour) with a thin dark rim, so a via reads on any heat colour.
const VIA_FS = `#version 300 es
precision highp float;
uniform vec3 u_color;
flat in float v_state;
flat in vec4 v_color;
in vec2 v_uv;
out vec4 o;
${SHADE_FS}
void main() {
  float d = length(v_uv);
  float aa = max(fwidth(d), 1e-4);
  if (d > 1.0) discard;
  vec3 c = shade(v_color.a > 0.5 ? v_color.rgb : u_color, v_state);
  c = mix(c, c * 0.3, smoothstep(0.82 - aa, 0.82 + aa, d));
  o = vec4(c, 1.0 - smoothstep(1.0 - aa, 1.0, d));
}
`

const HEAT_VS = `${COMMON_VS}
uniform vec3 u_grid; // x0, y0, h
uniform vec2 u_n;    // nx, ny
out vec2 v_uv;
void main() {
  vec2 c = vec2(float(gl_VertexID & 1), float((gl_VertexID >> 1) & 1));
  v_uv = c;
  gl_Position = toClip(u_grid.xy + c * u_n * u_grid.z);
}
`
// NaN-aware bilinear heat (heat.ts: bilinearValid), the LUT applied after interpolation, and the threshold contour
// where the contour field crosses u_contour (< 0: none), u_lineW device px wide.
const HEAT_FS = `#version 300 es
precision highp float;
precision highp int;
uniform highp usampler2D u_heat;
uniform sampler2D u_lut;
uniform float u_opacity;
uniform vec2 u_n;
uniform float u_contour;
uniform float u_lineW;
in vec2 v_uv;
out vec4 o;
${HEAT_FILTER_GLSL}
void main() {
  vec2 sx = dFdx(v_uv) * u_n;
  vec2 sy = dFdy(v_uv) * u_n;
  float t, f;
  vec2 g;
  if (!heatAt(v_uv, t, f, g)) discard;
  vec3 c = texture(u_lut, vec2((t * 255.0 + 0.5) / 256.0, 0.5)).rgb;
  if (u_contour >= 0.0 && f >= 0.0) {
    float perPx = length(vec2(dot(g, sx), dot(g, sy)));
    float d = abs(f - u_contour) / max(perPx, 1e-7);
    float a = 1.0 - smoothstep(0.5 * u_lineW - 0.5, 0.5 * u_lineW + 0.5, d);
    c = mix(c, vec3(0.96, 0.97, 0.98), 0.9 * a);
  }
  o = vec4(c, u_opacity);
}
`

function hexRgb(hex: string): [number, number, number] {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/i.exec(hex)
  if (!m) return [0.54, 0.57, 0.61]
  return [parseInt(m[1], 16) / 255, parseInt(m[2], 16) / 255, parseInt(m[3], 16) / 255]
}

type Prog = { p: WebGLProgram; u: Record<string, WebGLUniformLocation | null> }
const emptyStats = (): RenderStats => ({ drawCalls: 0, triangles: 0, passes: [], passTriangles: {}, lines: 0 })
type GlLayer = {
  vao: WebGLVertexArrayObject; count: number; signalCount: number
  /** The signal rings' outlines (same vertices, line indices); null when the mesh has none. */
  lineVao: WebGLVertexArrayObject | null
  /** Thickest-first ring thickness (mm), triangle ends and outline ends (see LayerMesh). */
  widths: Float32Array; ends: Uint32Array; outlineEnds: Uint32Array
}
type Heat = { layer: string; grid: GridInfo; t: Float32Array; lut: Uint8Array; opacity: number; contour: HeatContour | null }

/**
 * WebGL2 board renderer: one draw call per visible layer, one instanced draw for all vias, one for the heatmap.
 * Camera maths stays in CSS px; `render` sizes the backing store to round(css x dpr).
 *
 * Draw order with a heatmap shown: the active (heat) layer's copper, the heatmap, then the overlay layers
 * (`setOverlayLayers`: other layers' copper without their pours, lifted and at OVER_HEAT_ALPHA, each followed by its dark
 * edge), then vias. Without overlay layers every other layer stays under the map as in the plain layout, and only vias
 * are drawn above it.
 */
export class BoardRenderer {
  private gl!: WebGL2RenderingContext
  private lost = false
  private disposed = false
  /** The context has a stencil buffer: the over-heat edge pass needs it (without one, no edge is drawn). */
  private stencil = false
  private live = new Set<object>()
  private frame: RenderStats = emptyStats()

  // CPU-side copies of everything the caller gave us, so a restored context can be rebuilt.
  private meshes: Record<string, LayerMesh> = {}
  private order: string[] = []
  private styles = new Map<string, LayerStyle>()
  private active: string | null = null
  private overlay = new Set<string>()
  private netStates: Uint8Array = new Uint8Array(1)
  private netColors: Uint8Array | null = null
  private heat: Heat | null = null
  private outlineRing: [number, number][] = []

  // GL resources
  private progCopper!: Prog
  private progVia!: Prog
  private progHeat!: Prog
  private glLayers = new Map<string, GlLayer>()
  private outlineVao: WebGLVertexArrayObject | null = null
  private outlineCount = 0
  private viaVao: WebGLVertexArrayObject | null = null
  private viaCount = 0
  private viaDirty = true
  private emptyVao!: WebGLVertexArrayObject
  private cornerBuf!: WebGLBuffer
  private stateTex!: WebGLTexture
  private stateW = 1
  private colorTex!: WebGLTexture
  private colorW = 1
  private heatTex: WebGLTexture | null = null
  /**
   * What the heat texture holds; lo..hi: the contour values' range, mapped to its g codes 0..T_MAX. `grid` is the grid
   * drawn: the map's own, or (I13) the map reduced by `k` to fit MAX_TEXTURE_SIZE.
   */
  private heatUploaded: { t: Float32Array; values: ArrayLike<number> | null; nx: number; ny: number; lo: number; hi: number; grid: GridInfo; k: number } | null = null
  private lutTex: WebGLTexture | null = null
  private lutUploaded: Uint8Array | null = null

  constructor(private canvas: HTMLCanvasElement) {
    const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, preserveDrawingBuffer: true, stencil: true })
    if (!gl) throw new Error('WebGL2 is not available')
    this.gl = gl
    canvas.addEventListener('webglcontextlost', this.onLost)
    canvas.addEventListener('webglcontextrestored', this.onRestored)
    this.initGl()
  }

  // ---- public API -------------------------------------------------------------------------------------------

  /** `order` is back to front: later layers are drawn over earlier ones. */
  setLayers(meshes: Record<string, LayerMesh>, order: string[]): void {
    this.meshes = meshes
    this.order = [...order]
    for (const n of order) if (!this.styles.has(n)) this.styles.set(n, { visible: true, color: layerColor(n), alpha: 1 })
    this.viaDirty = true
    if (this.usable()) this.uploadLayers()
  }

  setLayerStyle(layer: string, style: Partial<LayerStyle>): void {
    const cur = this.styles.get(layer) ?? { visible: true, color: layerColor(layer), alpha: 1 }
    const next = { ...cur, ...style }
    if (next.visible !== cur.visible) this.viaDirty = true
    this.styles.set(layer, next)
  }

  /** The layer drawn opaque on top; the other visible layers draw at 35 % alpha. null: every layer at its own alpha. */
  setActiveLayer(layer: string | null): void {
    this.active = layer
  }

  /** Per net id (0 = no net): 0 normal, 1 highlight, 2 dim, 3 hidden. Uploads only the state texture. */
  setNetState(state: Uint8Array): void {
    this.netStates = state.length ? state : new Uint8Array(1)
    if (this.usable()) this.uploadNetState()
  }

  /**
   * t is row-major (ny, nx), 0..1 with NaN = no data; grid.x0_mm/y0_mm is the min corner, cell (i, j) covers
   * x0 + i h .. x0 + (i + 1) h, row j runs in +y (no flip). lut is 256 x RGBA. Pass a new `t` array when its contents
   * change: an unchanged `t` reference skips the texture upload, so a colormap change re-uploads the LUT only.
   * `contour`: the map's values (same layout as t; pass the same array to skip the upload) and a level in their unit,
   * drawn as a thin light line where the bilinear value crosses it, the way sampleGrid reads the values (R39); null for
   * none.
   */
  setHeatmap(layer: string | null, grid: GridInfo, t: Float32Array, lut: Uint8Array, opacity: number, contour: HeatContour | null = null): void {
    this.heat = layer === null ? null : { layer, grid, t, lut, opacity, contour }
    if (this.usable()) this.uploadHeat()
  }

  /**
   * The layers drawn above the heatmap (when one is shown), in their colour at OVER_HEAT_ALPHA and without their pours;
   * the active layer and hidden layers are never among them. [] keeps every layer under the map.
   */
  setOverlayLayers(names: string[]): void {
    this.overlay = new Set(names)
  }

  /**
   * RGBA per net id (4 bytes each, id 0 = no net): a net whose alpha is above half draws in its own RGB instead of
   * the layer colour; the net state still shades it. null: layer colours only. Uploads only the colour texture.
   */
  setNetColors(rgba: Uint8Array | null): void {
    this.netColors = rgba
    if (this.usable()) this.uploadNetColors()
  }

  setOutline(ring: [number, number][]): void {
    this.outlineRing = ring
    if (this.usable()) this.uploadOutline()
  }

  render(cam: Camera, cssW: number, cssH: number, dpr: number): void {
    this.frame = emptyStats()
    if (!this.usable()) return
    const gl = this.gl
    const w = Math.max(1, Math.round(cssW * dpr))
    const h = Math.max(1, Math.round(cssH * dpr))
    if (this.canvas.width !== w) this.canvas.width = w
    if (this.canvas.height !== h) this.canvas.height = h
    gl.viewport(0, 0, w, h)
    const [br, bg, bb] = hexRgb(BOARD_BACKGROUND)
    gl.clearColor(br, bg, bb, 1)
    gl.clear(gl.COLOR_BUFFER_BIT)
    gl.disable(gl.STENCIL_TEST)
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)

    if (this.viaDirty) this.uploadVias()
    gl.activeTexture(gl.TEXTURE3)
    gl.bindTexture(gl.TEXTURE_2D, this.colorTex)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, this.stateTex)

    const view = (p: Prog, useState: boolean) => {
      gl.useProgram(p.p)
      gl.uniform2f(p.u.u_center, cam.cx, cam.cy)
      gl.uniform1f(p.u.u_zoom, cam.zoom)
      gl.uniform2f(p.u.u_view, cssW, cssH)
      gl.uniform1i(p.u.u_state, 0)
      gl.uniform1i(p.u.u_stateW, this.stateW)
      gl.uniform1i(p.u.u_useState, useState ? 1 : 0)
      gl.uniform1i(p.u.u_netColor, 3)
      gl.uniform1i(p.u.u_colorW, this.colorW)
      gl.uniform1i(p.u.u_useColor, useState && this.netColors ? 1 : 0)
    }

    const cp = this.progCopper
    view(cp, false)
    gl.uniform1f(cp.u.u_lift, 0)
    gl.uniform1i(cp.u.u_edge, 0)
    gl.uniform1f(cp.u.u_edgePx, 0)
    if (this.outlineVao && this.outlineCount) {
      const [r, g, b] = hexRgb(OUTLINE_FILL)
      gl.uniform4f(cp.u.u_color, r, g, b, 1)
      gl.bindVertexArray(this.outlineVao)
      gl.drawElements(gl.TRIANGLES, this.outlineCount, gl.UNSIGNED_INT, 0)
      this.count(this.outlineCount / 3, 'outline')
    }
    gl.uniform1i(cp.u.u_useState, 1)
    gl.uniform1i(cp.u.u_useColor, this.netColors ? 1 : 0)
    /**
     * Draws one layer's copper (only its non-pour part when `signalOnly`), `instances` times (the edge pass); false when
     * there was nothing to draw.
     */
    const drawLayer = (name: string, alphaMul: number, pass: string, signalOnly = false, instances = 1, limit = Infinity): boolean => {
      const st = this.styles.get(name)
      const gll = this.glLayers.get(name)
      const n = Math.min(limit, signalOnly ? gll?.signalCount ?? 0 : gll?.count ?? 0)
      if (!st || !st.visible || !gll || !n) return false
      const [r, g, b] = hexRgb(st.color)
      gl.uniform4f(cp.u.u_color, r, g, b, st.alpha * alphaMul)
      gl.bindVertexArray(gll.vao)
      if (instances > 1) gl.drawElementsInstanced(gl.TRIANGLES, n, gl.UNSIGNED_INT, 0, instances)
      else gl.drawElements(gl.TRIANGLES, n, gl.UNSIGNED_INT, 0)
      this.count((n / 3) * instances, `${pass}:${name}`)
      return true
    }

    const ht = this.heat
    const heatOn = !!(ht && this.heatTex && this.lutTex && this.styles.get(ht.layer)?.visible)
    const hasActive = this.active !== null && this.order.includes(this.active)
    const over = heatOn ? this.order.filter((n) => this.overlay.has(n) && n !== this.active && n !== ht!.layer) : []
    for (const n of this.order) if ((!hasActive || n !== this.active) && !over.includes(n)) drawLayer(n, hasActive ? INACTIVE_ALPHA : 1, 'layer')
    if (hasActive) drawLayer(this.active as string, 1, 'layer')

    if (heatOn && ht) {
      const hp = this.progHeat
      view(hp, false)
      const hg = this.heatUploaded?.grid ?? ht.grid
      gl.uniform3f(hp.u.u_grid, hg.x0_mm, hg.y0_mm, hg.h_mm)
      gl.uniform2f(hp.u.u_n, hg.nx, hg.ny)
      gl.uniform1f(hp.u.u_opacity, ht.opacity)
      gl.uniform1f(hp.u.u_contour, this.contourLevel(ht))
      gl.uniform1f(hp.u.u_lineW, CONTOUR_PX * dpr)
      gl.activeTexture(gl.TEXTURE1)
      gl.bindTexture(gl.TEXTURE_2D, this.heatTex)
      gl.activeTexture(gl.TEXTURE2)
      gl.bindTexture(gl.TEXTURE_2D, this.lutTex)
      gl.uniform1i(hp.u.u_heat, 1)
      gl.uniform1i(hp.u.u_lut, 2)
      gl.activeTexture(gl.TEXTURE0)
      gl.bindVertexArray(this.emptyVao)
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4)
      this.count(2, 'heat')

      if (over.length) {
        view(cp, true)
        if (this.stencil) gl.enable(gl.STENCIL_TEST)
        for (const n of over) {
          // the body marks its pixels in the stencil; the edge (the body offset 1 px all round) fills only unmarked
          // pixels, once each, so it never darkens the copper and never stacks
          if (this.stencil) {
            gl.clear(gl.STENCIL_BUFFER_BIT)
            gl.stencilFunc(gl.ALWAYS, 1, 0xff)
            gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE)
          }
          gl.uniform1f(cp.u.u_lift, OVER_HEAT_LIFT)
          gl.uniform1i(cp.u.u_edge, 0)
          gl.uniform1f(cp.u.u_edgePx, 0)
          if (!drawLayer(n, OVER_HEAT_ALPHA, 'over', true)) continue
          const gll = this.glLayers.get(n)!
          // I10: rings thinner than BODY_MIN_PX also draw their outline (1 px lines, where the body left the stencil
          // unmarked, so nothing blends twice); only rings at least EDGE_MIN_PX thick get the edge
          if (this.stencil) {
            gl.stencilFunc(gl.EQUAL, 0, 0xff)
            gl.stencilOp(gl.KEEP, gl.KEEP, gl.INCR)
          }
          this.drawThin(n, gll, ringsAtLeast(gll.widths, BODY_MIN_PX / cam.zoom), OVER_HEAT_ALPHA)
          if (!this.stencil) continue
          // a mesh without thickness data is one ring of unknown thickness: edged whole
          const edged = gll.widths.length ? ringsAtLeast(gll.widths, EDGE_MIN_PX / cam.zoom) : 1
          if (!edged) continue
          gl.uniform1i(cp.u.u_edge, 1)
          gl.uniform1f(cp.u.u_edgePx, EDGE_PX)
          drawLayer(n, 1, 'edge', true, EDGE_DIRS, gll.ends.length ? gll.ends[edged - 1] : Infinity)
        }
        gl.disable(gl.STENCIL_TEST)
        gl.uniform1f(cp.u.u_lift, 0)
        gl.uniform1i(cp.u.u_edge, 0)
        gl.uniform1f(cp.u.u_edgePx, 0)
      }
    }

    if (this.viaVao && this.viaCount) {
      const vp = this.progVia
      view(vp, true)
      const [r, g, b] = hexRgb(VIA_COLOR)
      gl.uniform3f(vp.u.u_color, r, g, b)
      gl.bindVertexArray(this.viaVao)
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.viaCount)
      this.count(2 * this.viaCount, 'vias')
    }
    gl.bindVertexArray(null)
  }

  /** The contour level in the g codes' 0..1 space, or -1 for no line (none asked, or the level outside the values). */
  private contourLevel(ht: Heat): number {
    const up = this.heatUploaded
    if (!ht.contour || !up || !(up.hi > up.lo)) return -1
    const f = (ht.contour.level - up.lo) / (up.hi - up.lo)
    return f >= 0 && f <= 1 ? f : -1
  }

  /** By how much the heat map shown is reduced to fit the GPU's texture size (I13): 1 when it is drawn whole. */
  heatDownsample(): number {
    return this.heat ? this.heatUploaded?.k ?? 1 : 1
  }

  /** Counts of the last render call. */
  stats(): RenderStats {
    return { ...this.frame, passes: [...this.frame.passes], passTriangles: { ...this.frame.passTriangles } }
  }

  /** The outlines of `layer`'s signal rings from ring `from` on (the thin ones), as 1 px lines in the current program. */
  private drawThin(name: string, gll: GlLayer, from: number, alphaMul: number): void {
    const st = this.styles.get(name)
    if (!st || !gll.lineVao || from >= gll.outlineEnds.length) return
    const start = from > 0 ? gll.outlineEnds[from - 1] : 0
    const n = gll.outlineEnds[gll.outlineEnds.length - 1] - start
    if (n <= 0) return
    const gl = this.gl
    const [r, g, b] = hexRgb(st.color)
    gl.uniform4f(this.progCopper.u.u_color, r, g, b, st.alpha * alphaMul)
    gl.bindVertexArray(gll.lineVao)
    gl.drawElements(gl.LINES, n, gl.UNSIGNED_INT, start * 4)
    this.frame.drawCalls++
    this.frame.lines += n / 2
    this.frame.passes.push(`thin:${name}`)
  }

  /** Number of live GL objects this renderer owns (0 after dispose). */
  liveObjects(): number {
    return this.live.size
  }

  dispose(): void {
    if (this.disposed) return
    this.disposed = true
    this.canvas.removeEventListener('webglcontextlost', this.onLost)
    this.canvas.removeEventListener('webglcontextrestored', this.onRestored)
    this.freeAll()
  }

  // ---- internals --------------------------------------------------------------------------------------------

  private usable(): boolean {
    return !this.lost && !this.disposed
  }

  private count(tris: number, pass: string): void {
    this.frame.drawCalls++
    this.frame.triangles += tris
    this.frame.passes.push(pass)
    this.frame.passTriangles[pass] = (this.frame.passTriangles[pass] ?? 0) + tris
  }

  private onLost = (e: Event): void => {
    e.preventDefault()
    this.lost = true
    this.frame = emptyStats()
    // Every GL object died with the context; forget them without calling delete*.
    this.live.clear()
    this.owned.clear()
    this.glLayers.clear()
    this.outlineVao = this.viaVao = this.heatTex = this.lutTex = null
    this.heatUploaded = this.lutUploaded = null
  }

  private onRestored = (): void => {
    if (this.disposed) return
    this.lost = false
    this.initGl()
    this.uploadLayers()
    this.uploadNetState()
    this.uploadNetColors()
    this.uploadOutline()
    this.uploadHeat()
  }

  private track<T extends object>(o: T | null): T {
    if (!o) throw new Error('WebGL object creation failed')
    this.live.add(o)
    return o
  }

  private release(o: object | null): void {
    if (!o || !this.live.delete(o)) return
    const gl = this.gl
    if (o instanceof WebGLBuffer) gl.deleteBuffer(o)
    else if (o instanceof WebGLTexture) gl.deleteTexture(o)
    else if (o instanceof WebGLProgram) gl.deleteProgram(o)
    else if (o instanceof WebGLVertexArrayObject) gl.deleteVertexArray(o)
  }

  private freeAll(): void {
    for (const o of [...this.live]) this.release(o)
    this.owned.clear()
    this.glLayers.clear()
    this.outlineVao = this.viaVao = this.heatTex = this.lutTex = null
    this.heatUploaded = this.lutUploaded = null
  }

  private compile(vs: string, fs: string, uniforms: string[]): Prog {
    const gl = this.gl
    const mk = (type: number, src: string) => {
      const s = gl.createShader(type)
      if (!s) throw new Error('createShader failed')
      gl.shaderSource(s, src)
      gl.compileShader(s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(`shader: ${gl.getShaderInfoLog(s)}`)
      return s
    }
    const v = mk(gl.VERTEX_SHADER, vs)
    const f = mk(gl.FRAGMENT_SHADER, fs)
    const p = this.track(gl.createProgram())
    gl.attachShader(p, v)
    gl.attachShader(p, f)
    gl.linkProgram(p)
    gl.deleteShader(v)
    gl.deleteShader(f)
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(`program: ${gl.getProgramInfoLog(p)}`)
    return { p, u: Object.fromEntries(uniforms.map((n) => [n, gl.getUniformLocation(p, n)])) }
  }

  private initGl(): void {
    const gl = this.gl
    const common = ['u_center', 'u_zoom', 'u_view', 'u_state', 'u_stateW', 'u_useState', 'u_netColor', 'u_colorW', 'u_useColor']
    this.progCopper = this.compile(COPPER_VS, COPPER_FS, [...common, 'u_color', 'u_lift', 'u_edge', 'u_edgePx'])
    this.stencil = !!gl.getContextAttributes()?.stencil
    this.progVia = this.compile(VIA_VS, VIA_FS, [...common, 'u_color'])
    this.progHeat = this.compile(HEAT_VS, HEAT_FS, [...common, 'u_grid', 'u_n', 'u_heat', 'u_lut', 'u_opacity', 'u_contour', 'u_lineW'])
    this.emptyVao = this.track(gl.createVertexArray())
    this.cornerBuf = this.track(gl.createBuffer())
    gl.bindBuffer(gl.ARRAY_BUFFER, this.cornerBuf)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW)
    this.stateTex = this.track(gl.createTexture())
    this.colorTex = this.track(gl.createTexture())
    this.uploadNetColors()
    this.viaDirty = true
  }

  private buffer(target: number, data: ArrayBufferView): WebGLBuffer {
    const gl = this.gl
    const b = this.track(gl.createBuffer())
    gl.bindBuffer(target, b)
    gl.bufferData(target, data, gl.STATIC_DRAW)
    return b
  }

  private uploadLayers(): void {
    const gl = this.gl
    for (const l of this.glLayers.values()) { this.freeVao(l.vao); this.freeVao(l.lineVao) }
    this.glLayers.clear()
    for (const name of this.order) {
      const m = this.meshes[name]
      if (!m || !m.indices.length) continue
      const vao = this.track(gl.createVertexArray())
      gl.bindVertexArray(vao)
      const pos = this.buffer(gl.ARRAY_BUFFER, m.positions)
      gl.enableVertexAttribArray(0)
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
      const net = this.buffer(gl.ARRAY_BUFFER, m.netId)
      gl.enableVertexAttribArray(1)
      gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 0, 0)
      const idx = this.buffer(gl.ELEMENT_ARRAY_BUFFER, m.indices)
      gl.bindVertexArray(null)
      this.owned.set(vao, [pos, net, idx])
      // the outlines share the vertex buffers (owned by the triangle VAO); only their index buffer is the line VAO's
      let lineVao: WebGLVertexArrayObject | null = null
      if (m.outline?.length) {
        lineVao = this.track(gl.createVertexArray())
        gl.bindVertexArray(lineVao)
        gl.bindBuffer(gl.ARRAY_BUFFER, pos)
        gl.enableVertexAttribArray(0)
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
        gl.bindBuffer(gl.ARRAY_BUFFER, net)
        gl.enableVertexAttribArray(1)
        gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 0, 0)
        const lines = this.buffer(gl.ELEMENT_ARRAY_BUFFER, m.outline)
        gl.bindVertexArray(null)
        this.owned.set(lineVao, [lines])
      }
      const empty = new Float32Array(0)
      this.glLayers.set(name, {
        vao, count: m.indices.length, signalCount: Math.min(m.signalCount, m.indices.length), lineVao,
        widths: m.signalWidths ?? empty, ends: m.signalEnds ?? new Uint32Array(0), outlineEnds: m.outlineEnds ?? new Uint32Array(0),
      })
    }
    this.viaDirty = true
    this.uploadVias()
  }

  /** VAO -> its buffers, freed together. */
  private owned = new Map<WebGLVertexArrayObject, WebGLBuffer[]>()
  private freeVao(vao: WebGLVertexArrayObject | null): void {
    if (!vao) return
    for (const b of this.owned.get(vao) ?? []) this.release(b)
    this.owned.delete(vao)
    this.release(vao)
  }

  private uploadVias(): void {
    const gl = this.gl
    this.viaDirty = false
    this.freeVao(this.viaVao)
    this.viaVao = null
    this.viaCount = 0
    const seen = new Set<string>()
    const out: number[] = []
    for (const name of this.order) {
      if (!this.styles.get(name)?.visible) continue
      const v = this.meshes[name]?.vias
      if (!v) continue
      for (let i = 0; i + 3 < v.length; i += 4) {
        const key = `${v[i]},${v[i + 1]},${v[i + 2]},${v[i + 3]}`
        if (seen.has(key)) continue
        seen.add(key)
        out.push(v[i], v[i + 1], v[i + 2], v[i + 3])
      }
    }
    if (!out.length) return
    const vao = this.track(gl.createVertexArray())
    gl.bindVertexArray(vao)
    gl.bindBuffer(gl.ARRAY_BUFFER, this.cornerBuf)
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
    const inst = this.buffer(gl.ARRAY_BUFFER, new Float32Array(out))
    gl.enableVertexAttribArray(1)
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 0, 0)
    gl.vertexAttribDivisor(1, 1)
    gl.bindVertexArray(null)
    this.owned.set(vao, [inst])
    this.viaVao = vao
    this.viaCount = out.length / 4
  }

  private uploadNetState(): void {
    const gl = this.gl
    const n = this.netStates.length
    const maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE) as number
    const w = Math.min(n, NET_TEX_W, maxTex)
    const h = Math.min(Math.ceil(n / w), maxTex)
    const data = new Uint8Array(w * h)
    data.set(n > w * h ? this.netStates.subarray(0, w * h) : this.netStates)
    data[0] = 0 // id 0 = no net is always normal
    this.stateW = w
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, this.stateTex)
    this.nearest()
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, w, h, 0, gl.RED, gl.UNSIGNED_BYTE, data)
  }

  private uploadNetColors(): void {
    const gl = this.gl
    const src = this.netColors
    const n = src ? Math.max(1, Math.floor(src.length / 4)) : 1
    const maxTex = gl.getParameter(gl.MAX_TEXTURE_SIZE) as number
    const w = Math.min(n, NET_TEX_W, maxTex)
    const h = Math.min(Math.ceil(n / w), maxTex)
    const data = new Uint8Array(w * h * 4)
    if (src) data.set(src.length > data.length ? src.subarray(0, data.length) : src.subarray(0, n * 4))
    data.fill(0, 0, 4) // id 0 = no net keeps the layer colour
    this.colorW = w
    gl.activeTexture(gl.TEXTURE3)
    gl.bindTexture(gl.TEXTURE_2D, this.colorTex)
    this.nearest()
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, data)
    gl.activeTexture(gl.TEXTURE0)
  }

  private nearest(): void {
    const gl = this.gl
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  }

  private uploadHeat(): void {
    const gl = this.gl
    const ht = this.heat
    if (!ht) {
      this.release(this.heatTex)
      this.release(this.lutTex)
      this.heatTex = this.lutTex = null
      this.heatUploaded = this.lutUploaded = null
      return
    }
    const { nx, ny } = ht.grid
    const prev = this.heatUploaded
    const values = ht.contour?.values ?? null
    if (!this.heatTex || !prev || prev.t !== ht.t || prev.values !== values || prev.nx !== nx || prev.ny !== ny) {
      // I13: a map longer than the texture limit would fail to upload silently; it is reduced to fit (the picture only)
      const k = heatFactor(nx, ny, gl.getParameter(gl.MAX_TEXTURE_SIZE) as number)
      const grid: GridInfo = k === 1 ? ht.grid : { ...ht.grid, h_mm: ht.grid.h_mm * k, nx: Math.ceil(nx / k), ny: Math.ceil(ny / k) }
      const t = k === 1 ? ht.t : downsampleGrid(ht.t, nx, ny, k)
      const contour = ht.contour && (k === 1 ? ht.contour : { ...ht.contour, values: downsampleGrid(ht.contour.values, nx, ny, k) })
      const { texels, lo, hi } = heatTexels(t, grid.nx * grid.ny, contour)
      this.heatTex ??= this.track(gl.createTexture())
      gl.activeTexture(gl.TEXTURE1)
      gl.bindTexture(gl.TEXTURE_2D, this.heatTex)
      this.nearest() // an integer texture: read with texelFetch only, filtered in the shader
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16UI, grid.nx, grid.ny, 0, gl.RG_INTEGER, gl.UNSIGNED_SHORT, texels)
      this.heatUploaded = { t: ht.t, values, nx, ny, lo, hi, grid, k }
    }
    if (!this.lutTex || this.lutUploaded !== ht.lut) {
      this.lutTex ??= this.track(gl.createTexture())
      gl.activeTexture(gl.TEXTURE2)
      gl.bindTexture(gl.TEXTURE_2D, this.lutTex)
      this.nearest()
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, ht.lut)
      this.lutUploaded = ht.lut
    }
    gl.activeTexture(gl.TEXTURE0)
  }

  private uploadOutline(): void {
    const gl = this.gl
    this.freeVao(this.outlineVao)
    this.outlineVao = null
    this.outlineCount = 0
    const ring = this.outlineRing
    if (ring.length < 3) return
    const flat = ring.flatMap((p) => [p[0], p[1]])
    const tri = earcut(flat)
    if (!tri.length) return
    const vao = this.track(gl.createVertexArray())
    gl.bindVertexArray(vao)
    const pos = this.buffer(gl.ARRAY_BUFFER, new Float32Array(flat))
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
    gl.vertexAttrib1f(1, 0)
    const idx = this.buffer(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(tri))
    gl.bindVertexArray(null)
    this.owned.set(vao, [pos, idx])
    this.outlineVao = vao
    this.outlineCount = tri.length
  }
}
