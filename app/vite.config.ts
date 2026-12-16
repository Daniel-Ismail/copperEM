/// <reference types="vitest/config" />
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 5173, strictPort: true },
  // Scan the dev-only harness pages too, so their dependencies are pre-bundled at start-up (no mid-session re-optimise).
  optimizeDeps: { entries: ['index.html', 'src/test-pages/*.html'] },
  // Only index.html is built; src/test-pages/* (Playwright harness) is served by the dev server only.
  // three.js (the lazily loaded 3D view only) in two chunks of its own: the math and geometry core, and the WebGL renderer
  // with its shaders; each stays under the 500 kB chunk warning, and neither is in the main bundle.
  build: {
    rollupOptions: { input: 'index.html' },
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'three-core', test: /node_modules[\\/]three[\\/]build[\\/]three\.core\.js/ },
            { name: 'three-webgl', test: /node_modules[\\/]three[\\/]build[\\/]three\.module\.js/ },
          ],
        },
      },
    },
  },
  test: { environment: 'jsdom', globals: true, include: ['src/**/*.test.{ts,tsx}'] },
})
