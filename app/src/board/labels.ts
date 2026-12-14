// Refdes label placement for the board's 2-D decor layer: one size per zoom, shrunk to fit a small part, and a greedy
// declutter so labels never overlap. Everything is in CSS px; no canvas here, so it is unit-testable.

/** Labels are hidden below this font size (CSS px); the zoom-derived size is capped at MAX_LABEL_PX. */
export const MIN_LABEL_PX = 7
export const MAX_LABEL_PX = 13

/** A label's box on screen (top-left x, y, CSS px), with what decides who wins an overlap. */
export type LabelBox = { id: string; x: number; y: number; w: number; h: number; area: number; priority?: boolean }
export type PlacedLabel = LabelBox & { text: string; font: number; baseline: number }
/** A part's box on screen (top-left x, y, CSS px); `priority` for a selected or hovered part. */
export type LabelPart = { ref: string; x: number; y: number; w: number; h: number; priority?: boolean }

const GRID_PX = 64

/**
 * Greedy declutter: selected / hovered labels first, then larger footprints first; a label that overlaps one already
 * placed is dropped (touching edges do not overlap). Returns the kept labels in placement order. A uniform grid keeps it
 * linear in the label count.
 */
export function declutterLabels<T extends LabelBox>(boxes: T[]): T[] {
  const order = [...boxes].sort((a, b) => Number(!!b.priority) - Number(!!a.priority) || b.area - a.area)
  const grid = new Map<string, T[]>()
  const cells = (b: LabelBox) => {
    const out: string[] = []
    for (let i = Math.floor(b.x / GRID_PX); i <= Math.floor((b.x + b.w) / GRID_PX); i++) {
      for (let j = Math.floor(b.y / GRID_PX); j <= Math.floor((b.y + b.h) / GRID_PX); j++) out.push(`${i},${j}`)
    }
    return out
  }
  const hits = (a: LabelBox, b: LabelBox) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
  const kept: T[] = []
  for (const b of order) {
    const cs = cells(b)
    if (cs.some((c) => grid.get(c)?.some((p) => hits(p, b)))) continue
    kept.push(b)
    for (const c of cs) { const l = grid.get(c); if (l) l.push(b); else grid.set(c, [b]) }
  }
  return kept
}

/**
 * Refdes labels above the top-left of their parts at `fontPx` (none at all below MIN_LABEL_PX). A label wider than its
 * part shrinks to the part's width, and is left out when that would be under MIN_LABEL_PX, so it never runs past a
 * tiny part. `measure(text, px)` is the text width at that font size. The result is decluttered.
 */
export function layoutRefdes(parts: LabelPart[], fontPx: number, measure: (text: string, px: number) => number): PlacedLabel[] {
  if (!(fontPx >= MIN_LABEL_PX)) return []
  const out: PlacedLabel[] = []
  for (const p of parts) {
    const tw = measure(p.ref, fontPx)
    if (!(tw > 0) || !(p.w > 0)) continue
    const font = tw > p.w ? (fontPx * p.w) / tw : fontPx
    if (font < MIN_LABEL_PX) continue
    const baseline = p.y - 3
    out.push({
      id: p.ref, text: p.ref, font, baseline, x: p.x, y: baseline - 0.8 * font, w: Math.min(p.w, (tw * font) / fontPx), h: font,
      area: p.w * p.h, priority: !!p.priority,
    })
  }
  return declutterLabels(out)
}
