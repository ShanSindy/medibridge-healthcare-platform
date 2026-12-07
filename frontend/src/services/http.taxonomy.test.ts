import { afterEach, describe, expect, it, vi } from 'vitest'
import { apiFetch, apiRequest, ApiError, buildQuery, extractErrorDetail, isCancellation, parseRetryAfter } from './http'

const BASE = 'http://api.test'

function respond(body: string, status: number, headers: Record<string, string> = {}): Response {
  return new Response(body, { status, headers })
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  respond(JSON.stringify(body), status, { 'Content-Type': 'application/json', ...headers })

async function captureError(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError)
    return error as ApiError
  }
  throw new Error('Expected the request to fail')
}

function stub(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.useRealTimers()
})

describe('buildQuery', () => {
  it('encodes values, omits undefined and null, and keeps zero and false', () => {
    expect(buildQuery({ family: 'O’Brien & Co', limit: 0, include_details: false, given: undefined, x: null })).toBe(
      '?family=O%E2%80%99Brien+%26+Co&limit=0&include_details=false',
    )
  })

  it('returns an empty string when nothing is sent', () => {
    expect(buildQuery(undefined)).toBe('')
    expect(buildQuery({ a: undefined })).toBe('')
  })

  it.each([Number.NaN, Number.POSITIVE_INFINITY])('refuses %s rather than sending it', (value) => {
    expect(() => buildQuery({ limit: value })).toThrow(ApiError)
  })

  it('is applied to requests', async () => {
    const fetchMock = stub(json([]))
    await apiRequest('/patients', { baseUrl: BASE, query: { family: 'smith', limit: 25, offset: undefined } })
    expect(fetchMock.mock.calls[0][0]).toBe(`${BASE}/patients?family=smith&limit=25`)
  })
})

