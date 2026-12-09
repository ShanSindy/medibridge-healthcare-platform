import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { API_BASE_URL } from '../config/api'
import { getAuthState, signIn, signOut } from '../services/auth'
import { isApiError } from '../services/http'
import { listAuditEvents, listHl7Messages } from './activity'
import { listAppointments } from './appointments'
import {
  addDays,
  DEFAULT_TREND_DAYS,
  getDashboardTrends,
  MAX_TREND_DAYS,
  parseDashboardSummary,
  parseDashboardTrends,
  trendWindowEnding,
  trendWindowProblem,
  utcDate,
} from './dashboard'
import { searchPatients, searchProviders } from './directory'
import {
  followFhirLink,
  parseSearchBundle,
  readFhir,
  resolveFhirLink,
  searchFhir,
  type FhirPageLink,
} from './fhir'
import { checkPageRequest, parseTotalCount, serverPage } from './pagination'
import { InvalidResponseError, isoDate, isoDateTime, oneOf } from './validate'

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

function json(body: unknown, headers: Record<string, string> = {}, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

const fhirJson = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/fhir+json' } })

/** Signed in as a synthetic user; protected requests are answered by `handler`. */
async function signedInWith(handler: (url: URL, init: RequestInit) => Response) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), 'http://localhost')
    if (url.pathname.endsWith('/auth/login')) {
      return Promise.resolve(json({ access_token: 'synthetic-token', token_type: 'bearer', expires_in: 1800 }))
    }
    if (url.pathname.endsWith('/auth/me')) return Promise.resolve(json({ id: 1, username: 'synthetic', role: 'admin' }))
    return Promise.resolve(handler(url, init))
  })
  vi.stubGlobal('fetch', fetchMock)
  await signIn('synthetic', 'synthetic-password')
  const calls = () =>
    fetchMock.mock.calls
      .map(([input]) => new URL(String(input), 'http://localhost'))
      .filter((url) => !url.pathname.includes('/auth/'))
  return { fetchMock, calls }
}

async function invalidPath(promise: Promise<unknown> | (() => unknown)): Promise<string> {
  try {
    await (typeof promise === 'function' ? promise() : promise)
  } catch (error) {
    expect(error).toBeInstanceOf(InvalidResponseError)
    expect((error as Error).message).toBe('The MediBridge API returned data in an unexpected format.')
    return (error as InvalidResponseError).path
  }
  throw new Error('Expected an invalid response')
}

afterEach(() => {
  signOut()
})

/* ------------------------------------------------------------------ */
/* Validation primitives                                               */
/* ------------------------------------------------------------------ */

describe('validators', () => {
  it('accepts real calendar dates only', async () => {
    expect(isoDate('2024-02-29', 'd')).toBe('2024-02-29')
    for (const bad of ['2023-02-29', '2026-13-01', '2026-1-1', '2026-12-06T00:00:00Z', 20261206]) {
      await invalidPath(() => isoDate(bad, 'd'))
    }
  })

  it('accepts timezone-aware timestamps and rejects naive ones', async () => {
    expect(isoDateTime('2026-12-06T09:30:00.123456+00:00', 't')).toBeTruthy()
    expect(isoDateTime('2026-12-06T09:30:00Z', 't')).toBeTruthy()
    for (const bad of ['2026-12-06T09:30:00', '2026-12-06', 'yesterday', null]) await invalidPath(() => isoDateTime(bad, 't'))
  })

  it('never puts the offending value in the error', async () => {
    const error = await Promise.resolve()
      .then(() => oneOf('Jane Synthetic-Doe', 'items[0].outcome', ['success', 'failure'] as const))
      .catch((caught: Error) => caught)
    expect((error as Error).message).not.toContain('Jane')
    expect((error as InvalidResponseError).path).toBe('items[0].outcome')
  })
})

/* ------------------------------------------------------------------ */
/* Pagination primitives                                               */
/* ------------------------------------------------------------------ */

