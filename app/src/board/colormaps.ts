// Colormap tables and value scaling for the board heatmap. All data is embedded; nothing is fetched at run time.
//
// Turbo: Google's published polynomial approximation of the Turbo colormap
//   (Anton Mikhailov, "Turbo, An Improved Rainbow Colormap for Visualization", 2019),
//   Copyright 2019 Google LLC, licensed under the Apache License, Version 2.0
//   (https://www.apache.org/licenses/LICENSE-2.0).
// Viridis and cividis: the 256-entry tables of matplotlib's `_cm_listed.py` (matplotlib licence, BSD-compatible;
//   the viridis colormap is CC0 by its authors Nathaniel Smith and Stefan van der Walt, cividis by Jamie Nunez et al.).
//   Stored as 8-bit RGB hex triplets. Matplotlib is not a dependency.
// Jet: the standard piecewise-linear formula.

const VIRIDIS_HEX =
  '44015444025645045745055946075a46085c460a5d460b5e470d60470e6147106347116447136548146748166848176948186a481a6c481b6d481c6e481d6f481f70482071482173482374482475482576482677482878482979472a7a472c7a' +
  '472d7b472e7c472f7d46307e46327e46337f463480453581453781453882443983443a83443b84433d84433e85423f854240864241864142874144874045884046883f47883f48893e49893e4a893e4c8a3d4d8a3d4e8a3c4f8a3c508b3b518b' +
  '3b528b3a538b3a548c39558c39568c38588c38598c375a8c375b8d365c8d365d8d355e8d355f8d34608d34618d33628d33638d32648e32658e31668e31678e31688e30698e306a8e2f6b8e2f6c8e2e6d8e2e6e8e2e6f8e2d708e2d718e2c718e' +
  '2c728e2c738e2b748e2b758e2a768e2a778e2a788e29798e297a8e297b8e287c8e287d8e277e8e277f8e27808e26818e26828e26828e25838e25848e25858e24868e24878e23888e23898e238a8d228b8d228c8d228d8d218e8d218f8d21908d' +
  '21918c20928c20928c20938c1f948c1f958b1f968b1f978b1f988b1f998a1f9a8a1e9b8a1e9c891e9d891f9e891f9f881fa0881fa1881fa1871fa28720a38620a48621a58521a68522a78522a88423a98324aa8325ab8225ac8226ad8127ad81' +
  '28ae8029af7f2ab07f2cb17e2db27d2eb37c2fb47c31b57b32b67a34b67935b77937b87838b9773aba763bbb753dbc743fbc7340bd7242be7144bf7046c06f48c16e4ac16d4cc26c4ec36b50c46a52c56954c56856c66758c7655ac8645cc863' +
  '5ec96260ca6063cb5f65cb5e67cc5c69cd5b6ccd5a6ece5870cf5773d05675d05477d1537ad1517cd2507fd34e81d34d84d44b86d54989d5488bd6468ed64590d74393d74195d84098d83e9bd93c9dd93ba0da39a2da37a5db36a8db34aadc32' +
  'addc30b0dd2fb2dd2db5de2bb8de29bade28bddf26c0df25c2df23c5e021c8e020cae11fcde11dd0e11cd2e21bd5e21ad8e219dae319dde318dfe318e2e418e5e419e7e419eae51aece51befe51cf1e51df4e61ef6e620f8e621fbe723fde725'
const CIVIDIS_HEX =
  '00224e00234f00245100255300255400265600275800285900285b00295d002a5f002a61002b62002c64002c66002d68002e6a002e6c002f6d00306f0030700031700031710132710533710833700c34700f357012357014367016377018376f' +
  '1a386f1c396f1e3a6f203a6f213b6e233c6e243c6e263d6e273e6e293f6e2a3f6d2b406d2d416d2e416d2f426d31436d32436d33446d34456c35456c36466c38476c39486c3a486c3b496c3c4a6c3d4a6c3e4b6c3f4c6c404c6c414d6c424e6c' +
  '434e6c444f6c45506c46516c47516c48526c49536c4a536c4b546c4c556c4d556c4e566c4f576c50576c51586d52596d535a6d545a6d555b6d555c6d565c6d575d6d585e6d595e6e5a5f6e5b606e5c616e5d616e5e626e5e636f5f636f60646f' +
  '61656f62656f636670646770656870656870666970676a71686a71696b716a6c716b6d726c6d726c6e726d6f726e6f736f70737071737172747272747273747374757474757575757676767777767777777878777979777a7a787b7a787c7b78' +
  '7d7c787e7c787e7d787f7e78807f78817f788280798381798482798582798683798784788885788985788a86788b87788c88788d88788e89788f8a78908b78918b78928c78928d78938e78948e77958f779690779791779892779992779a9376' +
  '9b94769c95769d95769e96769f9775a09875a19975a29975a39a74a49b74a59c74a69c74a79d73a89e73a99f73aaa073aba072aca172ada272aea371afa471b0a571b1a570b3a670b4a76fb5a86fb6a96fb7a96eb8aa6eb9ab6dbaac6dbbad6d' +
  'bcae6cbdae6cbeaf6bbfb06bc0b16ac1b26ac2b369c3b369c4b468c5b568c6b667c7b767c8b866c9b965cbb965ccba64cdbb63cebc63cfbd62d0be62d1bf61d2c060d3c05fd4c15fd5c25ed6c35dd7c45cd9c55cdac65bdbc75adcc859ddc858' +
  'dec958dfca57e0cb56e1cc55e2cd54e4ce53e5cf52e6d051e7d150e8d24fe9d34eead34cebd44bedd54aeed649efd748f0d846f1d945f2da44f3db42f5dc41f6dd3ff7de3ef8df3cf9e03afbe138fce236fde334fee434fee535fee636fee838'


