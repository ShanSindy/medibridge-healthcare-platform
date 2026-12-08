// @vitest-environment jsdom
/**
 * API-mode provider directory against a synthetic in-memory backend (no network, no real data):
 * server search and paging, stale and superseded responses, sessions, permissions and the
 * read-only detail dialog.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { signIn, signOut } from '../services/auth'
import { installDialogStub, pressEscapeIn } from '../test/dialogStub'
import { ProvidersPage } from './ProvidersPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

/* ------------------------------------------------------------------ */
/* Synthetic backend                                                   */
/* ------------------------------------------------------------------ */

interface Row {
  id: number
  first_name: string
  last_name: string
  specialty: string
  email: string | null
  phone: string | null
  created_at: string
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

const SURNAMES = ['Synthetic', 'Sample', 'Testcase', 'Fixture', 'Mockwell']
const SPECIALTIES = ['Cardiology', 'Dermatology', 'Family Medicine', 'Neurology']
function makeRows(count: number): Row[] {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    first_name: `Given${String(i + 1).padStart(2, '0')}`,
    last_name: SURNAMES[i % SURNAMES.length],
    specialty: SPECIALTIES[i % SPECIALTIES.length],
    email: i % 3 === 0 ? null : `provider${i + 1}@example.test`,
    phone: i % 4 === 0 ? null : `555-01${String(i).padStart(2, '0')}`,
    created_at: '2026-01-15T09:30:00Z',
  }))
}

type Reply = Response | Promise<Response>
let role: string
let rows: Row[]
let requests: Array<{ method: string; url: URL; auth: string | null }>
let aborted: URL[]
let override: ((method: string, url: URL) => Reply | undefined) | null
let token: string

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

const prefix = (value: string, p: string | null) => p === null || value.toLowerCase().startsWith(p.toLowerCase())

function backend(method: string, url: URL): Reply {
  const path = url.pathname.replace(/^.*?(?=\/providers)/, '')
  const custom = override?.(method, url)
  if (custom) return custom
  if (method !== 'GET') return json({ detail: 'Method Not Allowed' }, 405)
  if (path === '/providers') {
    const q = url.searchParams
    if ([...q.keys()].length === 0) return json(rows)
    const name = q.get('name')
    const matches = rows.filter(
      (r) => (prefix(r.first_name, name) || prefix(r.last_name, name)) && prefix(r.specialty, q.get('specialty')),
    )
    const limit = Number(q.get('limit') ?? 25)
    const offset = Number(q.get('offset') ?? 0)
    return json(matches.slice(offset, offset + limit), 200, { 'X-Total-Count': String(matches.length) })
  }
  const one = /^\/providers\/(\d+)$/.exec(path)
  if (one) {
    const row = rows.find((r) => r.id === Number(one[1]))
    return row ? json(row) : json({ detail: 'Provider not found' }, 404)
  }
  return json({ detail: 'Not Found' }, 404)
}

let restoreDialog: () => void

beforeEach(() => {
  restoreDialog = installDialogStub()
  role = 'admin'
  rows = makeRows(60)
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
      const method = init.method ?? 'GET'
      const auth = new Headers(init.headers).get('Authorization')
      requests.push({ method, url, auth })
      const reply = backend(method, url)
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
  restoreDialog()
})

async function signInAndRender(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  return render(
    <PageHeader title="Providers">
      <ProvidersPage />
    </PageHeader>,
  )
}

async function renderAs(nextRole: string) {
  const view = await signInAndRender(nextRole)
  await screen.findByRole('list', { name: 'Providers' })
  return view
}

const lists = () =>
  requests.filter((r) => r.method === 'GET' && /\/providers$/.test(r.url.pathname)).map((r) => r.url.search)
const details = () => requests.filter((r) => /\/providers\/\d+$/.test(r.url.pathname)).map((r) => r.url.pathname.replace(/^.*(?=\/providers)/, ''))
const cards = () => within(screen.getByRole('list', { name: 'Providers' })).getAllByRole('article')
const status = () => screen.getByTestId('provider-result-status').textContent
const nav = () => screen.getByRole('navigation', { name: 'providers pages' })

/* ------------------------------------------------------------------ */
/* Directory                                                           */
/* ------------------------------------------------------------------ */

