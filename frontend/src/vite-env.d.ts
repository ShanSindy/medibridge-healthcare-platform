/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** `demo` (default) or `api`. Selects the Patients page data source. */
  readonly VITE_DATA_SOURCE?: string
  /** Base URL of the MediBridge FastAPI backend. Defaults to http://localhost:8000. */
  readonly VITE_API_BASE_URL?: string
}

/** `'demo'` or `'api'`, replaced at build time from VITE_DATA_SOURCE (see vite.config.ts). */
declare const __MEDIBRIDGE_DATA_SOURCE__: 'demo' | 'api'

interface ImportMeta {
  readonly env: ImportMetaEnv
}