describe('pagination', () => {
  it.each([
    [{ limit: 0, offset: 0 }],
    [{ limit: 101, offset: 0 }],
    [{ limit: 1.5, offset: 0 }],
    [{ limit: 10, offset: -1 }],
  ])('refuses %o before any request', (page) => {
    expect(() => checkPageRequest(page)).toThrow(RangeError)
  })

  it('reads X-Total-Count, returns null when it is absent, and rejects malformed values', async () => {
    expect(parseTotalCount(new Headers({ 'X-Total-Count': '42' }))).toBe(42)
    expect(parseTotalCount(new Headers())).toBeNull()
    for (const bad of ['-1', 'many', '4.2', '']) await invalidPath(() => parseTotalCount(new Headers({ 'X-Total-Count': bad })))
  })

  it('reports an exact "more" flag when the total is known', () => {
    expect(serverPage([1, 2], { limit: 2, offset: 0 }, 3)).toMatchObject({ total: 3, mayHaveMore: true })
    expect(serverPage([3], { limit: 2, offset: 2 }, 3)).toMatchObject({ total: 3, mayHaveMore: false })
    expect(serverPage([], { limit: 2, offset: 4 }, 3)).toMatchObject({ total: 3, mayHaveMore: false })
  })

  it('never invents a total; without one only a short page proves the end', () => {
    expect(serverPage([1, 2], { limit: 2, offset: 0 }, null)).toMatchObject({ total: null, mayHaveMore: true })
    expect(serverPage([1], { limit: 2, offset: 0 }, null)).toMatchObject({ total: null, mayHaveMore: false })
  })

  it('rejects a page larger than requested or one that overruns the reported total', async () => {
    expect(await invalidPath(() => serverPage([1, 2, 3], { limit: 2, offset: 0 }, null))).toBe('items')
    expect(await invalidPath(() => serverPage([1, 2], { limit: 2, offset: 2 }, 3))).toBe('X-Total-Count')
  })
})

/* ------------------------------------------------------------------ */
/* Dashboard                                                           */
/* ------------------------------------------------------------------ */

const fullSummary = {
  as_of: '2026-12-06T09:30:00.000000Z',
  patients: {
    total: 12,
    by_gender: { male: 5, female: 5, other: 1, unknown: 1, unrecognized: 0 },
    age_bands: { '0-17': 2, '18-39': 4, '40-64': 4, '65+': 2, invalid_dob: 0 },
  },
  providers: { total: 3 },
  appointments: {
    today: { scheduled: 2, completed: 1, cancelled: 0 },
    upcoming_scheduled_7_days: 5,
    by_status: { scheduled: 8, completed: 10, cancelled: 2 },
  },
  hl7: { processed_today: 4, processed_total: 40, by_message_type: { 'ADT^A04': 30, 'ADT^A08': 10, unrecognized: 0 } },
}