describe('API providers — directory', () => {
  it('loads the first server page and shows the server total', async () => {
    await renderAs('clinician')
    expect(lists()).toEqual(['?limit=24&offset=0'])
    expect(cards()).toHaveLength(24)
    expect(status()).toBe('Showing 1–24 of 60 providers')
    expect(screen.getByTestId('provider-result-status').getAttribute('role')).toBe('status')
    // Never the unpaged complete directory.
    expect(requests.every((r) => r.url.search !== '')).toBe(true)
    expect(requests.every((r) => r.auth === 'Bearer synthetic-token-1')).toBe(true)
  })

  it('shows only fields the backend stores, and never invents the missing ones', async () => {
    await renderAs('clinician')
    const first = cards()[0]
    expect(within(first).getByRole('heading', { name: 'Given01 Synthetic' })).toBeTruthy()
    expect(within(first).getByText('Cardiology')).toBeTruthy()
    expect(within(first).getByText('Provider ID 1')).toBeTruthy()
    expect(within(first).getByText('No email on file')).toBeTruthy()
    expect(within(first).getByText('No phone on file')).toBeTruthy()
    const second = cards()[1]
    expect(within(second).getByRole('link', { name: 'provider2@example.test' }).getAttribute('href')).toBe(
      'mailto:provider2@example.test',
    )
    expect(within(second).getByRole('link', { name: '555-0101' }).getAttribute('href')).toBe('tel:5550101')
    const page = document.body.textContent ?? ''
    expect(page).not.toMatch(/Accepting new patients|Panel full|Department and location/)
    expect(screen.getByText(/Credentials, department, location and new-patient availability are not stored/)).toBeTruthy()
  })

  it('pages on the server and stops at the boundaries', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toBe('Showing 25–48 of 60 providers'))
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toBe('Showing 49–60 of 60 providers'))
    expect(cards()).toHaveLength(12)
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await userEvent.click(within(nav()).getByRole('button', { name: /Previous/ }))
    await waitFor(() => expect(status()).toBe('Showing 25–48 of 60 providers'))
    expect(lists()).toEqual(['?limit=24&offset=0', '?limit=24&offset=24', '?limit=24&offset=48', '?limit=24&offset=24'])
  })

  it('searches by name prefix on the server, debounced, from the first page', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 25/))
    await userEvent.type(screen.getByLabelText('Name'), 'Syn')
    await waitFor(() => expect(lists().at(-1)).toBe('?name=Syn&limit=24&offset=0'))
    await waitFor(() => expect(status()).toBe('Showing 1–12 of 12 providers'))
    expect(lists().filter((q) => q.startsWith('?name=S&') || q.startsWith('?name=Sy&'))).toEqual([])
  })

  it('filters by specialty prefix on the server, combined with the name', async () => {
    await renderAs('scheduler')
    await userEvent.type(screen.getByLabelText('Specialty'), 'cardio')
    await userEvent.type(screen.getByLabelText('Name'), 'Given0{Enter}')
    await waitFor(() => expect(lists().at(-1)).toBe('?name=Given0&specialty=cardio&limit=24&offset=0'))
    await waitFor(() => expect(status()).toBe('Showing 1–3 of 3 providers'))
    expect(cards().map((card) => within(card).getByRole('heading').textContent)).toEqual([
      'Given01 Synthetic',
      'Given05 Mockwell',
      'Given09 Fixture',
    ])
  })

  it('counts a single match in the singular', async () => {
    await renderAs('viewer')
    await userEvent.type(screen.getByLabelText('Name'), 'Given07{Enter}')
    await waitFor(() => expect(status()).toBe('Showing 1–1 of 1 provider'))
  })

  it('explains an empty search and clears it back to the first page', async () => {
    await renderAs('clinician')
    await userEvent.type(screen.getByLabelText('Specialty'), 'Oncology{Enter}')
    expect(await screen.findByText('No providers match this search')).toBeTruthy()
    expect(screen.getByText(/match the beginning of the first or last name, or of the specialty/)).toBeTruthy()
    expect(status()).toBe('No providers match this search.')
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(() => expect(lists().at(-1)).toBe('?limit=24&offset=0'))
    await waitFor(() => expect(status()).toBe('Showing 1–24 of 60 providers'))
    expect(screen.getByLabelText('Specialty')).toHaveProperty('value', '')
  })

  it('says when the directory is empty', async () => {
    rows = []
    await signInAndRender('clinician')
    expect(await screen.findByText('No providers are in the directory yet')).toBeTruthy()
    expect(screen.queryByRole('navigation', { name: 'providers pages' })).toBeNull()
  })

  it('never lets a superseded search replace the current results', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('name') === 'Sa' ? slow.promise : undefined)
    await userEvent.type(screen.getByLabelText('Name'), 'Sa{Enter}')
    await userEvent.clear(screen.getByLabelText('Name'))
    await userEvent.type(screen.getByLabelText('Name'), 'Te{Enter}')
    await waitFor(() => expect(status()).toBe('Showing 1–12 of 12 providers'))
    expect(aborted.some((url) => url.searchParams.get('name') === 'Sa')).toBe(true)
    await act(async () => slow.resolve(json(rows.slice(0, 3), 200, { 'X-Total-Count': '3' })))
    expect(status()).toBe('Showing 1–12 of 12 providers')
  })

  it('ignores an earlier page request that answers after a later one', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toBe('Showing 25–48 of 60 providers'))
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('offset') === '48' ? slow.promise : undefined)
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(lists().at(-1)).toBe('?limit=24&offset=48'))
    await userEvent.click(within(nav()).getByRole('button', { name: /Previous/ }))
    await waitFor(() => expect(status()).toBe('Showing 1–24 of 60 providers'))
    expect(aborted.some((url) => url.searchParams.get('offset') === '48')).toBe(true)
    await act(async () => slow.resolve(json(rows.slice(48), 200, { 'X-Total-Count': '60' })))
    expect(status()).toBe('Showing 1–24 of 60 providers')
    expect(cards()).toHaveLength(24)
  })

  it('refreshes the current page on request, keeping the results visible meanwhile', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 25/))
    const slow = deferred()
    override = () => slow.promise
    await userEvent.click(screen.getByRole('button', { name: 'Refresh providers' }))
    expect(screen.getByRole('list', { name: 'Providers' }).closest('[aria-busy="true"]')).toBeTruthy()
    expect(cards()).toHaveLength(24)
    rows[24].first_name = 'Refreshed'
    await act(async () => slow.resolve(json(rows.slice(24, 48), 200, { 'X-Total-Count': '60' })))
    expect(await screen.findByRole('heading', { name: 'Refreshed Mockwell' })).toBeTruthy()
    expect(lists().at(-1)).toBe('?limit=24&offset=24')
  })

  it('corrects a page past the end with one request only, even if records keep disappearing', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 49/))
    // Page 3 is now past the end (40 left), and by the corrective request only 10 are left.
    override = (_method, url) => {
      const offset = url.searchParams.get('offset')
      if (offset === '48') return json([], 200, { 'X-Total-Count': '40' })
      if (offset === '24') return json([], 200, { 'X-Total-Count': '10' })
      return undefined
    }
    const before = lists().length
    await userEvent.click(screen.getByRole('button', { name: 'Refresh providers' }))
    await waitFor(() => expect(lists().length).toBe(before + 2))
    await new Promise((resolve) => setTimeout(resolve, 400))
    expect(lists().slice(before)).toEqual(['?limit=24&offset=48', '?limit=24&offset=24'])
    // No guessed results; a further refresh recovers the remaining records.
    expect(screen.queryByRole('list', { name: 'Providers' })).toBeNull()
    override = null
    rows = rows.slice(0, 10)
    await userEvent.click(screen.getByRole('button', { name: 'Refresh providers' }))
    await waitFor(() => expect(status()).toBe('Showing 1–10 of 10 providers'))
  })

  it('moves to the last page when the total shrinks below the current page', async () => {
    await renderAs('clinician')
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 49/))
    rows = rows.slice(0, 40)
    await userEvent.click(screen.getByRole('button', { name: 'Refresh providers' }))
    await waitFor(() => expect(status()).toBe('Showing 25–40 of 40 providers'))
    expect(lists().slice(-2)).toEqual(['?limit=24&offset=48', '?limit=24&offset=24'])
  })
})

