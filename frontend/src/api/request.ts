import type { AuthorizedRequestOptions } from '../services/authorizedRequest'

/**
 * Options every typed API call accepts. Requests go through `authorizedFetch`, so session
 * handling (identity-scoped expiry, dropping responses from ended sessions) is the same everywhere.
 */
export type ApiCallOptions = Pick<AuthorizedRequestOptions, 'signal' | 'getToken' | 'onUnauthorized'>