describe('dashboard decoders', () => {
  it('decodes the summary, keeping the backend aliases', () => {
    const summary = parseDashboardSummary(fullSummary)
    expect(summary.patients?.ageBands).toEqual({ '0-17': 2, '18-39': 4, '40-64': 4, '65+': 2, invalidDob: 0 })
    expect(summary.hl7?.byMessageType['ADT^A04']).toBe(30)
    expect(summary.appointments?.upcomingScheduled7Days).toBe(5)
  })

  it('leaves sections the role may not see absent, never zero', () => {
    const summary = parseDashboardSummary({ as_of: fullSummary.as_of, providers: { total: 3 } })
    expect(summary.patients).toBeUndefined()
    expect(summary.hl7).toBeUndefined()
    expect(summary.providers).toEqual({ total: 3 })
  })

  it('rejects negative or missing counts', async () => {
    const broken = structuredClone(fullSummary)
    broken.patients.by_gender.male = -1
    expect(await invalidPath(() => parseDashboardSummary(broken))).toBe('patients.by_gender.male')
    expect(await invalidPath(() => parseDashboardSummary({ ...fullSummary, as_of: '2026-12-06T09:30:00' }))).toBe('as_of')
  })

  const trends = (days: number, length = days) => ({
    as_of: '2026-12-06T09:30:00.000000Z',
    window: { from: '2026-12-05', to: '2026-12-06', days, timezone: 'UTC' },
    providers: { series: Array.from({ length }, (_, i) => ({ date: `2026-12-0${5 + i}`, created: i })) },
  })

  it('decodes trends and requires one entry per day of the window', async () => {
    expect(parseDashboardTrends(trends(2)).providers).toEqual([
      { date: '2026-12-05', created: 0 },
      { date: '2026-12-06', created: 1 },
    ])
    expect(await invalidPath(() => parseDashboardTrends(trends(2, 1)))).toBe('providers.series')
  })

  it('sends the window as from/to', async () => {
    const { calls } = await signedInWith(() => json(trends(2)))
    await getDashboardTrends({ from: '2026-12-05', to: '2026-12-06' })
    expect(calls()[0].search).toBe('?from=2026-12-05&to=2026-12-06')
  })

  it('omits the window to get the backend default', async () => {
    const { calls } = await signedInWith(() => json(trends(2)))
    await getDashboardTrends()
    expect(calls()[0].search).toBe('')
  })

  it('requires a UTC window whose day count, bounds and series dates agree', async () => {
    const shifted = trends(2)
    shifted.providers.series[1].date = '2026-12-07'
    expect(await invalidPath(() => parseDashboardTrends(shifted))).toBe('providers.series[1].date')
    const reversed = trends(2)
    reversed.providers.series.reverse()
    expect(await invalidPath(() => parseDashboardTrends(reversed))).toBe('providers.series[0].date')
    expect(await invalidPath(() => parseDashboardTrends({ ...trends(2), window: { ...trends(2).window, days: 3 } }))).toBe(
      'window.days',
    )
    expect(
      await invalidPath(() => parseDashboardTrends({ ...trends(2), window: { ...trends(2).window, timezone: 'America/New_York' } })),
    ).toBe('window.timezone')
    const long = { as_of: '2026-12-06T09:30:00.000000Z', window: { from: '2026-09-07', to: '2026-12-06', days: 91, timezone: 'UTC' } }
    expect(await invalidPath(() => parseDashboardTrends(long))).toBe('window.days')
  })

  it('accepts a section-less trends response for a role that sees no series', () => {
    const bare = parseDashboardTrends({ as_of: '2026-12-06T09:30:00.000000Z', window: trends(2).window })
    expect(bare.appointments).toBeUndefined()
    expect(bare.hl7).toBeUndefined()
    expect(bare.providers).toBeUndefined()
  })
})

describe('trend window rules (checked before any request)', () => {
  const today = '2026-12-06'

  it('works in UTC calendar dates', () => {
    expect(utcDate('2026-12-06T23:30:00-05:00')).toBe('2026-12-07')
    expect(utcDate('2026-12-07T00:30:00+02:00')).toBe('2026-12-06')
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
    expect(addDays('2028-02-28', 1)).toBe('2028-02-29')
    expect(trendWindowEnding(today, DEFAULT_TREND_DAYS)).toEqual({ from: '2026-11-07', to: today })
    expect(trendWindowEnding(today, MAX_TREND_DAYS)).toEqual({ from: '2026-09-08', to: today })
  })

  it.each([
    [{ from: '2026-11-07', to: today }, null],
    [{ from: today, to: today }, null],
    [{ from: '2026-09-08', to: today }, null],
    [{ from: '', to: today }, 'Enter both a start and an end date.'],
    [{ from: '2026-11-07', to: '' }, 'Enter both a start and an end date.'],
    [{ from: '2026-02-30', to: today }, 'Enter dates as YYYY-MM-DD.'],
    [{ from: '12/01/2026', to: today }, 'Enter dates as YYYY-MM-DD.'],
    [{ from: today, to: '2026-12-01' }, 'The start date must not be after the end date.'],
    [{ from: today, to: '2026-12-07' }, 'The end date must not be after today (2026-12-06, UTC).'],
    [{ from: '2026-09-07', to: today }, 'Choose a range of at most 90 days.'],
  ])('%j -> %s', (window, problem) => {
    expect(trendWindowProblem(window, today)).toBe(problem)
  })
})

/* ------------------------------------------------------------------ */
/* Appointments                                                        */
/* ------------------------------------------------------------------ */