/* ------------------------------------------------------------------ */
/* Failures                                                            */
/* ------------------------------------------------------------------ */

describe('API providers — failures', () => {
  it('shows a safe error with retry, and no synthetic fallback', async () => {
    let fail = true
    override = (_method, url) =>
      fail && /\/providers$/.test(url.pathname) ? json({ detail: 'psycopg exploded at providers_pkey' }, 500) : undefined
    await signInAndRender('clinician')
    const alert = (await screen.findByText('Unable to load providers')).closest('[role="alert"]') as HTMLElement
    expect(alert.textContent).not.toMatch(/psycopg|providers_pkey/)
    expect(screen.queryByRole('list', { name: /Providers/ })).toBeNull()
    expect(document.body.textContent).not.toMatch(/synthetic demo/i)
    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await screen.findByRole('list', { name: 'Providers' })
  })

  it('treats a network failure as an error, not as an empty directory', async () => {
    override = (_method, url) => (/\/providers$/.test(url.pathname) ? Promise.reject(new TypeError('Failed to fetch')) : undefined)
    await signInAndRender('clinician')
    expect(await screen.findByText('Unable to load providers')).toBeTruthy()
    expect(screen.queryByText(/No providers/)).toBeNull()
  })

  it.each([
    ['a malformed record', () => json([{ id: 'x', first_name: 'A' }], 200, { 'X-Total-Count': '1' })],
    ['a malformed total', () => json(rows.slice(0, 24), 200, { 'X-Total-Count': 'many' })],
    ['a missing total', () => json(rows.slice(0, 24), 200)],
    ['a page larger than requested', () => json(rows.slice(0, 30), 200, { 'X-Total-Count': '60' })],
    ['a body that is not a list', () => json({ items: [] }, 200, { 'X-Total-Count': '0' })],
  ])('rejects %s instead of showing partial data', async (_name, reply) => {
    override = (_method, url) => (/\/providers$/.test(url.pathname) ? reply() : undefined)
    await signInAndRender('clinician')
    expect(await screen.findByText('Unable to load providers')).toBeTruthy()
    expect(screen.queryByRole('list', { name: 'Providers' })).toBeNull()
  })

  it('shows the access-denied state when the server refuses the role', async () => {
    override = (_method, url) => (/\/providers/.test(url.pathname) ? json({ detail: 'Forbidden' }, 403) : undefined)
    await signInAndRender('clinician')
    expect(await screen.findByText(/don’t have access to the provider directory/)).toBeTruthy()
    expect(screen.queryByRole('search')).toBeNull()
  })

  it('ends the session on a rejected token and shows no provider data', async () => {
    override = (_method, url) => (/\/providers/.test(url.pathname) ? json({ detail: 'Not authenticated' }, 401) : undefined)
    await signInAndRender('clinician')
    await waitFor(() => expect(screen.queryByRole('search')).toBeNull())
    expect(screen.queryByRole('list', { name: 'Providers' })).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Permissions and sessions                                            */
/* ------------------------------------------------------------------ */

describe('API providers — permissions and sessions', () => {
  it.each(['admin', 'clinician', 'scheduler', 'viewer'])('lets %s read the directory without write controls', async (r) => {
    await renderAs(r)
    expect(cards()).toHaveLength(24)
    expect(screen.queryByRole('button', { name: /^(Add|Create|New|Edit|Delete|Remove)\b/ })).toBeNull()
    expect(requests.every((req) => req.method === 'GET')).toBe(true)
  })

  it('makes no provider request for an unrecognised role', async () => {
    await signInAndRender('auditor')
    expect(await screen.findByText(/don’t have access to the provider directory/)).toBeTruthy()
    expect(requests).toEqual([])
  })

  it('starts afresh for a new session and ignores the previous session’s late response', async () => {
    await renderAs('clinician')
    await userEvent.type(screen.getByLabelText('Name'), 'Syn{Enter}')
    await waitFor(() => expect(status()).toBe('Showing 1–12 of 12 providers'))
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('name') === 'Sam' ? slow.promise : undefined)
    await userEvent.clear(screen.getByLabelText('Name'))
    await userEvent.type(screen.getByLabelText('Name'), 'Sam{Enter}')
    await waitFor(() => expect(lists().at(-1)).toBe('?name=Sam&limit=24&offset=0'))
    override = null
    token = 'synthetic-token-2'
    role = 'viewer'
    await act(async () => {
      await signIn('synthetic-other', 'synthetic-password')
    })
    await waitFor(() => expect(lists().at(-1)).toBe('?limit=24&offset=0'))
    await waitFor(() => expect(status()).toBe('Showing 1–24 of 60 providers'))
    expect(screen.getByLabelText('Name')).toHaveProperty('value', '')
    expect(aborted.some((url) => url.searchParams.get('name') === 'Sam')).toBe(true)
    await act(async () => slow.resolve(json(rows.slice(0, 1), 200, { 'X-Total-Count': '1' })))
    expect(status()).toBe('Showing 1–24 of 60 providers')
    expect(requests.at(-1)?.auth).toBe('Bearer synthetic-token-2')
  })

  it('removes the directory when the session ends', async () => {
    await renderAs('clinician')
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Providers' })).toBeNull())
  })
})

/* ------------------------------------------------------------------ */
/* Details                                                             */
/* ------------------------------------------------------------------ */

describe('API providers — details', () => {
  it('loads the current record, shows only stored fields, and returns focus on close', async () => {
    await renderAs('viewer')
    rows[1].phone = '555-0199'
    const opener = screen.getByRole('button', { name: 'View details for Given02 Sample' })
    await userEvent.click(opener)
    const dialog = await screen.findByRole('dialog', { name: 'Given02 Sample' })
    await within(dialog).findByText('Record created')
    expect(details()).toEqual(['/providers/2'])
    expect(within(dialog).getByText('Dermatology')).toBeTruthy()
    // The current record, not the copy from the list.
    expect(within(dialog).getByRole('link', { name: '555-0199' })).toBeTruthy()
    expect(within(dialog).getByText('Provider ID').nextElementSibling?.textContent).toBe('2')
    expect(within(dialog).queryByText(/^(Department|Location|New patients)$/)).toBeNull()
    expect(within(dialog).queryByRole('button', { name: /^(Edit|Delete)/ })).toBeNull()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close provider details' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(opener)
  })

  it('closes with Escape and returns focus to the card', async () => {
    await renderAs('clinician')
    const opener = screen.getByRole('button', { name: 'View details for Given03 Testcase' })
    await userEvent.click(opener)
    const dialog = await screen.findByRole('dialog', { name: 'Given03 Testcase' })
    await within(dialog).findByText('Record created')
    act(() => pressEscapeIn(dialog as HTMLDialogElement))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(opener)
  })

  it('says when the provider no longer exists and offers to refresh the directory', async () => {
    await renderAs('clinician')
    rows = rows.filter((r) => r.id !== 1)
    await userEvent.click(screen.getByRole('button', { name: 'View details for Given01 Synthetic' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/This provider no longer exists/)).toBeTruthy()
    const before = lists().length
    await userEvent.click(within(dialog).getByRole('button', { name: 'Refresh directory' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() => expect(lists().length).toBe(before + 1))
    await waitFor(() => expect(status()).toBe('Showing 1–24 of 59 providers'))
  })

  it.each([
    ['a server error', () => json({ detail: 'Traceback: secret_internal_value' }, 500)],
    ['a malformed record', () => json({ id: 1, first_name: 'Only' })],
  ])('shows a safe, retryable error for %s', async (_name, reply) => {
    await renderAs('clinician')
    let fail = true
    override = (_method, url) => (fail && /\/providers\/\d+$/.test(url.pathname) ? reply() : undefined)
    await userEvent.click(screen.getByRole('button', { name: 'View details for Given01 Synthetic' }))
    const dialog = await screen.findByRole('dialog')
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toMatch(/Unable to load provider details/)
    expect(alert.textContent).not.toMatch(/Traceback|secret_internal_value/)
    // The directory entry stays in the header; no details are shown from the list copy.
    expect(within(dialog).queryByText('Record created')).toBeNull()
    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await within(dialog).findByText('Record created')).toBeTruthy()
  })

  it('discards an open detail dialog when the session ends', async () => {
    await renderAs('clinician')
    await userEvent.click(screen.getByRole('button', { name: 'View details for Given01 Synthetic' }))
    await screen.findByRole('dialog')
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

/* ------------------------------------------------------------------ */
/* Accessibility                                                       */
/* ------------------------------------------------------------------ */

describe('API providers — accessibility', () => {
  it('labels the search form and fields, and has no axe violations', async () => {
    const { container } = await renderAs('clinician')
    const search = screen.getByRole('search', { name: 'Search providers' })
    expect(within(search).getByLabelText('Name').getAttribute('aria-describedby')).toBeTruthy()
    expect(within(search).getByLabelText('Specialty').getAttribute('aria-describedby')).toBeTruthy()
    const results = await axe(container, { rules: { region: { enabled: false }, 'color-contrast': { enabled: false } } })
    expect(results.violations.map((v) => v.id)).toEqual([])
  })

  it('searches with the keyboard alone', async () => {
    await renderAs('clinician')
    screen.getByLabelText('Name').focus()
    await userEvent.keyboard('Fix')
    await userEvent.tab()
    await userEvent.keyboard('Neu{Enter}')
    await waitFor(() => expect(lists().at(-1)).toBe('?name=Fix&specialty=Neu&limit=24&offset=0'))
  })
})