describe('error taxonomy', () => {
  it.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'not_found'],
    [409, 'conflict'],
    [422, 'validation'],
    [429, 'rate_limited'],
    [500, 'server'],
    [503, 'server'],
    [400, 'http'],
    [418, 'http'],
  ] as const)('classifies HTTP %i as %s', async (status, kind) => {
    stub(json({ detail: 'Synthetic detail' }, status))
    const error = await captureError(apiRequest('/x', { baseUrl: BASE }))
    expect(error.kind).toBe(kind)
    expect(error.status).toBe(status)
  })

  it('uses fixed messages for 401 and 403 rather than the server text', async () => {
    stub(json({ detail: 'Token signature mismatch for user 12' }, 401))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).message).not.toContain('signature')
    stub(json({ detail: 'Role scheduler lacks audit:read' }, 403))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).message).not.toContain('scheduler')
  })

  it('shows the backend explanation for 404, 409 and 422 when it is a recognised message', async () => {
    stub(json({ detail: 'Patient not found' }, 404))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).message).toBe('Patient not found')
    stub(json({ detail: 'A provider with this email already exists.' }, 409))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).message).toBe('A provider with this email already exists.')
    stub(json({ detail: [{ loc: ['query', 'limit'], msg: 'Input should be a valid integer', type: 'int_parsing' }] }, 422))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).message).toBe('Limit must be a whole number.')
  })

  it('falls back to a fixed message when the error body is not JSON', async () => {
    stub(respond('Internal Server Error', 500, { 'Content-Type': 'text/plain' }))
    const error = await captureError(apiRequest('/x', { baseUrl: BASE }))
    expect(error.kind).toBe('server')
    expect(error.message).not.toContain('Internal Server Error')
  })

  it('reads FHIR OperationOutcome diagnostics', async () => {
    stub(
      respond(
        JSON.stringify({
          resourceType: 'OperationOutcome',
          issue: [{ severity: 'error', code: 'not-found', diagnostics: 'Patient not found' }],
        }),
        404,
        { 'Content-Type': 'application/fhir+json' },
      ),
    )
    const error = await captureError(apiRequest('/fhir/Patient/99', { baseUrl: BASE, accept: 'fhir' }))
    expect(error.kind).toBe('not_found')
    expect(error.message).toBe('Patient not found')
  })

  describe('privacy: unrecognised backend text is never shown', () => {
    const SENSITIVE = [
      ['a patient identifier', 'Patient MRN-0042 (Jane Synthetic) not found'],
      ['a submitted value', "Invalid value 'jane.synthetic@example.test' for email"],
      ['a credential', 'Token eyJhbGciOiJIUzI1NiJ9.synthetic.signature is expired'],
      ['a raw exception', 'psycopg.errors.UniqueViolation: duplicate key value violates unique constraint "patients_mrn_key"'],
      ['a str(exception) 422', 'received_to must be later than received_from (2026-12-01T00:00:00+00:00)'],
      ['a known message with extra text', 'Patient not found: id 42'],
      ['control characters', 'Patient not found\u0007'],
    ] as const

    it.each(SENSITIVE)('a 404/409/422 carrying %s gets the generic message', async (_name, detail) => {
      for (const [status, generic] of [
        [404, 'The requested resource was not found.'],
        [409, 'The request conflicts with the current state of the record.'],
        [422, 'The request was not valid.'],
      ] as const) {
        stub(json({ detail }, status))
        const error = await captureError(apiRequest('/x', { baseUrl: BASE }))
        expect(error.message).toBe(generic)
      }
    })

    it('ignores the backend msg in validation lists and never shows values from loc', () => {
      expect(
        extractErrorDetail({ detail: [{ loc: ['body', 'email'], msg: 'jane@example.test is taken', type: 'value_error' }] }),
      ).toBe('Email is not valid.')
      for (const loc of [['body', 'MRN-0042'], ['body', 'jane@example.test'], ['body', '?'], ['body', 0], ['header', 'authorization']]) {
        expect(extractErrorDetail({ detail: [{ loc, msg: 'x', type: 'missing' }] })).toBe('A value is required.')
      }
    })

    it('shows only recognised contract field labels, never a field-shaped value from loc', () => {
      // Lower-case snake_case values that look like field names but are not contract fields.
      for (const name of ['jane_synthetic', 'thompson', 'hiv_positive', 'oncology_referral', 'secret_token', 'is_admin']) {
        for (const location of ['body', 'query', 'path']) {
          expect(extractErrorDetail({ detail: [{ loc: [location, name], msg: name, type: 'value_error' }] })).toBe(
            'A value is not valid.',
          )
        }
      }
      expect(extractErrorDetail({ detail: [{ loc: ['query', '_count'], msg: '', type: 'less_than_equal' }] })).toBe(
        'Page size is too large.',
      )
      expect(extractErrorDetail({ detail: [{ loc: ['path', 'appointment_id'], msg: '', type: 'int_parsing' }] })).toBe(
        'Appointment ID must be a whole number.',
      )
    })

    it('rejects validation lists with unexpected entries, and caps how many are listed', () => {
      expect(extractErrorDetail({ detail: [{ msg: 'Patient Jane Synthetic is invalid' }] })).toBeNull()
      expect(extractErrorDetail({ detail: ['raw text'] })).toBeNull()
      const many = Array.from({ length: 8 }, () => ({ loc: ['query', 'limit'], msg: '', type: 'missing' }))
      expect(extractErrorDetail({ detail: many })).toBe('Limit is required (and other problems).')
    })

    it('shows an OperationOutcome only when every diagnostic is recognised', () => {
      const outcome = (...diagnostics: string[]) => ({
        resourceType: 'OperationOutcome',
        issue: diagnostics.map((text) => ({ severity: 'error', code: 'not-found', diagnostics: text })),
      })
      expect(extractErrorDetail(outcome('Patient not found'))).toBe('Patient not found')
      expect(extractErrorDetail(outcome('Patient not found', 'MRN-0042 belongs to Jane Synthetic'))).toBeNull()
      expect(extractErrorDetail(outcome())).toBeNull()
    })
  })

  describe('rate limiting', () => {
    it('reports Retry-After in seconds when the header is readable', async () => {
      stub(json({ detail: 'Too many requests.' }, 429, { 'Retry-After': '30' }))
      const error = await captureError(apiRequest('/auth/login', { baseUrl: BASE }))
      expect(error.kind).toBe('rate_limited')
      expect(error.retryAfterSeconds).toBe(30)
      expect(error.message).toContain('Wait 30 seconds')
    })

    it('does not invent a wait when Retry-After is missing (it is not exposed cross-origin)', async () => {
      stub(json({ detail: 'Too many requests.' }, 429))
      const error = await captureError(apiRequest('/x', { baseUrl: BASE }))
      expect(error.retryAfterSeconds).toBeUndefined()
      expect(error.message).toContain('Wait a moment')
    })

    it.each(['Wed, 21 Oct 2026 07:28:00 GMT', '-5', '1.5', '86401', ''])('ignores Retry-After "%s"', (value) => {
      expect(parseRetryAfter(new Headers({ 'Retry-After': value }))).toBeUndefined()
    })
  })
})

