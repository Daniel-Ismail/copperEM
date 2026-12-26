import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: 'e2e',
  // kicad*.spec.ts drive real KiCad 10 in Docker (tools/kicad-rig): only with EMSOLVER_KICAD_RIG=1
  testIgnore: process.env.EMSOLVER_KICAD_RIG === '1' ? [] : ['**/kicad*.spec.ts'],
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:5179',
    launchOptions: {
      executablePath: process.env.CHROME_PATH || '/usr/bin/google-chrome',
      args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
    },
  },
  webServer: [
    { command: 'npx vite --port 5179', url: 'http://localhost:5179', reuseExistingServer: !process.env.CI, timeout: 60_000 },
    { command: 'node dev/bridge.mjs --port 8765', port: 8765, reuseExistingServer: !process.env.CI, timeout: 60_000 },
  ],
})
