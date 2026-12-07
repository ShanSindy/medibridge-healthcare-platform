/**
 * The one way services make authenticated requests to the MediBridge API.
 *
 * - No token: no request is made; the caller gets an `unauthorized` error.
 * - HTTP 401: the session that made the request is ended (reason `expired`), once,
 *   and only if it is still the current session (see `expireSession`). Sessions are
 *   compared by identity, never by token string.
 * - HTTP 403: reported as `forbidden`; the session stays valid.
 * - A response (data or error) that arrives after its session has ended or been replaced
 *   is discarded, so stale data can never reappear after sign-out or expiry.
 *
 * - A cancelled request (`signal` aborted) is reported as `cancelled` and never touches the session.
 *
 * Sign-in itself does not use this helper: a failed login is not a session ending.
 */
import { expireSession, getAccessToken, getAuthState } from './auth'
import { apiFetch, ApiError, isApiError, type ApiRequestOptions, type ApiResponse } from './http'

export interface AuthorizedRequestOptions extends Omit<ApiRequestOptions, 'token'> {
  /** Returns the access token to send. Defaults to the current session's token. */
  getToken?: () => string | null
  /**
   * Called instead of the default session handling when the server rejects the token.
   * Must not end a session unconditionally: a late 401 may belong to an earlier session,
   * so use `expireSession(session)` (the default), never `endSession`. For tests.
   */
  onUnauthorized?: () => void
  /** Error message when there is no token, e.g. "Sign in to view patients…". */
  signInMessage?: string
}

const DEFAULT_SIGN_IN_MESSAGE = 'Sign in to continue.'
const SESSION_ENDED_MESSAGE = 'Your session ended before the response arrived. Sign in again to continue.'

/** `authorizedFetch` for callers that need only the parsed body. */
export async function authorizedRequest(path: string, options: AuthorizedRequestOptions = {}): Promise<unknown> {
  return (await authorizedFetch(path, options)).data
}

/** An authenticated request that also returns the status and headers (e.g. `X-Total-Count`). */
export async function authorizedFetch(path: string, options: AuthorizedRequestOptions = {}): Promise<ApiResponse> {
  const {
    getToken = getAccessToken,
    onUnauthorized,
    signInMessage = DEFAULT_SIGN_IN_MESSAGE,
    ...requestOptions
  } = options

  const sessionAtStart = getAuthState().session
  const token = getToken()
  if (!token) throw new ApiError('unauthorized', signInMessage, 401)

  let response: ApiResponse
  try {
    response = await apiFetch(path, { ...requestOptions, token })
  } catch (error) {
    if (isApiError(error, 'unauthorized')) {
      if (onUnauthorized) onUnauthorized()
      // Only the session that sent this token, and only while it is still current.
      else if (sessionAtStart !== null && sessionAtStart.accessToken === token) expireSession(sessionAtStart)
    }
    // An error for a session that has since ended or been replaced is not the current user's error.
    const keep = isApiError(error, 'cancelled') || isApiError(error, 'unauthorized')
    if (!keep && sessionAtStart !== null && getAuthState().session !== sessionAtStart) {
      throw new ApiError('unauthorized', SESSION_ENDED_MESSAGE, 401)
    }
    throw error
  }

  // The request belonged to a session that is no longer current: drop its data.
  if (sessionAtStart !== null && getAuthState().session !== sessionAtStart) {
    throw new ApiError('unauthorized', SESSION_ENDED_MESSAGE, 401)
  }
  return response
}
