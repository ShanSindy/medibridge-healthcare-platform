import { DATA_SOURCE, type DataSource } from '../config/api'
import { loadDemoData } from '../data/demo/load'
import type { Provider } from '../types/domain'
import { getAccessToken } from './auth'
import { authorizedRequest } from './authorizedRequest'
import { demoRequest } from './demoRequest'
import { ApiError, isApiError } from './http'
import { parseProvider, parseProviderList } from './providerMapper'

export interface ProviderRequestOptions {
  /** Defaults to the configured `VITE_DATA_SOURCE`. */
  source?: DataSource
  /** Returns the current access token (API mode). */
  getToken?: () => string | null
  /** Replaces the default handling of a rejected token (ending the requesting session). */
  onUnauthorized?: () => void
  /** Cancels the request (API mode); a cancelled request rejects with a `cancelled` ApiError. */
  signal?: AbortSignal
}

function sortByName(providers: Provider[]): Provider[] {
  return [...providers].sort(
    (a, b) =>
      a.lastName.localeCompare(b.lastName) || a.firstName.localeCompare(b.firstName) || a.id - b.id,
  )
}

/** Authenticated GET through the shared session handling (see `authorizedRequest`). */
function authorizedGet(
  path: string,
  { getToken, onUnauthorized, signal }: Pick<ProviderRequestOptions, 'getToken' | 'onUnauthorized' | 'signal'>,
): Promise<unknown> {
  return authorizedRequest(path, {
    getToken,
    onUnauthorized,
    signal,
    signInMessage: 'Sign in to view providers from the MediBridge API.',
  })
}

/**
 * Lists providers, sorted by last then first name.
 *
 * - Demo mode: synthetic records, no network access. An API-mode build has none (see data/demo/load.ts).
 * - API mode: `GET /providers` with the signed-in user's Bearer token.
 *   Requires the backend `providers:read` permission (every role has it).
 *
 * Without parameters the endpoint returns the complete list; server-side search and paging are in
 * api/directory.ts.
 */
export async function listProviders({
  source = DATA_SOURCE,
  getToken = getAccessToken,
  onUnauthorized,
  signal,
}: ProviderRequestOptions = {}): Promise<Provider[]> {
  if (source === 'demo') {
    const { demoProviders } = await loadDemoData()
    return demoRequest(() => sortByName(demoProviders))
  }
  return sortByName(parseProviderList(await authorizedGet('/providers', { getToken, onUnauthorized, signal })))
}

/**
 * Loads one provider.
 *
 * - Demo mode: looked up in the synthetic records.
 * - API mode: `GET /providers/{id}`. A provider deleted since the list was
 *   loaded is reported as a `not_found` error.
 */
export async function getProvider(
  id: number,
  {
    source = DATA_SOURCE,
    getToken = getAccessToken,
    onUnauthorized,
    signal,
  }: ProviderRequestOptions = {},
): Promise<Provider> {
  if (!Number.isSafeInteger(id) || id <= 0) {
    throw new ApiError('not_found', 'This provider could not be found.', 404)
  }

  if (source === 'demo') {
    const { demoProviders } = await loadDemoData()
    const provider = await demoRequest(() => demoProviders.find((candidate) => candidate.id === id) ?? null)
    if (!provider) throw new ApiError('not_found', 'This provider could not be found.', 404)
    return provider
  }

  try {
    return parseProvider(await authorizedGet(`/providers/${id}`, { getToken, onUnauthorized, signal }))
  } catch (error) {
    if (isApiError(error, 'not_found')) {
      throw new ApiError('not_found', 'This provider no longer exists. It may have been removed.', 404)
    }
    throw error
  }
}
