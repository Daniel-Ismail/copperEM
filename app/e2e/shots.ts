import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import type { Page, PageScreenshotOptions } from '@playwright/test'

const SDD = fileURLToPath(new URL('../../.superpowers/sdd/2026-12-12-desktop-app/', import.meta.url))
const RUN = fileURLToPath(new URL('../test-results/shots/', import.meta.url))
/** The tasks whose screenshots this run records in the SDD workspace, e.g. `E2E_SHOTS=task-16b`. */
const RECORD = (process.env.E2E_SHOTS ?? '').split(',').map((s) => s.trim()).filter(Boolean)

/**
 * Takes an e2e screenshot named `<task>-<what>` (`task-16b-board-fit`). Every run saves it to test-results/shots/
 * (scratch, not committed). The copy in the SDD workspace is that task's review record, so it is written only when
 * E2E_SHOTS names the task: a later task's run never overwrites an earlier task's screenshots.
 */
export async function shot(page: Page, name: string, opts: Omit<PageScreenshotOptions, 'path'> = {}): Promise<void> {
  await mkdir(RUN, { recursive: true })
  const png = await page.screenshot({ ...opts, path: `${RUN}${name}.png` })
  if (RECORD.some((t) => name.startsWith(`${t}-`))) await writeFile(`${SDD}${name}.png`, png)
}
