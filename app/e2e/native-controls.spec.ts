import { test, expect, type Page } from '@playwright/test'
import { fileURLToPath } from 'node:url'

// Native form controls must wear the app's dark theme explicitly: WebKitGTK (the installed Linux app) draws a select,
// checkbox or number input with the GTK theme, light with near-white text, unless the page opts out with
// `appearance: none` and styles it (Task 18, finding 6).
const DEMO = fileURLToPath(new URL('../../examples/demo/demo.project.toml', import.meta.url))

async function openApp(page: Page) {
  await page.goto(`/?project=${encodeURIComponent(DEMO)}`)
  await page.waitForFunction(() => {
    const s = (window as any).__emsolver?.store?.getState()
    return !!s && s.engine.status === 'ready' && !!s.project && Object.keys(s.geometry).length > 0
  }, null, { timeout: 60_000 })
}

test('the page declares a dark colour scheme', async ({ page }) => {
  await openApp(page)
  expect(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toBe('dark')
})

test('every native control is explicitly styled in the dark theme', async ({ page }) => {
  await openApp(page)
  await page.getByRole('tab', { name: /Board · DC IR drop/ }).click() // Colormap and Scale selects
  const report = await page.evaluate(() => {
    const lum = (css: string) => {
      const m = css.match(/[\d.]+/g)!.map(Number)
      const f = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 }
      return 0.2126 * f(m[0]) + 0.7152 * f(m[1]) + 0.0722 * f(m[2])
    }
    const out: Record<string, string[]> = { select: [], checkbox: [], number: [], text: [], option: [] }
    const check = (kind: string, el: Element, needsAppearanceNone: boolean) => {
      const c = getComputedStyle(el)
      const name = el.getAttribute('aria-label') ?? el.textContent?.trim() ?? el.tagName
      if (needsAppearanceNone && c.appearance !== 'none') out[kind].push(`${name}: appearance ${c.appearance}`)
      if (lum(c.backgroundColor) > 0.1) out[kind].push(`${name}: light background ${c.backgroundColor}`)
      if (lum(c.color) < 0.4) out[kind].push(`${name}: dark text ${c.color}`)
    }
    const counts: Record<string, number> = {}
    for (const el of document.querySelectorAll('select')) { check('select', el, true); counts.select = (counts.select ?? 0) + 1
      for (const o of el.querySelectorAll('option')) check('option', o, false) }
    for (const el of document.querySelectorAll('input[type=search], input:not([type])')) { check('text', el, true); counts.text = (counts.text ?? 0) + 1 }
    for (const el of document.querySelectorAll('input[type=number]')) { check('number', el, true); counts.number = (counts.number ?? 0) + 1 }
    for (const el of document.querySelectorAll('input[type=checkbox]')) {
      const c = getComputedStyle(el)
      counts.checkbox = (counts.checkbox ?? 0) + 1
      if (c.appearance !== 'none') out.checkbox.push(`appearance ${c.appearance}`)
      if (lum(c.backgroundColor) > 0.2) out.checkbox.push(`light background ${c.backgroundColor}`)
      if (c.borderTopWidth === '0px') out.checkbox.push('no border')
    }
    return { out, counts }
  })
  expect(report.counts.select).toBeGreaterThanOrEqual(3)
  expect(report.counts.checkbox).toBeGreaterThanOrEqual(3)
  expect(report.out).toEqual({ select: [], checkbox: [], number: [], text: [], option: [] })
})

test('a focused select shows a visible focus ring', async ({ page }) => {
  await openApp(page)
  await page.getByRole('tab', { name: /Board · DC IR drop/ }).click()
  const sel = page.getByLabel('Colormap')
  await sel.focus()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Tab')
  const ring = await sel.evaluate((e) => { const c = getComputedStyle(e); return { w: c.outlineWidth, s: c.outlineStyle, col: c.outlineColor } })
  expect(ring.s).toBe('solid')
  expect(parseFloat(ring.w)).toBeGreaterThan(0)
  expect(ring.col).toBe('rgb(108, 182, 255)') // --accent
})
