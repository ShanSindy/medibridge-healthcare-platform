/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig, loadEnv } from 'vite'
import { previewContentSecurityPolicy } from './preview-csp.ts'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Not VITE_-prefixed, so it is never exposed to browser code.
  const env = loadEnv(mode, process.cwd(), '')
  const apiProxyTarget = env.API_PROXY_TARGET || 'http://localhost:8000'
  // The data source is fixed at build time (same rule as resolveDataSource in src/config/api.ts),
  // so an API-mode build can drop the synthetic datasets entirely (see src/data/demo/load.ts).
  const dataSource = env.VITE_DATA_SOURCE?.trim().toLowerCase() === 'api' ? 'api' : 'demo'

  /**
   * Same-origin proxy for local development and `vite preview`.
   * With VITE_API_BASE_URL=/api, browser requests go to /api/* on the Vite
   * server and are forwarded to FastAPI, so the backend needs no CORS config.
   */
  const proxy = {
    '/api': {
      target: apiProxyTarget,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/api/, ''),
    },
  }

  return {
    define: { __MEDIBRIDGE_DATA_SOURCE__: JSON.stringify(dataSource) },
    plugins: [react(), tailwindcss()],
    server: { proxy },
    // CSP for local checks of the production build only (see preview-csp.ts).
    preview: {
      proxy,
      headers: { 'Content-Security-Policy': previewContentSecurityPolicy(env.VITE_API_BASE_URL) },
    },
    test: {
      // Unit tests run in Node; component tests opt in with `@vitest-environment jsdom`.
      environment: 'node',
      include: ['src/**/*.test.{ts,tsx}', 'preview-csp.test.ts', 'build-separation.test.ts'],
      restoreMocks: true,
      unstubGlobals: true,
    },
  }
})