describe('response validation', () => {
  it.each(['application/json', 'application/json; charset=utf-8', 'application/fhir+json'])(
    'accepts %s',
    async (type) => {
      stub(respond('{"ok":true}', 200, { 'Content-Type': type }))
      await expect(apiRequest('/x', { baseUrl: BASE })).resolves.toEqual({ ok: true })
    },
  )

  it('rejects JSON-looking text served with another media type (e.g. an HTML fallback page)', async () => {
    stub(respond('{"ok":true}', 200, { 'Content-Type': 'text/html' }))
    expect((await captureError(apiRequest('/x', { baseUrl: BASE }))).kind).toBe('invalid_response')
  })

  it('returns null for an empty successful body', async () => {
    stub(new Response(null, { status: 204 }))
    await expect(apiRequest('/x', { baseUrl: BASE })).resolves.toBeNull()
  })

  it('returns the status and headers with the data', async () => {
    stub(json([1, 2], 200, { 'X-Total-Count': '42' }))
    const response = await apiFetch('/x', { baseUrl: BASE })
    expect(response.data).toEqual([1, 2])
    expect(response.headers.get('X-Total-Count')).toBe('42')
  })
})

describe('cancellation', () => {
  it('makes no request when the signal is already aborted', async () => {
    const fetchMock = stub(json([]))
    const controller = new AbortController()
    controller.abort()
    const error = await captureError(apiRequest('/x', { baseUrl: BASE, signal: controller.signal }))
    expect(error.kind).toBe('cancelled')
    expect(isCancellation(error)).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('aborts the underlying fetch and reports cancelled, not network or timeout', async () => {
    let fetchSignal: AbortSignal | undefined
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            fetchSignal = init.signal ?? undefined
            init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
          }),
      ),
    )
    const controller = new AbortController()
    const pending = captureError(apiRequest('/x', { baseUrl: BASE, signal: controller.signal }))
    await Promise.resolve()
    controller.abort()

    expect((await pending).kind).toBe('cancelled')
    expect(fetchSignal?.aborted).toBe(true)
  })

  it('discards a body that finishes reading after the caller cancelled', async () => {
    let finishBody!: (text: string) => void
    const response = {
      ok: true,
      status: 200,
      headers: new Headers({ 'Content-Type': 'application/json' }),
      text: () =>
        new Promise<string>((resolve) => {
          finishBody = resolve
        }),
    } as unknown as Response
    stub(response)
    const controller = new AbortController()
    const pending = captureError(apiRequest('/x', { baseUrl: BASE, signal: controller.signal }))
    await vi.waitFor(() => expect(finishBody).toBeTypeOf('function'))

    controller.abort()
    finishBody('[{"id": 1}]')

    expect((await pending).kind).toBe('cancelled')
  })

  it('still reports a timeout as a timeout when a caller signal is present', async () => {
    vi.useFakeTimers()
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
          }),
      ),
    )
    const pending = captureError(
      apiRequest('/x', { baseUrl: BASE, timeoutMs: 1000, signal: new AbortController().signal }),
    )
    await vi.advanceTimersByTimeAsync(1000)
    expect((await pending).kind).toBe('timeout')
  })
})