const appointment = {
  id: 1,
  patient_id: 2,
  provider_id: 3,
  starts_at: '2026-12-07T09:00:00Z',
  ends_at: '2026-12-07T09:30:00Z',
  reason: null,
  status: 'scheduled',
  created_at: '2026-12-01T08:00:00Z',
  version: 1,
}

describe('listAppointments', () => {
  it('returns a complete list when only filters are sent', async () => {
    const { calls } = await signedInWith(() => json([appointment]))
    const result = await listAppointments({ status: 'scheduled' })
    expect(result).toEqual({ kind: 'complete', items: [expect.objectContaining({ id: 1, patientId: 2 })] })
    expect(calls()[0].search).toBe('?status=scheduled')
  })

  it('returns a page with the server total', async () => {
    const { calls } = await signedInWith(() => json([appointment], { 'X-Total-Count': '41' }))
    const result = await listAppointments({
      startsFrom: '2026-12-07T00:00:00+00:00',
      includeDetails: true,
      page: { limit: 1, offset: 0 },
    })
    expect(result).toMatchObject({ kind: 'page', total: 41, mayHaveMore: true })
    expect(calls()[0].searchParams.get('include_details')).toBe('true')
  })

  it('refuses naive time bounds before any request', async () => {
    const { calls } = await signedInWith(() => json([]))
    await expect(listAppointments({ startsFrom: '2026-12-07T00:00:00' })).rejects.toThrow(RangeError)
    expect(calls()).toHaveLength(0)
  })

  it('rejects an unknown status', async () => {
    await signedInWith(() => json([{ ...appointment, status: 'no_show' }]))
    expect(await invalidPath(listAppointments())).toBe('appointments[0].status')
  })
})

/* ------------------------------------------------------------------ */
/* Patients and providers search                                       */
/* ------------------------------------------------------------------ */

describe('directory search', () => {
  const patient = { id: 1, first_name: 'Synthetic', last_name: 'Person', date_of_birth: '1990-01-01', gender: 'other' }

  it('sends a page and reports X-Total-Count', async () => {
    const { calls } = await signedInWith(() => json([patient], { 'X-Total-Count': '26' }))
    const result = await searchPatients({ family: '  per ', page: { limit: 25, offset: 25 } })
    expect(calls()[0].search).toBe('?family=per&limit=25&offset=25')
    expect(result).toMatchObject({ kind: 'page', total: 26, mayHaveMore: false })
  })

  it('rejects a page without X-Total-Count instead of inventing a total', async () => {
    const provider = { id: 1, first_name: 'Synthetic', last_name: 'Person', specialty: 'Cardiology', created_at: '2026-01-01T00:00:00Z' }
    await signedInWith(() => json([patient]))
    expect(await invalidPath(searchPatients({ page: { limit: 25, offset: 0 } }))).toBe('X-Total-Count')
    await signedInWith(() => json([provider]))
    expect(await invalidPath(searchProviders({ page: { limit: 24, offset: 0 } }))).toBe('X-Total-Count')
  })

  it('treats a filter without a page as every match', async () => {
    await signedInWith(() => json([patient], { 'X-Total-Count': '1' }))
    expect(await searchPatients({ given: 'syn' })).toMatchObject({ kind: 'complete' })
  })

  it('refuses a search with no filter and no page (it would silently return everything)', async () => {
    const { calls } = await signedInWith(() => json([]))
    await expect(searchProviders({ name: '   ' })).rejects.toThrow(RangeError)
    expect(calls()).toHaveLength(0)
  })
})

/* ------------------------------------------------------------------ */
/* HL7 and audit activity                                              */
/* ------------------------------------------------------------------ */

