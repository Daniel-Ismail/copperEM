// Line styles of the Z(f) plot's curves: one place for the canvas strokes and the legend swatches that name them.

/** The PDN result's |Z| at the port shown (the sign-off curve on the sign-off port): solid, the accent blue. */
export const SIGNOFF = { colour: '#6CB6FF', width: 2.2 } as const

/** The legacy model's |Z| (`legacy_z`) beside a plane-model result, for an A/B comparison: dashed, light grey. */
export const LEGACY = { colour: '#C9CFD8', width: 1.5, dash: [7, 4], alpha: 0.85, label: 'Legacy (lumped + rectangle)' } as const

/** The per-bank |Z| of each element alone: thin dashed lines in their bank colours. */
export const BANK = { width: 1, dash: [4, 3], alpha: 0.5 } as const

/** The legend's name of the main curve: the port and the model it comes from. */
export function mainLabel(port: string, model: 'cavity' | '2d'): string {
  return `${port} · ${model === '2d' ? 'plane model (2D)' : 'lumped + rectangle'}`
}