export type ColormapName = 'turbo' | 'jet' | 'viridis' | 'cividis'

function fromHex(hex: string): Uint8Array {
  const out = new Uint8Array(256 * 4)
  for (let i = 0; i < 256; i++) {
    out[i * 4] = parseInt(hex.slice(i * 6, i * 6 + 2), 16)
    out[i * 4 + 1] = parseInt(hex.slice(i * 6 + 2, i * 6 + 4), 16)
    out[i * 4 + 2] = parseInt(hex.slice(i * 6 + 4, i * 6 + 6), 16)
    out[i * 4 + 3] = 255
  }
  return out
}

const clamp8 = (v: number) => Math.max(0, Math.min(255, Math.round(v * 255)))

function turbo(): Uint8Array {
  const r4 = [0.13572138, 4.6153926, -42.66032258, 132.13108234]
  const r2 = [-152.94239396, 59.28637943]
  const g4 = [0.09140261, 2.19418839, 4.84296658, -14.18503333]
  const g2 = [4.27729857, 2.82956604]
  const b4 = [0.1066733, 12.64194608, -60.58204836, 110.36276771]
  const b2 = [-89.90310912, 27.34824973]
  const out = new Uint8Array(256 * 4)
  for (let i = 0; i < 256; i++) {
    const x = i / 255
    const x2 = x * x
    const v4 = [1, x, x2, x2 * x]
    const v2 = [x2 * x2, x2 * x2 * x]
    const dot = (a: number[], b: number[], c: number[], d: number[]) =>
      a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3] + c[0] * d[0] + c[1] * d[1]
    out[i * 4] = clamp8(dot(v4, r4, v2, r2))
    out[i * 4 + 1] = clamp8(dot(v4, g4, v2, g2))
    out[i * 4 + 2] = clamp8(dot(v4, b4, v2, b2))
    out[i * 4 + 3] = 255
  }
  return out
}

function jet(): Uint8Array {
  const out = new Uint8Array(256 * 4)
  const ramp = (x: number) => Math.max(0, Math.min(1, x))
  for (let i = 0; i < 256; i++) {
    const x = i / 255
    out[i * 4] = clamp8(ramp(1.5 - Math.abs(4 * x - 3)))
    out[i * 4 + 1] = clamp8(ramp(1.5 - Math.abs(4 * x - 2)))
    out[i * 4 + 2] = clamp8(ramp(1.5 - Math.abs(4 * x - 1)))
    out[i * 4 + 3] = 255
  }
  return out
}

/** 256 x RGBA lookup tables, index 0 = low end. */
export const COLORMAPS: Record<ColormapName, Uint8Array> = {
  turbo: turbo(),
  jet: jet(),
  viridis: fromHex(VIRIDIS_HEX),
  cividis: fromHex(CIVIDIS_HEX),
}

export type ScaleMode = 'linear' | 'log' | 'percentile'
/** `toT` maps any value the way the map's own values were mapped (the legend and the contour use it too). */
export type ScaleResult = { t: Float32Array; lo: number; hi: number; ticks: { t: number; label: string }[]; toT: (x: number) => number }

/** Compact number label, no units: 3 significant digits, exponent form outside 1e-3..1e6. */
export function formatTick(v: number): string {
  if (v === 0 || !Number.isFinite(v)) return String(v === 0 ? 0 : v)
  const a = Math.abs(v)
  if (a >= 1e6 || a < 1e-3) return v.toExponential(2).replace(/\.?0+e/, 'e').replace('e+', 'e')
  return String(Number(v.toPrecision(3)))
}

const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x)

