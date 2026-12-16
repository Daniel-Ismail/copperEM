// The 3D view's performance record (Task 15, spec §5.2), measured in the page: shared by the browser e2e
// (e2e/view3d.spec.ts, page.evaluate) and the desktop acceptance run (run.mjs, WebDriver executeScript). Each export is
// one self-contained in-page function (serialised by its source: no imports, no closures over this module).
//
// timings3d(): the latest `view3d:*` User Timing marks (src/view3d/perf.ts) as the scene payload size, the time from the
//   request to the payload, and from the payload to the first frame drawn; the scene's triangle count; the GL renderer.
// orbit3d(frames): a scripted 360° orbit (left drag by synthetic pointer events, one step per animation frame, the
//   orbit rate of view3d/controls.ts ORBIT_RAD_PER_PX = 0.008 rad/px) and the time between the frames it drew.

export function timings3d() {
  const m = {}
  for (const e of performance.getEntriesByType('mark')) if (e.name.startsWith('view3d:')) m[e.name.slice(7)] = e
  let renderer = null
  try {
    const gl = document.createElement('canvas').getContext('webgl2') || document.createElement('canvas').getContext('webgl')
    const ext = gl && gl.getExtension('WEBGL_debug_renderer_info')
    renderer = gl ? String(gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : null
    const lose = gl && gl.getExtension('WEBGL_lose_context')
    if (lose) lose.loseContext()
  } catch { /* no WebGL */ }
  const c = document.querySelector('canvas[data-layer="view3d"]')
  const ms = (a, b) => (m[a] && m[b] ? Math.round((m[b].startTime - m[a].startTime) * 10) / 10 : null)
  return {
    bytes: m.payload?.detail?.bytes ?? null,
    requestToPayloadMs: ms('request', 'payload'),
    payloadToFirstFrameMs: ms('payload', 'first-frame'),
    buildToFirstFrameMs: ms('build', 'first-frame'),
    triangles: m.build?.detail?.triangles ?? null,
    viaInstances: m.build?.detail?.viaInstances ?? null,
    sheets: m.build?.detail?.sheets?.length ?? null,
    canvas: c ? [c.width, c.height] : null,
    devicePixelRatio: window.devicePixelRatio,
    renderer,
  }
}

export async function orbit3d(frames) {
  const n = frames || 60
  const el = document.querySelector('[aria-label="3D view"][role="application"]')
  if (!el) throw new Error('no 3D view on the page')
  const r = el.getBoundingClientRect()
  const x0 = r.left + r.width * 0.3, y = r.top + r.height * 0.5
  const step = (2 * Math.PI) / 0.008 / n // px per frame: one full turn in n frames
  const raf = () => new Promise((res) => requestAnimationFrame(res))
  const ev = (type, x, buttons) => new PointerEvent(type, {
    bubbles: true, cancelable: true, composed: true, pointerId: 7, pointerType: 'mouse', isPrimary: true,
    clientX: x, clientY: y, button: 0, buttons,
  })
  await raf(); await raf()
  el.dispatchEvent(ev('pointerdown', x0, 1))
  const t = [await raf()]
  for (let i = 1; i <= n; i++) {
    el.dispatchEvent(ev('pointermove', x0 + i * step, 1))
    t.push(await raf())
  }
  el.dispatchEvent(ev('pointerup', x0 + n * step, 0))
  const d = t.slice(1).map((v, i) => v - t[i]).sort((a, b) => a - b)
  const q = (p) => Math.round(d[Math.min(d.length - 1, Math.floor(p * d.length))] * 10) / 10
  const mean = d.reduce((a, b) => a + b, 0) / d.length
  return { frames: n, meanMs: Math.round(mean * 10) / 10, p50Ms: q(0.5), p95Ms: q(0.95), maxMs: Math.round(d[d.length - 1] * 10) / 10, fps: Math.round(10000 / mean) / 10 }
}