describe('activity lists', () => {
  const page = { limit: 2, offset: 0 }
  const message = {
    id: 9,
    sending_application: 'SYN_APP',
    sending_facility: 'SYN_FAC',
    message_type: 'ADT^A04',
    status: 'processed',
    received_at: '2026-12-06T08:00:00.123456+00:00',
  }
  const event = {
    id: 3,
    user_id: null,
    action: 'login',
    resource_type: 'user',
    resource_id: null,
    outcome: 'failure',
    created_at: '2026-12-06T08:00:00+00:00',
  }

  it('decodes HL7 message pages without inventing a total', async () => {
    const { calls } = await signedInWith(() => json({ limit: 2, offset: 0, items: [message, message] }))
    const result = await listHl7Messages({ page, messageType: 'ADT^A04' })
    expect(result).toMatchObject({ kind: 'page', total: null, mayHaveMore: true })
    expect(calls()[0].searchParams.get('message_type')).toBe('ADT^A04')
  })

  it('decodes audit events and validates the outcome', async () => {
    await signedInWith(() => json({ limit: 2, offset: 0, items: [event] }))
    expect(await listAuditEvents({ page })).toMatchObject({ items: [{ userId: null, outcome: 'failure' }], mayHaveMore: false })

    await signedInWith(() => json({ limit: 2, offset: 0, items: [{ ...event, outcome: 'maybe' }] }))
    expect(await invalidPath(listAuditEvents({ page }))).toBe('items[0].outcome')
  })

  it('rejects an envelope that does not echo the requested page', async () => {
    await signedInWith(() => json({ limit: 50, offset: 0, items: [] }))
    expect(await invalidPath(listHl7Messages({ page }))).toBe('limit')
    await signedInWith(() => json({ limit: 2, offset: 2, items: [] }))
    expect(await invalidPath(listAuditEvents({ page }))).toBe('offset')
  })

  it('surfaces 403 for a non-admin as forbidden', async () => {
    await signedInWith(() => json({ detail: 'Forbidden' }, {}, 403))
    const error = await listAuditEvents({ page }).catch((caught) => caught)
    expect(isApiError(error, 'forbidden')).toBe(true)
  })
})

/* ------------------------------------------------------------------ */
/* FHIR                                                                */
/* ------------------------------------------------------------------ */

describe('resolveFhirLink', () => {
  const API = 'https://api.medibridge.test/v1'
  const PAGE = 'https://app.medibridge.test'
  const resolve = (url: unknown, type: 'Patient' | 'Practitioner' = 'Patient') => resolveFhirLink(url, type, API, PAGE)

  it('resolves the backend’s path-only links against the API root', () => {
    expect(resolve('/fhir/Patient?family=syn&_count=10&_offset=10')).toBe('/fhir/Patient?family=syn&_count=10&_offset=10')
  })

  it('accepts an absolute link on the API’s own origin and base path', () => {
    expect(resolve(`${API}/fhir/Patient?_count=10&_offset=20`)).toBe('/fhir/Patient?_count=10&_offset=20')
  })

  it('resolves against a same-origin API path such as /api', () => {
    expect(resolveFhirLink('/fhir/Patient?_offset=10', 'Patient', '/api', PAGE)).toBe('/fhir/Patient?_offset=10')
  })

  it.each([
    ['another origin', 'https://evil.test/v1/fhir/Patient?_offset=10'],
    ['a protocol-relative URL', '//evil.test/fhir/Patient'],
    ['another scheme', 'javascript:alert(1)'],
    ['plain http on the API host', 'http://api.medibridge.test/v1/fhir/Patient'],
    ['another port', 'https://api.medibridge.test:8443/v1/fhir/Patient'],
    ['embedded credentials', 'https://user:pw@api.medibridge.test/v1/fhir/Patient'],
    ['a path outside the API base', 'https://api.medibridge.test/admin/fhir/Patient'],
    ['path traversal', '/fhir/../auth/me'],
    ['another resource type', '/fhir/Practitioner?_offset=10'],
    ['a resource read instead of a search', '/fhir/Patient/12'],
    ['an unexpected parameter', '/fhir/Patient?_offset=10&redirect=https://evil.test'],
    ['a non-numeric offset', '/fhir/Patient?_offset=-1'],
    ['a fragment', '/fhir/Patient?_offset=10#x'],
    ['a backslash', '/fhir\\Patient'],
    ['whitespace', '/fhir/Patient?_offset=10 '],
    ['a non-string', 42],
    ['an encoded traversal', '/fhir/%2e%2e/auth/me'],
    ['an encoded slash', '/fhir/Patient%2F..%2F..%2Fauth%2Fme'],
    ['a trailing slash', '/fhir/Patient/'],
    ['a sibling of the API base path', 'https://api.medibridge.test/v1x/fhir/Patient'],
    ['a relative path without a leading slash', 'fhir/Patient'],
    ['a data URL', 'data:text/plain,fhir/Patient'],
    ['a newline', `/fhir/Patient?_offset=10${String.fromCharCode(10)}`],
    ['an @ authority trick', 'https://api.medibridge.test@evil.test/v1/fhir/Patient'],
    ['a scheme-relative backslash', `/${String.fromCharCode(92)}evil.test/fhir/Patient`],
    ['a repeated _count hiding a bad value', '/fhir/Patient?_count=5&_count=abc'],
    ['a repeated _offset', '/fhir/Patient?_offset=10&_offset=20'],
    ['a repeated search parameter', '/fhir/Patient?family=A&family=B'],
  ])('refuses %s', (_name, url) => {
    expect(resolve(url)).toBeNull()
  })
})

