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
  build: { rollupOptions: { input: 'index.html' } },
  test: { environment: 'jsdom', globals: true, include: ['src/**/*.test.{ts,tsx}'] },
})
