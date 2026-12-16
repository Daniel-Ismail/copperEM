export type Timings3d = {
  bytes: number | null; requestToPayloadMs: number | null; payloadToFirstFrameMs: number | null; buildToFirstFrameMs: number | null
  triangles: number | null; viaInstances: number | null; sheets: number | null; canvas: [number, number] | null
  devicePixelRatio: number; renderer: string | null
}
export type Orbit3d = { frames: number; meanMs: number; p50Ms: number; p95Ms: number; maxMs: number; fps: number }
export function timings3d(): Timings3d
export function orbit3d(frames?: number): Promise<Orbit3d>
