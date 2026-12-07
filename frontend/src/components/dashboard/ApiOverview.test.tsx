// @vitest-environment jsdom
/**
 * API-mode dashboard against stubbed backend contracts (synthetic fixtures, no network):
 * role visibility, omitted sections versus zero, date ranges, partial failure, superseded
 * requests and session replacement.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { signIn, signOut } from '../../services/auth'
import { PageHeader } from '../layout/PageHeader'
import { ApiOverview } from './ApiOverview'

vi.mock(import('../../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

/* ------------------------------------------------------------------ */
/* Synthetic backend                                                   */
/* ------------------------------------------------------------------ */

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const AS_OF = '2026-12-06T09:30:00.000000Z'

const ADMIN_SUMMARY = {
  as_of: AS_OF,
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
// The backend omits HL7 for a clinician (no integration:read).
const CLINICIAN_SUMMARY: Partial<typeof ADMIN_SUMMARY> = { ...ADMIN_SUMMARY }
delete CLINICIAN_SUMMARY.hl7

const DAY_MS = 86_400_000
const dates = (from: string, days: number) =>
  Array.from({ length: days }, (_, i) => new Date(Date.parse(`${from}T00:00:00Z`) + i * DAY_MS).toISOString().slice(0, 10))

function trendsBody(from: string, to: string, { hl7 = true, appointmentsPerDay = 1 } = {}) {
  const days = (Date.parse(to) - Date.parse(from)) / DAY_MS + 1
  const range = dates(from, days)
  return {
    as_of: AS_OF,
    window: { from, to, days, timezone: 'UTC' },
    appointments: { series: range.map((date) => ({ date, scheduled: appointmentsPerDay, completed: 0, cancelled: 0 })) },
    providers: { series: range.map((date) => ({ date, created: 0 })) },
    ...(hl7 ? { hl7: { series: range.map((date) => ({ date, processed: 2 })) } } : {}),
  }
}

type Reply = Response | Promise<Response>
let role: string
let routes: Record<string, (url: URL) => Reply>
let requests: URL[]
let aborted: URL[]

/** A reply the test resolves later; the request rejects if its signal aborts first. */
function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

beforeEach(() => {
  role = 'admin'
  requests = []
  aborted = []
  routes = {
    '/health': () => json({ status: 'healthy' }),
    '/dashboard/summary': () => json(role === 'clinician' ? CLINICIAN_SUMMARY : ADMIN_SUMMARY),
    '/dashboard/trends': (url) =>
      json(
        trendsBody(url.searchParams.get('from') ?? '2026-11-07', url.searchParams.get('to') ?? '2026-12-06', {
          hl7: role !== 'clinician',
        }),
      ),
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/auth/login')) {
        return Promise.resolve(json({ access_token: 'synthetic-token', token_type: 'bearer', expires_in: 1800 }))
      }
      if (url.pathname.endsWith('/auth/me')) return Promise.resolve(json({ id: 1, username: 'synthetic', role }))
      requests.push(url)
      const route = Object.keys(routes).find((path) => url.pathname.endsWith(path))
      const reply = route ? routes[route](url) : json({ detail: 'Not Found' }, 404)
      return new Promise<Response>((resolve, reject) => {
        init.signal?.addEventListener('abort', () => {
          aborted.push(url)
          reject(new DOMException('Aborted', 'AbortError'))
        })
        Promise.resolve(reply).then(resolve)
      })
    }),
  )
})

afterEach(() => {
  cleanup()
  signOut()
  vi.unstubAllGlobals()
})

async function renderAs(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  // Inside a page header, where the toolbar (with the as-of time) is rendered.
  render(
    <PageHeader title="Dashboard">
      <ApiOverview />
    </PageHeader>,
  )
}

const paths = () => requests.map((url) => url.pathname.replace(/^.*?(?=\/(dashboard|health|patients|providers))/, '') + url.search)
const dashboardPaths = () => paths().filter((path) => path.startsWith('/dashboard'))
const card = (label: string) => screen.getByText(label, { selector: 'p, h2, h3, dt' }).closest('div[class*="rounded"]') as HTMLElement