describe('FHIR search', () => {
  const bundle = (links: Array<{ relation: string; url: string }>) => ({
    resourceType: 'Bundle',
    type: 'searchset',
    total: 12,
    link: links,
    entry: [{ fullUrl: 'http://elsewhere.test/fhir/Patient/1', resource: { resourceType: 'Patient', id: '1' } }],
  })

  it('decodes a searchset with its total and trusted navigation links', () => {
    const page = parseSearchBundle(bundle([{ relation: 'next', url: '/fhir/Patient?_count=1&_offset=1' }]), 'Patient')
    expect(page).toMatchObject({ total: 12, next: '/fhir/Patient?_count=1&_offset=1', previous: null })
    expect(page.resources).toHaveLength(1)
  })

  it('treats an untrusted navigation link as an invalid response', async () => {
    expect(
      await invalidPath(() => parseSearchBundle(bundle([{ relation: 'next', url: 'https://evil.test/fhir/Patient' }]), 'Patient')),
    ).toBe('link.next')
  })

  it('rejects entries of another resource type', async () => {
    const mixed = bundle([])
    mixed.entry[0].resource.resourceType = 'Practitioner'
    expect(await invalidPath(() => parseSearchBundle(mixed, 'Patient'))).toBe('entry[0].resource.resourceType')
  })

  it('asks for FHIR JSON with the search parameters for the type', async () => {
    const { fetchMock, calls } = await signedInWith(() => fhirJson(bundle([])))
    await searchFhir('Patient', { family: ' syn ', specialty: 'ignored', count: 5 })
    expect(calls()[0].search).toBe('?_count=5&family=syn')
    const headers = fetchMock.mock.calls.at(-1)?.[1]?.headers as Record<string, string>
    expect(headers.Accept).toContain('application/fhir+json')
  })

  it('refuses an out-of-range _count before any request', async () => {
    const { calls } = await signedInWith(() => fhirJson(bundle([])))
    await expect(searchFhir('Patient', { count: 101 })).rejects.toThrow(RangeError)
    expect(calls()).toHaveLength(0)
  })

  it('follows a trusted link to the API and never sends the token elsewhere', async () => {
    const { fetchMock, calls } = await signedInWith(() => fhirJson(bundle([])))
    await followFhirLink('/fhir/Patient?_offset=1' as FhirPageLink, 'Patient')
    expect(calls()[0].href).toBe(`${new URL(API_BASE_URL.replace(/\/+$/, '') + '/fhir/Patient?_offset=1', 'http://localhost')}`)

    const before = fetchMock.mock.calls.length
    await expect(followFhirLink('https://evil.test/fhir/Patient' as FhirPageLink, 'Patient')).rejects.toThrow(RangeError)
    expect(fetchMock.mock.calls.length).toBe(before)
  })

  it('refuses a redirect instead of following it with the token', async () => {
    const { fetchMock } = await signedInWith(
      () => new Response(null, { status: 307, headers: { Location: 'https://evil.test/fhir/Patient' } }),
    )
    const error = await followFhirLink('/fhir/Patient?_offset=1' as FhirPageLink, 'Patient').catch((caught) => caught)
    expect(isApiError(error, 'invalid_response')).toBe(true)
    const [, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
    expect(init.redirect).toBe('manual')
    expect(fetchMock.mock.calls.every(([input]) => !String(input).includes('evil.test'))).toBe(true)
  })

  it('refuses an opaque (browser) redirect response', async () => {
    await signedInWith(() => ({ type: 'opaqueredirect', status: 0, ok: false, headers: new Headers() }) as Response)
    const error = await searchFhir('Patient').catch((caught) => caught)
    expect(isApiError(error, 'invalid_response')).toBe(true)
  })

  it('reports a page request cancelled during navigation as cancelled, without ending the session', async () => {
    const { fetchMock } = await signedInWith(() => fhirJson(bundle([])))
    fetchMock.mockImplementation(
      (_input: RequestInfo | URL, init: RequestInit = {}) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        }),
    )
    const controller = new AbortController()
    const pending = followFhirLink('/fhir/Patient?_offset=1' as FhirPageLink, 'Patient', { signal: controller.signal }).catch(
      (caught) => caught,
    )
    controller.abort()
    expect(isApiError(await pending, 'cancelled')).toBe(true)
    expect(getAuthState().endedReason).toBeNull()
    expect(getAuthState().session).not.toBeNull()
  })

  it('drops a page that arrives after the session was replaced', async () => {
    let reply!: (response: Response) => void
    const { fetchMock } = await signedInWith(() => fhirJson(bundle([])))
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => (reply = resolve)))
    const pending = followFhirLink('/fhir/Patient?_offset=1' as FhirPageLink, 'Patient').catch((caught) => caught)
    await vi.waitFor(() => expect(reply).toBeTypeOf('function'))

    signOut()
    fetchMock.mockImplementation((input: RequestInfo | URL) =>
      Promise.resolve(
        String(input).endsWith('/auth/login')
          ? json({ access_token: 'synthetic-token', token_type: 'bearer', expires_in: 1800 })
          : json({ id: 2, username: 'other', role: 'admin' }),
      ),
    )
    await signIn('other', 'synthetic-password')
    reply(fhirJson(bundle([])))

    const outcome = await pending
    expect(isApiError(outcome, 'unauthorized')).toBe(true)
    expect((outcome as Error).message).toMatch(/session ended/)
  })

  it('reads one resource and checks that the id matches', async () => {
    await signedInWith(() => fhirJson({ resourceType: 'Patient', id: '7' }))
    await expect(readFhir('Patient', '7')).resolves.toMatchObject({ id: '7' })
    expect(await invalidPath(readFhir('Patient', '8'))).toBe('resource.id')
    await expect(readFhir('Patient', '../auth/me')).rejects.toThrow(RangeError)
  })

  it.each(['.', '..', '...'])('refuses the dot-segment id %j before any request', async (id) => {
    const { calls } = await signedInWith(() => fhirJson({ resourceType: 'Patient', id }))
    await expect(readFhir('Patient', id)).rejects.toThrow(RangeError)
    expect(calls()).toEqual([])
  })

  it('reports an OperationOutcome 404 as not found', async () => {
    await signedInWith(() =>
      fhirJson({ resourceType: 'OperationOutcome', issue: [{ severity: 'error', code: 'not-found', diagnostics: 'Patient not found' }] }, 404),
    )
    const error = await readFhir('Patient', '99').catch((caught) => caught)
    expect(isApiError(error, 'not_found')).toBe(true)
    expect((error as Error).message).toBe('Patient not found')
  })
})

describe('typed calls without a session', () => {
  beforeEach(() => {
    signOut()
  })

  it('make no request and fail as unauthorized', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const results = await Promise.all([
      listAppointments().catch((e) => e),
      searchFhir('Patient').catch((e) => e),
      listAuditEvents({ page: { limit: 10, offset: 0 } }).catch((e) => e),
    ])
    for (const result of results) expect(isApiError(result, 'unauthorized')).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
