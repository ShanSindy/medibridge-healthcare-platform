// @vitest-environment jsdom
/**
 * API-mode audit page against a synthetic in-memory backend (no network, no real data):
 * permissions, server filtering and paging without a total, display, stale responses, sessions,
 * errors and accessibility.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { signIn, signOut } from '../services/auth'
import { formatAuditTime } from '../lib/auditDisplay'
import { AuditLogsPage } from './AuditLogsPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

/* ------------------------------------------------------------------ */
/* Synthetic backend                                                   */
/* ------------------------------------------------------------------ */

interface Row {
  id: number
  user_id: number | null
  action: string
  resource_type: string
  resource_id: string | null
  outcome: string
  created_at: string
  [extra: string]: unknown
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const ACTIONS = ['patient.create', 'patient.read', 'appointment.cancel', 'patient.update']
function makeRows(count: number): Row[] {
  return Array.from({ length: count }, (_, i) => ({
    id: count - i,
    user_id: i % 5 === 0 ? null : (i % 3) + 1,
    action: ACTIONS[i % ACTIONS.length],
    resource_type: i % 2 === 0 ? 'patient' : 'appointment',
    resource_id: i % 7 === 0 ? null : String(100 + i),
    outcome: i % 6 === 0 ? 'failure' : 'success',
    created_at: '2026-03-01T10:00:00+02:00',
  }))
}

type Reply = Response | Promise<Response>
let role: string
let rows: Row[]
let requests: Array<{ url: URL; auth: string | null }>
let aborted: URL[]
let override: ((url: URL) => Reply | undefined) | null
let token: string

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

function backend(url: URL): Reply {
  const custom = override?.(url)
  if (custom) return custom
  const q = url.searchParams
  const limit = Number(q.get('limit'))
  const offset = Number(q.get('offset'))
  const matches = rows.filter(
    (r) =>
      (q.get('action') === null || r.action === q.get('action')) &&
      (q.get('resource_type') === null || r.resource_type === q.get('resource_type')) &&
      (q.get('outcome') === null || r.outcome === q.get('outcome')) &&
      (q.get('user_id') === null || r.user_id === Number(q.get('user_id'))),
  )
  return json({ limit, offset, items: matches.slice(offset, offset + limit) })
}

beforeEach(() => {
  role = 'admin'
  rows = makeRows(120)
  requests = []
  aborted = []
  override = null
  token = 'synthetic-token-1'
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/auth/login')) {
        return Promise.resolve(json({ access_token: token, token_type: 'bearer', expires_in: 1800 }))
      }
      if (url.pathname.endsWith('/auth/me')) return Promise.resolve(json({ id: 1, username: 'synthetic', role }))
      requests.push({ url, auth: new Headers(init.headers).get('Authorization') })
      const reply = backend(url)
      return new Promise<Response>((resolve, reject) => {
        init.signal?.addEventListener('abort', () => {
          aborted.push(url)
          reject(new DOMException('Aborted', 'AbortError'))
        })
        Promise.resolve(reply).then(resolve, reject)
      })
    }),
  )
})

afterEach(() => {
  cleanup()
  signOut()
  vi.unstubAllGlobals()
})

async function signInAndRender(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  return render(
    <PageHeader title="Audit logs">
      <AuditLogsPage />
    </PageHeader>,
  )
}

async function renderAdmin() {
  const view = await signInAndRender('admin')
  await screen.findByRole('table')
  return view
}

const searches = () => requests.filter((r) => /\/audit-logs$/.test(r.url.pathname)).map((r) => r.url.search)
const status = () => screen.getByRole('status').textContent
const nav = () => screen.getByRole('navigation', { name: 'events pages' })
const next = () => within(nav()).getByRole('button', { name: /Next/ })
const previous = () => within(nav()).getByRole('button', { name: /Previous/ })
const bodyRows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1)
const search = () => userEvent.click(screen.getByRole('button', { name: 'Search' }))

/* ------------------------------------------------------------------ */
/* Permissions                                                         */
/* ------------------------------------------------------------------ */