/* ------------------------------------------------------------------ */
/* Roles and sections                                                  */
/* ------------------------------------------------------------------ */

describe('API dashboard — roles and sections', () => {
  it('shows every section to an admin, from the aggregate endpoints only', async () => {
    await renderAs('admin')
    await screen.findByText('Total patients')
    expect(screen.getByText('Figures as of Dec 6, 2026, 9:30 AM UTC')).toBeTruthy()
    expect(screen.getByText('HL7 messages processed today')).toBeTruthy()
    expect(screen.getByText('Scheduled in the next 7 days')).toBeTruthy()
    expect(screen.getByText(/Starting on Dec 6, 2026 \(UTC\): 2 scheduled · 1 completed · 0 cancelled/)).toBeTruthy()
    expect(screen.queryByText('Not included for your account')).toBeNull()
    await screen.findByText('Processed HL7 messages per day')
    // No directory is fetched to compute figures.
    expect(paths().some((path) => /\/(patients|providers)/.test(path))).toBe(false)
    // Summary and trends load in parallel.
    expect(dashboardPaths().sort()).toEqual(['/dashboard/summary', '/dashboard/trends'])
  })

  it('leaves out what the server omits for a clinician and says so, never showing it as zero', async () => {
    await renderAs('clinician')
    await screen.findByText('Total patients')
    const note = screen.getByText('Not included for your account').parentElement!
    expect(note.textContent).toMatch(/HL7 message processing is not available to your role/)
    expect(note.textContent).toMatch(/not shown as zero/)
    expect(screen.queryByText('HL7 messages processed today')).toBeNull()
    expect(screen.queryByText('Processed HL7 messages by type')).toBeNull()
    await screen.findByText('Appointments by start date')
    expect(screen.queryByText('Processed HL7 messages per day')).toBeNull()
  })

  it('never shows a section the role lacks permission for, even if a response contains it', async () => {
    // A malformed or unexpected response: HL7 sent to a clinician (no integration:read).
    routes['/dashboard/summary'] = () => json(ADMIN_SUMMARY)
    routes['/dashboard/trends'] = () => json(trendsBody('2026-11-07', '2026-12-06'))
    await renderAs('clinician')
    await screen.findByText('Total patients')
    await screen.findByText('Appointments by start date')
    expect(screen.queryByText('HL7 messages processed today')).toBeNull()
    expect(screen.queryByText('Processed HL7 messages by type')).toBeNull()
    expect(screen.queryByText('Processed HL7 messages per day')).toBeNull()
    expect(screen.getByText('Not included for your account').parentElement!.textContent).toMatch(/HL7 message processing/)
  })

  it.each(['scheduler', 'viewer'])('mounts no analytics for a %s and makes no dashboard request', async (name) => {
    await renderAs(name)
    await screen.findByText('Dashboard analytics aren’t available to your account')
    expect(screen.getByText(/Access requires the admin or clinician role/)).toBeTruthy()
    await screen.findByText('Operational')
    expect(dashboardPaths()).toEqual([])
    expect(paths()).toEqual(['/health'])
  })

  it('shows zero as zero when the backend returns zero', async () => {
    routes['/dashboard/summary'] = () =>
      json({
        ...ADMIN_SUMMARY,
        patients: { ...ADMIN_SUMMARY.patients, total: 0 },
        hl7: { processed_today: 0, processed_total: 0, by_message_type: { 'ADT^A04': 0, 'ADT^A08': 0, unrecognized: 0 } },
      })
    routes['/dashboard/trends'] = () => json({ ...trendsBody('2026-11-07', '2026-12-06'), hl7: { series: dates('2026-11-07', 30).map((date) => ({ date, processed: 0 })) } })
    await renderAs('admin')
    await screen.findByText('Total patients')
    const patients = card('Total patients')
    expect(within(patients).getByText('0')).toBeTruthy()
    expect(within(card('HL7 messages processed today')).getByText('0')).toBeTruthy()
    expect(await screen.findByText('No processed messages were received in this range.')).toBeTruthy()
    expect(screen.queryByText('Not included for your account')).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Trends, dates and charts                                            */
/* ------------------------------------------------------------------ */

describe('API dashboard — trends', () => {
  it('labels UTC dates and current-status semantics, with accessible chart tables', async () => {
    await renderAs('admin')
    await screen.findByText('Showing Nov 7, 2026 – Dec 6, 2026 (UTC), 30 days.')
    expect(screen.getByText(/counted on the UTC date it starts and shown with its current status/)).toBeTruthy()
    expect(screen.getByText(/not a\s+history of status changes/)).toBeTruthy()
    const chart = screen.getByRole('img', { name: 'Appointments per UTC start date by current status, Nov 7, 2026 – Dec 6, 2026' })
    expect(chart).toBeTruthy()
    const table = screen.getByRole('table', { name: 'Appointments per UTC start date by current status, Nov 7, 2026 – Dec 6, 2026' })
    expect(within(table).getByRole('columnheader', { name: 'Start date (UTC)' })).toBeTruthy()
    expect(within(table).getByRole('rowheader', { name: 'Dec 6, 2026 (UTC), today' })).toBeTruthy()
    expect(within(table).getAllByRole('row')).toHaveLength(31)
  })

  it('changes the range from the server date and requests trends only', async () => {
    await renderAs('admin')
    await screen.findByText(/Showing Nov 7, 2026/)
    await userEvent.click(screen.getByRole('button', { name: '7 days' }))
    await screen.findByText('Showing Nov 30, 2026 – Dec 6, 2026 (UTC), 7 days.')
    await userEvent.click(screen.getByRole('button', { name: '90 days' }))
    await screen.findByText('Showing Sep 8, 2026 – Dec 6, 2026 (UTC), 90 days.')
    expect(dashboardPaths().slice(0, 2).sort()).toEqual(['/dashboard/summary', '/dashboard/trends'])
    expect(dashboardPaths().slice(2)).toEqual([
      '/dashboard/trends?from=2026-11-30&to=2026-12-06',
      '/dashboard/trends?from=2026-09-08&to=2026-12-06',
    ])
  })

  it('validates a custom range before any request', async () => {
    await renderAs('admin')
    await screen.findByText(/Showing Nov 7, 2026/)
    await userEvent.click(screen.getByRole('button', { name: 'Custom' }))
    const from = screen.getByLabelText('From (UTC)')
    const to = screen.getByLabelText('To (UTC)')
    expect(to.getAttribute('max')).toBe('2026-12-06')
    const before = dashboardPaths().length

    for (const [start, end, problem] of [
      ['2026-09-07', '2026-12-06', 'Choose a range of at most 90 days.'],
      ['2026-12-01', '2026-12-07', 'The end date must not be after today (2026-12-06, UTC).'],
      ['2026-12-05', '2026-12-01', 'The start date must not be after the end date.'],
    ]) {
      await userEvent.clear(from)
      await userEvent.type(from, start)
      await userEvent.clear(to)
      await userEvent.type(to, end)
      await userEvent.click(screen.getByRole('button', { name: 'Apply range' }))
      expect(screen.getByRole('alert').textContent).toBe(problem)
    }
    expect(dashboardPaths()).toHaveLength(before)

    await userEvent.clear(from)
    await userEvent.type(from, '2026-12-01')
    await userEvent.clear(to)
    await userEvent.type(to, '2026-12-06')
    await userEvent.click(screen.getByRole('button', { name: 'Apply range' }))
    await screen.findByText('Showing Dec 1, 2026 – Dec 6, 2026 (UTC), 6 days.')
    expect(dashboardPaths().at(-1)).toBe('/dashboard/trends?from=2026-12-01&to=2026-12-06')
    expect(dashboardPaths().filter((path) => path === '/dashboard/summary')).toHaveLength(1)
  })

  it('labels the default range with the window the backend returned', async () => {
    // The server's day has moved on since the summary: the charts follow the trends response.
    routes['/dashboard/trends'] = () => json({ ...trendsBody('2026-11-08', '2026-12-07'), as_of: '2026-12-07T00:00:05Z' })
    await renderAs('admin')
    await screen.findByText('Showing Nov 8, 2026 – Dec 7, 2026 (UTC), 30 days.')
    const table = screen.getByRole('table', { name: 'Appointments per UTC start date by current status, Nov 8, 2026 – Dec 7, 2026' })
    expect(within(table).getByRole('rowheader', { name: 'Dec 7, 2026 (UTC), today' })).toBeTruthy()
  })

  it('rejects trends for a window other than the one requested', async () => {
    await renderAs('admin')
    await screen.findByText(/Showing Nov 7, 2026/)
    // Internally consistent, but not the 7-day window asked for.
    routes['/dashboard/trends'] = () => json(trendsBody('2026-11-07', '2026-12-06'))
    await userEvent.click(screen.getByRole('button', { name: '7 days' }))
    const alert = (await screen.findByText('Unable to load trends')).closest('[role="alert"]') as HTMLElement
    expect(alert.textContent).toMatch(/unexpected|not valid|response/i)
    expect(screen.queryByText(/Showing/)).toBeNull()
    expect(dashboardPaths().at(-1)).toBe('/dashboard/trends?from=2026-11-30&to=2026-12-06')
  })

  it('aborts a superseded range and never lets its late response replace the current one', async () => {
    await renderAs('admin')
    await screen.findByText(/Showing Nov 7, 2026/)
    const slow = deferred()
    routes['/dashboard/trends'] = (url) =>
      url.searchParams.get('from') === '2026-11-30' ? slow.promise : json(trendsBody(url.searchParams.get('from')!, '2026-12-06'))

    await userEvent.click(screen.getByRole('button', { name: '7 days' }))
    await userEvent.click(screen.getByRole('button', { name: '90 days' }))
    await screen.findByText(/Showing Sep 8, 2026/)
    expect(aborted.map((url) => url.searchParams.get('from'))).toContain('2026-11-30')

    await act(async () => slow.resolve(json(trendsBody('2026-11-30', '2026-12-06'))))
    expect(screen.getByText(/Showing Sep 8, 2026/)).toBeTruthy()
    expect(screen.queryByText(/Showing Nov 30, 2026/)).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Failures                                                            */
/* ------------------------------------------------------------------ */

describe('API dashboard — failures', () => {
  it('keeps the summary when trends fail, and retries trends only', async () => {
    let failTrends = true
    routes['/dashboard/trends'] = () =>
      failTrends ? json({ detail: 'boom' }, 500) : json(trendsBody('2026-11-07', '2026-12-06'))
    await renderAs('admin')
    await screen.findByText('Unable to load trends')
    expect(screen.getByText('Total patients')).toBeTruthy()
    expect(screen.queryByText(/boom/)).toBeNull()

    failTrends = false
    const trendsAlert = screen.getByText('Unable to load trends').closest('[role="alert"]') as HTMLElement
    await userEvent.click(within(trendsAlert).getByRole('button', { name: 'Try again' }))
    await screen.findByText(/Showing Nov 7, 2026/)
    expect(dashboardPaths().filter((path) => path === '/dashboard/summary')).toHaveLength(1)
    expect(dashboardPaths().filter((path) => path.startsWith('/dashboard/trends'))).toHaveLength(2)
  })

  it('shows a summary failure with its own retry, and keeps trends', async () => {
    let failSummary = true
    routes['/dashboard/summary'] = () => (failSummary ? json({ detail: 'down' }, 503) : json(ADMIN_SUMMARY))
    await renderAs('admin')
    await screen.findByText('Unable to load the dashboard summary')
    await screen.findByText(/Showing Nov 7, 2026/)
    failSummary = false
    const alert = screen.getByText('Unable to load the dashboard summary').closest('[role="alert"]') as HTMLElement
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await screen.findByText('Total patients')
  })

  it('offers only the default range until the server date is known, never the client clock', async () => {
    routes['/dashboard/summary'] = () => json({ detail: 'down' }, 503)
    const trends = deferred()
    routes['/dashboard/trends'] = () => trends.promise
    await renderAs('admin')
    await screen.findByText('Unable to load the dashboard summary')
    for (const name of ['7 days', '90 days', 'Custom']) {
      expect((screen.getByRole('button', { name }) as HTMLButtonElement).disabled).toBe(true)
    }
    expect(screen.getByText(/Other ranges become available once the server’s date has loaded/)).toBeTruthy()

    // The default trends still load, and their as_of supplies the server date.
    await act(async () => trends.resolve(json(trendsBody('2026-11-07', '2026-12-06'))))
    await screen.findByText(/Showing Nov 7, 2026/)
    routes['/dashboard/trends'] = (url) => json(trendsBody(url.searchParams.get('from')!, url.searchParams.get('to')!))
    await userEvent.click(screen.getByRole('button', { name: '7 days' }))
    await screen.findByText('Showing Nov 30, 2026 – Dec 6, 2026 (UTC), 7 days.')
    expect(dashboardPaths().at(-1)).toBe('/dashboard/trends?from=2026-11-30&to=2026-12-06')
  })

  it('reports a malformed summary with a fixed message and no response content', async () => {
    routes['/dashboard/summary'] = () => json({ ...ADMIN_SUMMARY, patients: { ...ADMIN_SUMMARY.patients, total: 'MRN-SYN-0042' } })
    await renderAs('admin')
    const alert = (await screen.findByText('Unable to load the dashboard summary')).closest('[role="alert"]') as HTMLElement
    expect(alert.textContent).not.toMatch(/MRN-SYN-0042/)
    expect(alert.textContent).toMatch(/unexpected|not valid|response/i)
  })

  it('shows the backend’s fixed window message, and generic text for anything else', async () => {
    routes['/dashboard/trends'] = () => json({ detail: "'to' must not be in the future" }, 422)
    await renderAs('admin')
    expect(await screen.findByText("'to' must not be in the future")).toBeTruthy()
    cleanup()
    signOut()

    routes['/dashboard/trends'] = () => json({ detail: "'to' value 2026-12-07 for Casey Sensitive is in the future" }, 422)
    await renderAs('admin')
    await screen.findByText('Unable to load trends')
    expect(screen.queryByText(/Casey Sensitive/)).toBeNull()
    expect(screen.getByText('The request was not valid.')).toBeTruthy()
  })
})

/* ------------------------------------------------------------------ */
/* Sessions                                                            */
/* ------------------------------------------------------------------ */

describe('API dashboard — sessions', () => {
  it('discards a response that arrives after the session was replaced, even with an identical token', async () => {
    const first = deferred()
    routes['/dashboard/summary'] = () => first.promise
    await renderAs('admin')
    await waitFor(() => expect(dashboardPaths()).toContain('/dashboard/summary'))

    // A new sign-in returns the same token; the dashboard restarts for the new session.
    routes['/dashboard/summary'] = () => json({ ...ADMIN_SUMMARY, providers: { total: 7 } })
    await act(async () => {
      await signIn('synthetic', 'synthetic-password')
    })
    await screen.findByText('7')
    expect(aborted.some((url) => url.pathname.endsWith('/dashboard/summary'))).toBe(true)

    await act(async () => first.resolve(json({ ...ADMIN_SUMMARY, providers: { total: 99 } })))
    expect(screen.queryByText('99')).toBeNull()
    expect(within(card('Providers')).getByText('7')).toBeTruthy()
  })

  it('stops showing analytics when the session ends', async () => {
    await renderAs('admin')
    await screen.findByText('Total patients')
    act(() => signOut())
    expect(screen.queryByText('Total patients')).toBeNull()
    expect(screen.getByText('Dashboard analytics aren’t available to your account')).toBeTruthy()
  })
})
