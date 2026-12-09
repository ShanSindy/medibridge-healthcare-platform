import { API_BASE_URL } from '../config/api'
import { recognisedConflictCode, recognisedErrorMessage, type ConflictCode } from './errorMessages'

export type ApiErrorKind =
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'validation'
  | 'conflict'
  | 'rate_limited'
  | 'server'
  | 'http'
  | 'network'
  | 'timeout'
  | 'cancelled'
  | 'invalid_response'
  | 'unavailable'

/** Error raised by data services. `kind` drives which UI state is shown. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number | undefined
  /** Seconds to wait before retrying, when a 429 response says so and the header is readable. */
  readonly retryAfterSeconds: number | undefined
  /** For a 409 about an appointment's version or status: which, so the UI can say what to do. */
  readonly conflictCode: ConflictCode | undefined

  constructor(kind: ApiErrorKind, message: string, status?: number, retryAfterSeconds?: number, conflictCode?: ConflictCode) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
    this.retryAfterSeconds = retryAfterSeconds
    this.conflictCode = conflictCode
  }
}

export function isApiError(error: unknown, kind?: ApiErrorKind): error is ApiError {
  return error instanceof ApiError && (kind === undefined || error.kind === kind)
}

/** A request abandoned by its caller (navigation, a newer query, unmount). Never shown as a failure. */
export function isCancellation(error: unknown): boolean {
  return isApiError(error, 'cancelled')
}

/** Query parameter values. `undefined` and `null` are omitted; nothing else is coerced silently. */
export type QueryValue = string | number | boolean | null | undefined
export type QueryParams = Record<string, QueryValue>

export interface ApiRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  /** Bearer access token. Omitted for public endpoints such as login. */
  token?: string | null
  body?: BodyInit
  /** A value sent as a JSON body (`Content-Type: application/json`); takes the place of `body`. */
  json?: unknown
  query?: QueryParams
  /** `fhir` asks for `application/fhir+json`; both are accepted in the response. */
  accept?: 'json' | 'fhir'
  /** Aborting it cancels the request, including reading the response body. */
  signal?: AbortSignal
  timeoutMs?: number
  baseUrl?: string
}

export interface ApiResponse {
  data: unknown
  status: number
  headers: Headers
}

const DEFAULT_TIMEOUT_MS = 15_000
/** Longest Retry-After honoured; anything larger is treated as unknown. */
const MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60