describe('API audit — permissions', () => {
  it.each(['clinician', 'scheduler', 'viewer', 'auditor'])('denies %s and sends no request', async (r) => {
    await signInAndRender(r)
    expect(await screen.findByText(/don’t have access to audit logs/)).toBeTruthy()
    expect(requests).toEqual([])
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.queryByRole('search')).toBeNull()
    expect(vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes('audit')).length).toBe(0)
  })

  it('shows the access-denied state when the server refuses the role', async () => {
    override = () => json({ detail: 'Forbidden' }, 403)
    await signInAndRender('admin')
    expect(await screen.findByText(/don’t have access to audit logs/)).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('ends the session on a rejected token and shows no events', async () => {
    override = () => json({ detail: 'Not authenticated' }, 401)
    await signInAndRender('admin')
    await waitFor(() => expect(screen.queryByRole('search')).toBeNull())
    expect(screen.queryByRole('table')).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Loading, filters, paging                                            */
/* ------------------------------------------------------------------ */

describe('API audit — requests', () => {
  it('first request is page one with no filters, newest first as the server returns it', async () => {
    await renderAdmin()
    expect(searches()).toEqual(['?limit=50&offset=0'])
    expect(requests[0].auth).toBe('Bearer synthetic-token-1')
    expect(bodyRows()).toHaveLength(50)
    expect(status()).toMatch(/Showing 1–50 events/)
    // Never a total or a page count.
    expect(document.body.textContent).not.toMatch(/\bof 120\b|\bof \d+ events|Page \d+ of/)
  })

  it('sends each filter under its backend name and omits empty ones', async () => {
    await renderAdmin()
    await userEvent.type(screen.getByLabelText('Action'), 'patient.create')
    await userEvent.type(screen.getByLabelText('Resource type'), 'patient')
    await userEvent.type(screen.getByLabelText('Resource ID'), '100')
    await userEvent.selectOptions(screen.getByLabelText('Outcome'), 'failure')
    await userEvent.type(screen.getByLabelText('User ID'), '2')
    await userEvent.type(screen.getByLabelText('From'), '2026-03-01T00:00')
    await userEvent.type(screen.getByLabelText('To'), '2026-03-03T00:00')
    expect(searches()).toHaveLength(1)
    await search()
    await waitFor(() => expect(searches()).toHaveLength(2))
    const params = new URL(`http://x/${searches()[1]}`).searchParams
    expect(Object.fromEntries(params)).toEqual({
      limit: '50',
      offset: '0',
      action: 'patient.create',
      resource_type: 'patient',
      resource_id: '100',
      outcome: 'failure',
      user_id: '2',
      created_from: new Date('2026-03-01T00:00').toISOString(),
      created_to: new Date('2026-03-03T00:00').toISOString(),
    })
  })

  it('applies with Enter, resets to page one, and clears', async () => {
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=50'))
    await userEvent.type(screen.getByLabelText('Action'), 'patient.read{Enter}')
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=0&action=patient.read'))
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=0'))
    expect(screen.getByLabelText('Action')).toHaveProperty('value', '')
  })

  it('sends nothing for an invalid user id or a To that is not after From, and says why', async () => {
    await renderAdmin()
    await userEvent.type(screen.getByLabelText('User ID'), '0')
    await search()
    expect(await screen.findByText(/User ID must be a whole number/)).toBeTruthy()
    expect(screen.getByLabelText('User ID').getAttribute('aria-invalid')).toBe('true')
    await userEvent.clear(screen.getByLabelText('User ID'))
    await userEvent.type(screen.getByLabelText('From'), '2026-03-02T10:00')
    await userEvent.type(screen.getByLabelText('To'), '2026-03-02T09:00')
    await search()
    expect(await screen.findByText(/end must be after the start/)).toBeTruthy()
    expect(searches()).toEqual(['?limit=50&offset=0'])
  })

  it('moves the offset by 50 with Next and Previous', async () => {
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(status()).toMatch(/Showing 51–100 events/))
    await userEvent.click(next())
    await waitFor(() => expect(status()).toMatch(/Showing 101–120 events/))
    expect(next().getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(previous())
    await waitFor(() => expect(status()).toMatch(/Showing 51–100 events/))
    expect(searches()).toEqual(['?limit=50&offset=0', '?limit=50&offset=50', '?limit=50&offset=100', '?limit=50&offset=50'])
  })

  it('stays on the page and says so when the next page comes back empty', async () => {
    rows = makeRows(50)
    await renderAdmin()
    await userEvent.click(next())
    expect(await screen.findByText(/No further events/)).toBeTruthy()
    expect(bodyRows()).toHaveLength(50)
    expect(status()).toMatch(/Showing 1–50 events/)
    // Nothing left to step to: the stepper is gone rather than offering a dead Next.
    expect(screen.queryByRole('navigation', { name: 'events pages' })).toBeNull()
    expect(searches()).toEqual(['?limit=50&offset=0', '?limit=50&offset=50', '?limit=50&offset=0'])
  })

  it('rejects an envelope that echoes a different page', async () => {
    override = () => json({ limit: 50, offset: 50, items: [] })
    await signInAndRender('admin')
    expect(await screen.findByText('Unable to load audit events')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('never lets a superseded filter result replace the current one', async () => {
    await renderAdmin()
    const slow = deferred()
    override = (url) => (url.searchParams.get('action') === 'patient.read' ? slow.promise : undefined)
    await userEvent.type(screen.getByLabelText('Action'), 'patient.read{Enter}')
    await userEvent.clear(screen.getByLabelText('Action'))
    await userEvent.type(screen.getByLabelText('Action'), 'patient.update{Enter}')
    await waitFor(() => expect(bodyRows()[0].textContent).toMatch(/patient\.update/))
    expect(aborted.some((u) => u.searchParams.get('action') === 'patient.read')).toBe(true)
    await act(async () => slow.resolve(json({ limit: 50, offset: 0, items: rows.slice(0, 1) })))
    expect(bodyRows().length).toBeGreaterThan(1)
    expect(bodyRows()[0].textContent).toMatch(/patient\.update/)
  })

  it('ignores an earlier page that answers after a later one', async () => {
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(status()).toMatch(/Showing 51–100/))
    const slow = deferred()
    override = (url) => (url.searchParams.get('offset') === '100' ? slow.promise : undefined)
    await userEvent.click(next())
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=100'))
    await userEvent.click(previous())
    await waitFor(() => expect(status()).toMatch(/Showing 1–50/))
    expect(aborted.some((u) => u.searchParams.get('offset') === '100')).toBe(true)
    await act(async () => slow.resolve(json({ limit: 50, offset: 100, items: rows.slice(100, 120) })))
    expect(status()).toMatch(/Showing 1–50/)
  })

  it('refreshes the current page keeping rows visible and busy', async () => {
    await renderAdmin()
    const slow = deferred()
    override = () => slow.promise
    await userEvent.click(screen.getByRole('button', { name: 'Refresh audit events' }))
    expect(screen.getByRole('table').closest('[aria-busy="true"]')).toBeTruthy()
    expect(bodyRows()).toHaveLength(50)
    await act(async () => slow.resolve(json({ limit: 50, offset: 0, items: rows.slice(0, 3) })))
    await waitFor(() => expect(bodyRows()).toHaveLength(3))
    expect(searches().at(-1)).toBe('?limit=50&offset=0')
  })

  it('explains an empty filter result differently from an empty log', async () => {
    await renderAdmin()
    await userEvent.type(screen.getByLabelText('Action'), 'nothing.here{Enter}')
    expect(await screen.findByText('No audit events match these filters')).toBeTruthy()
    expect(status()).toBe('No audit events match these filters.')
    cleanup()
    signOut()
    rows = []
    await signInAndRender('admin')
    expect(await screen.findByText('No audit events have been recorded')).toBeTruthy()
  })
})

/* ------------------------------------------------------------------ */
/* Display                                                             */
/* ------------------------------------------------------------------ */

describe('API audit — display', () => {
  it('shows users, resources, actions and outcomes without lookups or invented text', async () => {
    rows = [
      { id: 3, user_id: null, action: 'auth.login', resource_type: 'session', resource_id: null, outcome: 'failure', created_at: '2026-03-01T10:00:00+02:00' },
      { id: 2, user_id: 12, action: 'appointment.cancel', resource_type: 'appointment', resource_id: '9', outcome: 'success', created_at: '2026-03-01T10:00:00+02:00' },
    ]
    await renderAdmin()
    const [unknown, known] = bodyRows()
    expect(within(unknown).getByText('No user recorded')).toBeTruthy()
    expect(within(unknown).getByText('auth.login')).toBeTruthy()
    expect(within(unknown).getByText('—')).toBeTruthy()
    expect(within(unknown).getByText('Failure')).toBeTruthy()
    expect(within(unknown).getByText('Failure').querySelector('svg')).toBeTruthy()
    expect(within(known).getByText('User #12')).toBeTruthy()
    expect(within(known).getByText('appointment.cancel')).toBeTruthy()
    expect(within(known).getByText('Appointment cancelled')).toBeTruthy()
    expect(within(known).getByText('#9')).toBeTruthy()
    expect(within(known).getByText('Success').querySelector('svg')).toBeTruthy()
  })

  it('shows the time parsed from its own offset in the viewer’s zone, with the zone named once', async () => {
    rows = makeRows(2)
    await renderAdmin()
    const expected = formatAuditTime('2026-03-01T10:00:00+02:00')
    expect(within(bodyRows()[0]).getByText(expected)).toBeTruthy()
    expect(screen.getAllByText(/Times are shown in/)).toHaveLength(1)
  })

  it('renders hostile text as text and never shows details, tokens or other fields', async () => {
    rows = [
      {
        id: 1,
        user_id: 1,
        action: '<img src=x onerror="window.__pwned=1">',
        resource_type: '<b>bold</b>',
        resource_id: '<script>1</script>',
        outcome: 'success',
        created_at: '2026-03-01T10:00:00Z',
        details: 'SECRET-DETAILS',
        token: 'SECRET-TOKEN',
        ip_address: '10.9.8.7',
      },
    ]
    const { container } = await renderAdmin()
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(within(bodyRows()[0]).getByText('<img src=x onerror="window.__pwned=1">')).toBeTruthy()
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/SECRET|10\.9\.8\.7/)
    expect(text).not.toMatch(/details/i)
  })

  it('has no export control and makes no claim about integrity or retention', async () => {
    await renderAdmin()
    expect(screen.queryByRole('button', { name: /export|download/i })).toBeNull()
    expect(screen.getByText(/does not verify their integrity or retention/)).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/Never contains passwords|tamper/i)
  })
})

/* ------------------------------------------------------------------ */
/* Errors and sessions                                                 */
/* ------------------------------------------------------------------ */

describe('API audit — errors and sessions', () => {
  it('shows a fixed safe message on a server error and recovers on retry', async () => {
    let fail = true
    override = () => (fail ? json({ detail: 'psycopg exploded at audit_logs_pkey' }, 500) : undefined)
    await signInAndRender('admin')
    const alert = (await screen.findByText('Unable to load audit events')).closest('[role="alert"]') as HTMLElement
    expect(alert.textContent).not.toMatch(/psycopg|audit_logs_pkey/)
    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await screen.findByRole('table')
  })

  it('treats a network failure as an error, not as an empty log', async () => {
    override = () => Promise.reject(new TypeError('Failed to fetch'))
    await signInAndRender('admin')
    expect(await screen.findByText('Unable to load audit events')).toBeTruthy()
    expect(screen.queryByText(/No audit events/)).toBeNull()
  })

  it.each([
    ['a malformed event', () => json({ limit: 50, offset: 0, items: [{ id: 'x' }] })],
    ['an unknown outcome', () => json({ limit: 50, offset: 0, items: [{ ...makeRows(1)[0], outcome: 'maybe' }] })],
    ['a body that is not an envelope', () => json([])],
  ])('rejects %s instead of showing partial data', async (_name, reply) => {
    override = () => reply()
    await signInAndRender('admin')
    expect(await screen.findByText('Unable to load audit events')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('starts afresh for a new session and drops the previous session’s late response', async () => {
    await renderAdmin()
    await userEvent.type(screen.getByLabelText('Resource type'), 'patient{Enter}')
    await waitFor(() => expect(searches().at(-1)).toMatch(/resource_type=patient/))
    await waitFor(() => expect(status()).toMatch(/Showing 1–50/))
    const slow = deferred()
    override = (url) => (url.searchParams.get('offset') === '50' ? slow.promise : undefined)
    await userEvent.click(next())
    await waitFor(() => expect(searches().at(-1)).toMatch(/offset=50/))
    override = null
    token = 'synthetic-token-2'
    await act(async () => {
      await signIn('synthetic-other', 'synthetic-password')
    })
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=0'))
    await waitFor(() => expect(status()).toMatch(/Showing 1–50/))
    expect(screen.getByLabelText('Resource type')).toHaveProperty('value', '')
    await act(async () => slow.resolve(json({ limit: 50, offset: 50, items: rows.slice(0, 1) })))
    expect(bodyRows()).toHaveLength(50)
    expect(requests.at(-1)?.auth).toBe('Bearer synthetic-token-2')
  })

  it('removes the events when the session ends', async () => {
    await renderAdmin()
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull())
  })
})

/* ------------------------------------------------------------------ */
/* Accessibility                                                       */
/* ------------------------------------------------------------------ */

describe('API audit — accessibility', () => {
  it('has no axe violations and one live status region', async () => {
    const { container } = await renderAdmin()
    expect(screen.getAllByRole('status')).toHaveLength(1)
    expect(container.querySelectorAll('[aria-live]')).toHaveLength(0)
    const results = await axe(container, { rules: { region: { enabled: false }, 'color-contrast': { enabled: false } } })
    expect(results.violations.map((v) => v.id)).toEqual([])
  })

  it('has a labelled, focusable scroll region around the table', async () => {
    await renderAdmin()
    const region = screen.getByRole('region', { name: 'Audit events' })
    expect(region.getAttribute('tabindex')).toBe('0')
    expect(region.contains(screen.getByRole('table'))).toBe(true)
  })

  it('filters and pages with the keyboard alone', async () => {
    await renderAdmin()
    screen.getByLabelText('Action').focus()
    await userEvent.keyboard('patient.read{Enter}')
    await waitFor(() => expect(searches().at(-1)).toBe('?limit=50&offset=0&action=patient.read'))
    await waitFor(() => expect(status()).toMatch(/Showing 1–30 events/))
    cleanup()
    signOut()
    await renderAdmin()
    next().focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(status()).toMatch(/Showing 51–100/))
  })
})
