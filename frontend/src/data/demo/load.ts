import { ApiError } from '../../services/http'

export type DemoData = typeof import('./index')

/**
 * Loads the synthetic datasets in a demo build.
 *
 * The data source is a build-time constant (see vite.config.ts). The comparison is written against
 * the constant itself so the bundler removes the import in an API-mode build: the datasets are not
 * emitted at all, and there is nothing to fall back to. In an API build this always rejects; it
 * never substitutes synthetic records for a failed or unauthorised API request.
 */
export function loadDemoData(): Promise<DemoData> {
  if (__MEDIBRIDGE_DATA_SOURCE__ === 'demo') return import('./index')
  return Promise.reject(new ApiError('unavailable', 'Demo data is not included in this build.'))
}