export function buildUrl(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, '')}/${path.replace(/^\/+/, '')}`
}

/** Encodes query parameters. Throws on values that would be sent ambiguously (NaN, Infinity). */
export function buildQuery(params: QueryParams | undefined): string {
  if (!params) return ''
  const search = new URLSearchParams()
  for (const [name, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue
    if (typeof value === 'number' && !Number.isFinite(value)) {
      throw new ApiError('validation', `The query parameter "${name}" is not a valid number.`)
    }
    search.append(name, String(value))
  }
  const query = search.toString()
  return query ? `?${query}` : ''
}

/**
 * The backend's explanation for a 404, 409 or 422, only when it is a message this client recognises
 * (see services/errorMessages.ts); otherwise null and a generic message is used. Never for 5xx.
 */
export function extractErrorDetail(payload: unknown): string | null {
  return recognisedErrorMessage(payload)
}

/** Whole seconds from a Retry-After header, or undefined (absent, an HTTP date, unreadable cross-origin). */
export function parseRetryAfter(headers: Headers): number | undefined {
  const value = headers.get('Retry-After')?.trim()
  if (!value || !/^\d+$/.test(value)) return undefined
  const seconds = Number(value)
  return seconds <= MAX_RETRY_AFTER_SECONDS ? seconds : undefined
}

function errorFromResponse(status: number, payload: unknown, headers: Headers): ApiError {
  const detail = extractErrorDetail(payload)
  if (status === 401) {
    return new ApiError('unauthorized', 'You are not signed in, or your session has expired.', status)
  }
  if (status === 403) {
    return new ApiError('forbidden', 'Your account does not have permission to access this resource.', status)
  }
  if (status === 404) return new ApiError('not_found', detail ?? 'The requested resource was not found.', status)
  if (status === 409) {
    return new ApiError(
      'conflict',
      detail ?? 'The request conflicts with the current state of the record.',
      status,
      undefined,
      recognisedConflictCode(payload) ?? undefined,
    )
  }
  if (status === 422) return new ApiError('validation', detail ?? 'The request was not valid.', status)
  if (status === 429) {
    const seconds = parseRetryAfter(headers)
    const wait = seconds === undefined ? 'Wait a moment' : `Wait ${seconds} second${seconds === 1 ? '' : 's'}`
    return new ApiError(
      'rate_limited',
      `Too many requests were sent to the MediBridge API. ${wait} and try again.`,
      status,
      seconds,
    )
  }
  if (status >= 500) {
    return new ApiError('server', `The MediBridge API encountered an error (HTTP ${status}). Please try again.`, status)
  }
  return new ApiError('http', `The request failed (HTTP ${status}).`, status)
}

const NOT_JSON = Symbol('not-json')

/** True for application/json, application/fhir+json and other +json media types. */
function isJsonMediaType(contentType: string | null): boolean {
  const type = contentType?.split(';', 1)[0].trim().toLowerCase() ?? ''
  return type === 'application/json' || (type.startsWith('application/') && type.endsWith('+json'))
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text()
  if (!text) return null
  try {
    return JSON.parse(text) as unknown
  } catch {
    return NOT_JSON
  }
}

const CANCELLED_MESSAGE = 'The request was cancelled.'

/** A browser reports a manual redirect as an opaque response; other runtimes return the 3xx itself. */
function isRedirect(response: Response): boolean {
  return response.type === 'opaqueredirect' || (response.status >= 300 && response.status < 400)
}

/**
 * Sends one request to the MediBridge API and returns the parsed JSON body with the status and headers.
 *
 * - `signal` cancels the request and the reading of its body; the result is a `cancelled` error,
 *   which callers should not present as a failure. The timeout is separate and reported as `timeout`.
 * - Redirects are refused (`invalid_response`), so credentials are never sent to a redirect target.
 * - A successful response must be JSON (`application/json` or `application/fhir+json`); anything else
 *   is `invalid_response`. An empty body is `null`. Callers validate the shape.
 * - Every failure is an `ApiError`. Messages are fixed per kind, except 404, 409 and 422, where a
 *   backend explanation is used only if it is one this client recognises (services/errorMessages.ts).
 */
export async function apiFetch(path: string, options: ApiRequestOptions = {}): Promise<ApiResponse> {
  const {
    method = 'GET',
    token,
    json,
    query,
    accept = 'json',
    signal,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    baseUrl = API_BASE_URL,
  } = options
  if (signal?.aborted) throw new ApiError('cancelled', CANCELLED_MESSAGE)
  const url = buildUrl(baseUrl, path) + buildQuery(query)

  const headers: Record<string, string> = {
    Accept: accept === 'fhir' ? 'application/fhir+json, application/json;q=0.9' : 'application/json',
  }
  if (token) headers.Authorization = `Bearer ${token}`
  let body = options.body
  if (json !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(json)
  }

  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const onCallerAbort = () => controller.abort()
  signal?.addEventListener('abort', onCallerAbort, { once: true })

  let response: Response
  let payload: unknown
  try {
    // Redirects are never followed: the token must reach only the configured API, and the backend
    // does not redirect the paths this client requests.
    response = await fetch(url, { method, headers, body, signal: controller.signal, credentials: 'omit', redirect: 'manual' })
    payload = isRedirect(response) ? null : await readJson(response)
  } catch {
    if (signal?.aborted) throw new ApiError('cancelled', CANCELLED_MESSAGE)
    if (timedOut) {
      throw new ApiError('timeout', `The MediBridge API did not respond within ${Math.round(timeoutMs / 1000)} seconds.`)
    }
    throw new ApiError(
      'network',
      `Could not reach the MediBridge API at ${baseUrl}. Check that the backend is running and that this origin is allowed to call it (CORS), or use the development proxy.`,
    )
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', onCallerAbort)
  }
  // A body that finished reading as the caller gave up still belongs to an abandoned request.
  if (signal?.aborted) throw new ApiError('cancelled', CANCELLED_MESSAGE)

  if (isRedirect(response)) {
    throw new ApiError('invalid_response', 'The MediBridge API answered with a redirect, which this client does not follow.', response.status)
  }
  if (!response.ok) throw errorFromResponse(response.status, payload === NOT_JSON ? null : payload, response.headers)
  if (payload === NOT_JSON || (payload !== null && !isJsonMediaType(response.headers.get('Content-Type')))) {
    throw new ApiError('invalid_response', 'The MediBridge API returned a response that is not valid JSON.', response.status)
  }
  return { data: payload, status: response.status, headers: response.headers }
}

/** `apiFetch` for callers that need only the parsed body. */
export async function apiRequest(path: string, options: ApiRequestOptions = {}): Promise<unknown> {
  return (await apiFetch(path, options)).data
}