/**
 * Map values to t in 0..1 (NaN stays NaN) and describe the legend.
 * - linear: (v - lo) / (hi - lo), range defaults to the finite min/max, values clamped.
 * - log: log10 between lo and hi; hi defaults to the max, lo to max(smallest positive, hi / 1000), or range[0] when
 *   given and positive. Values below lo (zero and negatives included) map to 0.
 * - percentile: each finite value maps to the rank fraction of its first occurrence in the sorted finite values,
 *   rank / (n - 1), so ties share one t and the largest unique value is 1. `range` is ignored; lo/hi are min/max.
 */
export function scaleValues(v: Float32Array, mode: ScaleMode, range?: [number, number]): ScaleResult {
  const t = new Float32Array(v.length).fill(NaN)
  let min = Infinity
  let max = -Infinity
  let minPos = Infinity
  for (let i = 0; i < v.length; i++) {
    const x = v[i]
    if (!Number.isFinite(x)) continue
    if (x < min) min = x
    if (x > max) max = x
    if (x > 0 && x < minPos) minPos = x
  }
  if (min > max) return { t, lo: 0, hi: 1, ticks: [], toT: () => NaN }

  if (mode === 'percentile') {
    const sorted = Float32Array.from(v.filter(Number.isFinite)).sort()
    const n = sorted.length
    const first = (x: number) => {
      let a = 0
      let b = n
      while (a < b) {
        const m = (a + b) >> 1
        if (sorted[m] < x) a = m + 1
        else b = m
      }
      return a
    }
    const denom = Math.max(n - 1, 1)
    const toT = (x: number) => Math.min(1, first(x) / denom)
    for (let i = 0; i < v.length; i++) if (Number.isFinite(v[i])) t[i] = toT(v[i])
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((q) => ({ t: q, label: formatTick(sorted[Math.round(q * (n - 1))]) }))
    return { t, lo: min, hi: max, ticks, toT }
  }

  if (mode === 'log') {
    const hi = range ? range[1] : max
    const floor = hi / 1000
    const lo = range ? (range[0] > 0 ? range[0] : floor) : Math.max(Number.isFinite(minPos) ? minPos : floor, floor)
    const l0 = Math.log10(lo)
    const span = Math.log10(hi) - l0
    const toT = (x: number) => (x <= lo || !(span > 0) ? 0 : clamp01((Math.log10(x) - l0) / span))
    for (let i = 0; i < v.length; i++) if (Number.isFinite(v[i])) t[i] = toT(v[i])
    const ticks: ScaleResult['ticks'] = []
    if (span > 0) {
      for (let k = Math.ceil(l0 - 1e-6); k <= Math.floor(Math.log10(hi) + 1e-6); k++) {
        ticks.push({ t: clamp01((k - l0) / span), label: formatTick(Math.pow(10, k)) })
      }
      if (ticks.length < 2) return { t, lo, hi, ticks: [{ t: 0, label: formatTick(lo) }, { t: 1, label: formatTick(hi) }], toT }
    }
    return { t, lo, hi, ticks, toT }
  }

  const lo = range ? range[0] : min
  const hi = range ? range[1] : max
  const span = hi - lo
  const toT = (x: number) => (span > 0 ? clamp01((x - lo) / span) : 0)
  for (let i = 0; i < v.length; i++) if (Number.isFinite(v[i])) t[i] = toT(v[i])
  const ticks: ScaleResult['ticks'] = []
  if (span > 0) {
    const rough = span / 5
    const pow = Math.pow(10, Math.floor(Math.log10(rough)))
    const step = ([1, 2, 5, 10].find((m) => m * pow >= rough * (1 - 1e-9)) as number) * pow
    for (let k = Math.ceil(lo / step - 1e-9); k <= Math.floor(hi / step + 1e-9); k++) {
      const val = Number((k * step).toPrecision(12))
      ticks.push({ t: clamp01((val - lo) / span), label: formatTick(val) })
    }
  } else {
    ticks.push({ t: 0, label: formatTick(lo) })
  }
  return { t, lo, hi, ticks, toT }
}

/**
 * The threshold (e.g. the DC drop budget, in the map's unit) in the map's t-space, through the same mapping as the map
 * and its legend (`scale.toT`), so the contour also sits right on a percentile or log scale. null without a budget, or
 * when the budget lies outside the map's values (nothing crosses it, and the legend has no place for it).
 */
export function budgetToT(budget: number | null | undefined, scale: ScaleResult): number | null {
  if (budget === null || budget === undefined || !Number.isFinite(budget) || !(budget > 0)) return null
  if (!(scale.hi >= scale.lo) || budget < scale.lo || budget > scale.hi || !scale.ticks.length) return null
  const t = scale.toT(budget)
  return Number.isFinite(t) ? t : null
}
