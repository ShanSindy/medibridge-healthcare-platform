// @vitest-environment jsdom
/**
 * API-mode appointment management against a synthetic in-memory backend (no network, no real data):
 * retrieval, the live calendar, booking, rescheduling, cancelling, unknown outcomes, permissions and
 * sessions. "Now" is 10 June 2026 at 12:00 local, in a zone with daylight-saving changes.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { getAuthState, signIn, signOut } from '../services/auth'
import { installDialogStub, pressEscapeIn } from '../test/dialogStub'
import { AppointmentsPage } from './AppointmentsPage'

declare const process: { env: Record<string, string | undefined> }
// Before any module reads the zone: formatters capture it when they are created.
vi.hoisted(() => {
  process.env.TZ = 'America/New_York'
})

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

/* ------------------------------------------------------------------ */
/* Synthetic backend                                                   */
/* ------------------------------------------------------------------ */

interface Row {
  id: number
  patient_id: number
  provider_id: number
  starts_at: string
  ends_at: string
  reason: string | null
  status: 'scheduled' | 'completed' | 'cancelled'
  created_at: string
  version: number
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

const SURNAMES = ['Synthetic', 'Sample', 'Testcase', 'Fixture', 'Mockwell']
const PATIENTS = Array.from({ length: 12 }, (_, i) => ({
  id: i + 1,
  first_name: `Pat${String(i + 1).padStart(2, '0')}`,
  last_name: SURNAMES[i % SURNAMES.length],
  date_of_birth: '1980-01-01',
  gender: 'unknown',
}))
const PROVIDERS = [
  { id: 1, first_name: 'Prov', last_name: 'Alpha', specialty: 'Cardiology', email: null, phone: null, created_at: '2026-01-01T00:00:00Z' },
  { id: 2, first_name: 'Prov', last_name: 'Beta', specialty: 'Neurology', email: null, phone: null, created_at: '2026-01-01T00:00:00Z' },
  { id: 3, first_name: 'Prov', last_name: 'Gamma', specialty: 'Dermatology', email: null, phone: null, created_at: '2026-01-01T00:00:00Z' },
]
const patientLabel = (id: number) => `${PATIENTS[id - 1].first_name} ${PATIENTS[id - 1].last_name}`
const providerLabel = (id: number) => `${PROVIDERS[id - 1].first_name} ${PROVIDERS[id - 1].last_name}`

/** Appointments on 1-28 June 2026 at 09:00 local (13:00Z), then 11:00, ...; ids 7n are cancelled, 5n completed. */
function makeRows(count: number): Row[] {
  return Array.from({ length: count }, (_, i) => {
    const id = i + 1
    const start = new Date(Date.UTC(2026, 5, 1 + (i % 28), 13 + Math.floor(i / 28) * 2))
    return {
      id,
      patient_id: (i % 12) + 1,
      provider_id: (i % 3) + 1,
      starts_at: start.toISOString(),
      ends_at: new Date(start.getTime() + 30 * 60_000).toISOString(),
      reason: id % 6 === 0 ? null : `Reason ${id}`,
      status: id % 7 === 0 ? 'cancelled' : id % 5 === 0 ? 'completed' : 'scheduled',
      created_at: '2026-05-01T10:00:00Z',
      version: 1,
    }
  })
}

type Reply = Response | Promise<Response>
let role: string
let rows: Row[]
let requests: Array<{ method: string; url: URL; body: unknown }>
let override: ((method: string, url: URL, body: unknown) => Reply | undefined) | null
let token: string
let nextId: number

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

const CONFLICT = 'This provider already has a scheduled appointment during the requested time.'
const prefix = (value: string, p: string | null) => p === null || value.toLowerCase().startsWith(p.toLowerCase())

function overlaps(candidate: Row, ignore?: number) {
  return rows.some(
    (r) =>
      r.id !== ignore &&
      r.status === 'scheduled' &&
      r.provider_id === candidate.provider_id &&
      r.starts_at < candidate.ends_at &&
      candidate.starts_at < r.ends_at,
  )
}

function details(row: Row) {
  return {
    ...row,
    patient_name: patientLabel(row.patient_id),
    provider_name: providerLabel(row.provider_id),
    provider_specialty: PROVIDERS[row.provider_id - 1].specialty,
  }
}

function backend(method: string, url: URL, body: unknown): Reply {
  const path = url.pathname.replace(/^.*?(?=\/(appointments|patients|providers))/, '')
  const custom = override?.(method, url, body)
  if (custom) return custom
  const q = url.searchParams
  if (path === '/patients' && method === 'GET') {
    const matches = PATIENTS.filter((p) => prefix(p.last_name, q.get('family')))
    const limit = Number(q.get('limit') ?? 25)
    const offset = Number(q.get('offset') ?? 0)
    return json(matches.slice(offset, offset + limit), 200, { 'X-Total-Count': String(matches.length) })
  }
  if (path === '/providers' && method === 'GET') {
    const matches = PROVIDERS.filter((p) => prefix(p.last_name, q.get('name')) || prefix(p.first_name, q.get('name')))
    const limit = Number(q.get('limit') ?? 25)
    const offset = Number(q.get('offset') ?? 0)
    return json(matches.slice(offset, offset + limit), 200, { 'X-Total-Count': String(matches.length) })
  }
  const mayWrite = role === 'admin' || role === 'scheduler'
  if (path === '/appointments' && method === 'GET') {
    let matches = rows.filter(
      (r) =>
        (!q.get('patient_id') || r.patient_id === Number(q.get('patient_id'))) &&
        (!q.get('provider_id') || r.provider_id === Number(q.get('provider_id'))) &&
        (!q.get('status') || r.status === q.get('status')) &&
        (!q.get('starts_from') || new Date(r.starts_at) >= new Date(q.get('starts_from') as string)) &&
        (!q.get('starts_before') || new Date(r.starts_at) < new Date(q.get('starts_before') as string)),
    )
    matches = [...matches].sort((a, b) => a.starts_at.localeCompare(b.starts_at) || a.id - b.id)
    const limit = Number(q.get('limit') ?? matches.length)
    const offset = Number(q.get('offset') ?? 0)
    const items = matches.slice(offset, offset + limit).map((r) => (q.get('include_details') === 'true' ? details(r) : r))
    return json(items, 200, { 'X-Total-Count': String(matches.length) })
  }
  if (path === '/appointments' && method === 'POST') {
    if (!mayWrite) return json({ detail: 'Forbidden' }, 403)
    const b = body as Record<string, unknown>
    if (!PATIENTS.some((p) => p.id === b.patient_id)) return json({ detail: 'Patient not found' }, 404)
    if (!PROVIDERS.some((p) => p.id === b.provider_id)) return json({ detail: 'Provider not found' }, 404)
    const row: Row = {
      id: nextId++,
      patient_id: b.patient_id as number,
      provider_id: b.provider_id as number,
      starts_at: new Date(b.starts_at as string).toISOString(),
      ends_at: new Date(b.ends_at as string).toISOString(),
      reason: (b.reason as string | null) ?? null,
      status: 'scheduled',
      created_at: '2026-06-10T16:00:00Z',
      version: 1,
    }
    if (overlaps(row)) return json({ detail: CONFLICT }, 409)
    rows.push(row)
    return json(row, 201)
  }
  const one = /^\/appointments\/(\d+)(\/cancel)?$/.exec(path)
  if (one) {
    const row = rows.find((r) => r.id === Number(one[1]))
    if (!row) return json({ detail: 'Appointment not found' }, 404)
    if (method === 'GET') return json(row)
    if (!mayWrite) return json({ detail: 'Forbidden' }, 403)
    // The backend's contract (Phase 6.5): versions, terminal states, idempotent repeats.
    const stale = () => json({ detail: 'This appointment was changed.', code: 'appointment_version_conflict' }, 409)
    const terminal = () => json({ detail: 'This appointment cannot be changed.', code: 'appointment_state_conflict' }, 409)
    if (method === 'PATCH' && one[2]) {
      const sent = (body as { version?: number } | null)?.version
      if (row.status === 'cancelled') return json(row)
      if (row.status !== 'scheduled') return terminal()
      if (sent !== undefined && sent !== row.version) return stale()
      row.status = 'cancelled'
      row.version += 1
      return json(row)
    }
    if (method === 'PUT') {
      const b = body as Record<string, string | number | null>
      if (!Number.isInteger(b.version)) return json({ detail: [{ type: 'missing', loc: ['body', 'version'], msg: 'x' }] }, 422)
      const next: Row = {
        ...row,
        starts_at: new Date(b.starts_at as string).toISOString(),
        ends_at: new Date(b.ends_at as string).toISOString(),
        status: b.status as Row['status'],
        reason: b.reason as string | null,
      }
      const same = (['starts_at', 'ends_at', 'status', 'reason'] as const).every((key) => next[key] === row[key])
      if (same) return json(row)
      if (row.status !== 'scheduled') return terminal()
      if (b.version !== row.version) return stale()
      if (next.status === 'scheduled' && overlaps(next, row.id)) return json({ detail: CONFLICT }, 409)
      Object.assign(row, next, { version: row.version + 1 })
      return json(row)
    }
  }
  return json({ detail: 'Not Found' }, 404)
}

let restoreDialog: () => void

beforeEach(() => {
  restoreDialog = installDialogStub()
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 5, 10, 12, 0) })
  role = 'scheduler'
  rows = makeRows(60)
  nextId = 1000
  requests = []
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
      const body = typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
      requests.push({ method, url, body })
      const reply = backend(method, url, body)
      return new Promise<Response>((resolve, reject) => {
        init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        Promise.resolve(reply).then(resolve, reject)
      })
    }),
  )
})

afterEach(() => {
  cleanup()
  signOut()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  restoreDialog()
})

async function signInAndRender(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  return render(
    <PageHeader title="Appointments">
      <AppointmentsPage />
    </PageHeader>,
  )
}

async function renderAs(nextRole: string) {
  const view = await signInAndRender(nextRole)
  await screen.findByRole('region', { name: 'Appointments' })
  return view
}

const lists = () => requests.filter((r) => r.method === 'GET' && /\/appointments$/.test(r.url.pathname))
const listQueries = () => lists().map((r) => Object.fromEntries(r.url.searchParams))
const writes = () => requests.filter((r) => r.method !== 'GET')
const status = () => screen.getByTestId('appointment-result-status').textContent
const table = () => screen.getByRole('region', { name: 'Appointments' })
const bodyRows = () => within(table()).getAllByRole('row').slice(1)
const field = (label: string) => screen.getByLabelText(new RegExp(`^${label}`))
const setValue = (label: string, value: string) => fireEvent.change(field(label), { target: { value } })
const nextPage = () => userEvent.click(within(screen.getByRole('navigation', { name: 'appointments pages' })).getByRole('button', { name: /Next/ }))
const refreshButton = () => screen.getByRole('button', { name: 'Refresh appointments' })

/** Chooses a record in a directory picker inside the open dialog by searching for it. */
async function pick(group: string, search: string, name: string) {
  const picker = within(screen.getByRole('dialog')).getByRole('group', { name: group })
  await userEvent.type(within(picker).getByRole('searchbox'), search)
  await userEvent.click(await within(picker).findByRole('button', { name: new RegExp(`^Select ${name}`) }))
}

/** Opens the booking dialog and fills it for Pat01 Synthetic with Prov Alpha. */
async function fillBooking(start = '2026-06-20T10:00', end = '2026-06-20T10:30', reason = 'Synthetic follow-up') {
  await userEvent.click(screen.getByRole('button', { name: 'Book appointment' }))
  const dialog = await screen.findByRole('dialog', { name: 'Book appointment' })
  await pick('Patient', 'Syn', 'Pat01 Synthetic')
  await pick('Provider', 'Alpha', 'Prov Alpha')
  setValue('Start', start)
  setValue('End', end)
  if (reason) setValue('Reason', reason)
  return dialog
}

/* ------------------------------------------------------------------ */
/* Retrieval                                                           */
/* ------------------------------------------------------------------ */

describe('API appointments — retrieval', () => {
  it('loads the first server page with details and shows the server total, never the unpaged list', async () => {
    await renderAs('scheduler')
    expect(listQueries()).toEqual([{ include_details: 'true', limit: '25', offset: '0' }])
    expect(bodyRows()).toHaveLength(25)
    expect(status()).toBe('Showing 1–25 of 60 appointments')
    expect(screen.getByTestId('appointment-result-status').getAttribute('role')).toBe('status')
    expect(lists().every((r) => r.url.searchParams.has('limit'))).toBe(true)
  })

  it('names the zone without claiming that the current UTC offset applies to every appointment', async () => {
    // "Now" is in June (UTC-04:00); the schedule also holds winter appointments at UTC-05:00.
    await renderAs('scheduler')
    const description = screen.getByText(/Times are shown in America\/New_York/)
    expect(description.textContent).toMatch(/offset in force on each appointment's date/)
    expect(description.textContent).not.toMatch(/UTC[-+]\d/)
  })

  it('shows names from the details, the status in words, and no demo-only fields', async () => {
    await renderAs('scheduler')
    const first = bodyRows()[0]
    expect(within(first).getByText('Pat01 Synthetic')).toBeTruthy()
    expect(within(first).getByText('Prov Alpha')).toBeTruthy()
    expect(within(first).getByText('Cardiology')).toBeTruthy()
    expect(within(first).getByText('Reason 1')).toBeTruthy()
    expect(within(first).getByText('Scheduled')).toBeTruthy()
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/telehealth|in person|Northside|DEMO-|MRN/i)
    expect(screen.getByText(/America\/New_York/)).toBeTruthy()
  })

  it('pages on the server and stops at the boundaries', async () => {
    await renderAs('scheduler')
    await nextPage()
    await waitFor(() => expect(status()).toBe('Showing 26–50 of 60 appointments'))
    await nextPage()
    await waitFor(() => expect(status()).toBe('Showing 51–60 of 60 appointments'))
    await nextPage()
    expect(listQueries().map((q) => q.offset)).toEqual(['0', '25', '50'])
  })

  it('sends status, provider, patient and date filters exactly, and restarts at page 1', async () => {
    await renderAs('scheduler')
    await nextPage()
    await waitFor(() => expect(status()).toMatch(/^Showing 26/))
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'scheduled')
    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ status: 'scheduled', offset: '0' }))
    await userEvent.click(screen.getByRole('button', { name: 'Filter by provider' }))
    await userEvent.click(await screen.findByRole('button', { name: /^Select Prov Beta/ }))
    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ status: 'scheduled', provider_id: '2' }))
    await userEvent.click(screen.getByRole('button', { name: 'Filter by patient' }))
    await userEvent.type(screen.getByRole('searchbox', { name: /patient/i }), 'Syn')
    await userEvent.click(await screen.findByRole('button', { name: /^Select Pat01 Synthetic/ }))
    setValue('From date', '2026-06-03')
    setValue('To date', '2026-06-20')
    await waitFor(() =>
      expect(listQueries().at(-1)).toEqual({
        status: 'scheduled',
        provider_id: '2',
        patient_id: '1',
        starts_from: '2026-06-03T04:00:00.000Z',
        starts_before: '2026-06-21T04:00:00.000Z',
        include_details: 'true',
        limit: '25',
        offset: '0',
      }),
    )
    await waitFor(() => expect(status()).toBe('No appointments match these filters.'))
  })

  it('sends no request for an end date before the start date and says so', async () => {
    await renderAs('scheduler')
    setValue('From date', '2026-06-20')
    await waitFor(() => expect(lists()).toHaveLength(2))
    setValue('To date', '2026-06-10')
    expect(await screen.findByText(/End date must be on or after the start date/)).toBeTruthy()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(lists()).toHaveLength(2)
    expect(status()).toBe('No appointments match these filters.')
  })

  it('ignores a superseded response that arrives after a newer one', async () => {
    await renderAs('scheduler')
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('status') === 'completed' ? slow.promise : undefined)
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'completed')
    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ status: 'completed' }))
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'cancelled')
    await waitFor(() => expect(status()).toBe('Showing 1–8 of 8 appointments'))
    await act(async () => slow.resolve(json([details(rows[4])], 200, { 'X-Total-Count': '1' })))
    expect(status()).toBe('Showing 1–8 of 8 appointments')
    expect(bodyRows().every((row) => within(row).queryByText('Cancelled'))).toBe(true)
  })

  it('keeps results visible and marks them busy while refreshing', async () => {
    await renderAs('scheduler')
    const slow = deferred()
    override = () => slow.promise
    await userEvent.click(refreshButton())
    expect(bodyRows()).toHaveLength(25)
    expect(table().closest('[aria-busy="true"]')).toBeTruthy()
    override = null
    await act(async () => slow.resolve(json(rows.slice(0, 25).map(details), 200, { 'X-Total-Count': '60' })))
    await waitFor(() => expect(table().closest('[aria-busy="true"]')).toBeNull())
  })

  it('falls back to the last page with one extra request when the total shrinks', async () => {
    rows = makeRows(30)
    await renderAs('scheduler')
    await nextPage()
    await waitFor(() => expect(status()).toBe('Showing 26–30 of 30 appointments'))
    rows = makeRows(20)
    await userEvent.click(refreshButton())
    await waitFor(() => expect(status()).toBe('Showing 1–20 of 20 appointments'))
    expect(listQueries().slice(2).map((q) => q.offset)).toEqual(['25', '0'])
  })

  it('treats a page without X-Total-Count as an invalid response, not a list with a guessed total', async () => {
    override = (method, url) =>
      method === 'GET' && /\/appointments$/.test(url.pathname) ? json(rows.slice(0, 3).map(details)) : undefined
    await signInAndRender('scheduler')
    expect(await screen.findByText('Unable to load appointments')).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Appointments' })).toBeNull()
  })

  it('explains an empty schedule, and an error with a retry that shows no backend text', async () => {
    rows = []
    await signInAndRender('scheduler')
    expect(await screen.findByText('No appointments are scheduled yet')).toBeTruthy()
    cleanup()
    signOut()
    rows = makeRows(5)
    override = () => json({ detail: 'internal secret' }, 500)
    await signInAndRender('scheduler')
    expect(await screen.findByText('Unable to load appointments')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/internal secret/)
    override = null
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByRole('region', { name: 'Appointments' })
  })
})

/* ------------------------------------------------------------------ */
/* Calendar                                                            */
/* ------------------------------------------------------------------ */

async function openCalendar() {
  await userEvent.click(screen.getByRole('button', { name: 'Calendar' }))
  await screen.findByRole('heading', { name: 'June 2026' })
}
const calendarQueries = () => listQueries().filter((q) => q.limit === '100')

describe('API appointments — calendar', () => {
  it('loads the visible month with timezone-aware bounds, including months around a clock change', async () => {
    await renderAs('scheduler')
    await openCalendar()
    await waitFor(() => expect(calendarQueries()).toHaveLength(1))
    expect(calendarQueries()[0]).toEqual({
      starts_from: '2026-05-31T04:00:00.000Z',
      starts_before: '2026-07-05T04:00:00.000Z',
      include_details: 'true',
      limit: '100',
      offset: '0',
    })
    await userEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    await userEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    await screen.findByRole('heading', { name: 'April 2026' })
    await waitFor(() =>
      expect(calendarQueries().at(-1)).toMatchObject({
        starts_from: '2026-03-29T04:00:00.000Z',
        starts_before: '2026-05-03T04:00:00.000Z',
      }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Previous month' }))
    await screen.findByRole('heading', { name: 'March 2026' })
    await waitFor(() =>
      expect(calendarQueries().at(-1)).toMatchObject({
        starts_from: '2026-03-01T05:00:00.000Z',
        starts_before: '2026-04-05T04:00:00.000Z',
      }),
    )
  })

  it('names the time zone and states, visibly and once, that empty space is not availability', async () => {
    await renderAs('scheduler')
    await openCalendar()
    const zone = screen.getByText(/times in America\/New_York/)
    expect(zone.textContent).not.toMatch(/UTC[-+]\d/)
    const sentence = 'Empty space does not mean a provider is available; the schedule does not record availability.'
    expect(screen.getByText(sentence)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Day' }))
    expect(screen.getAllByText(sentence)).toHaveLength(1)
  })

  it('shows cancelled appointments distinctly, in words and not by colour alone', async () => {
    await renderAs('scheduler')
    await openCalendar()
    await userEvent.click(screen.getByRole('button', { name: 'Day' }))
    for (let i = 0; i < 3; i++) await userEvent.click(screen.getByRole('button', { name: 'Previous day' }))
    await screen.findByRole('heading', { name: /Sunday, June 7, 2026/ })
    const items = await screen.findAllByRole('button', { name: /Cancelled/ })
    expect(items.length).toBeGreaterThan(0)
    expect(within(items[0]).getAllByText('Cancelled').length).toBeGreaterThan(0)
    expect(items[0].querySelector('svg')).toBeTruthy()
  })

  it('pages through a busy range at 100 and says when the cap leaves some out', async () => {
    rows = Array.from({ length: 1100 }, (_, i) => ({ ...makeRows(1)[0], id: i + 1, patient_id: 1, provider_id: 1 }))
    await renderAs('scheduler')
    await openCalendar()
    await waitFor(() => expect(calendarQueries()).toHaveLength(10))
    expect(calendarQueries().map((q) => q.offset)).toEqual(['0', '100', '200', '300', '400', '500', '600', '700', '800', '900'])
    expect(await screen.findByText('Showing the first 1000 of 1100 appointments in this period')).toBeTruthy()
  })

  it('loads every page without a cap message when the range fits in the cap', async () => {
    rows = makeRows(250)
    await renderAs('scheduler')
    await openCalendar()
    await waitFor(() => expect(calendarQueries()).toHaveLength(3))
    await waitFor(() => expect(screen.getByText(/250 appointments in this month/)).toBeTruthy())
    expect(screen.queryByText(/Showing the first/)).toBeNull()
  })

  it('ignores the answer for a range the user has already left', async () => {
    await renderAs('scheduler')
    const slow = deferred()
    let first = true
    override = (_method, url) => {
      if (url.searchParams.get('limit') !== '100' || !first) return undefined
      first = false
      return slow.promise
    }
    await openCalendar()
    await waitFor(() => expect(calendarQueries()).toHaveLength(1))
    await userEvent.click(screen.getByRole('button', { name: 'Next month' }))
    await screen.findByRole('heading', { name: 'July 2026' })
    await waitFor(() => expect(calendarQueries()).toHaveLength(2))
    await act(async () => slow.resolve(json(rows.slice(0, 3).map(details), 200, { 'X-Total-Count': '3' })))
    expect(screen.queryByText(/3 appointments in this month/)).toBeNull()
    // July's grid starts on Sunday 28 June, which holds appointments 28 and 56.
    await waitFor(() => expect(screen.getByText(/^2 appointments in this month/)).toBeTruthy())
  })

  it('uses the status filter and offers no date inputs', async () => {
    await renderAs('scheduler')
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'scheduled')
    await openCalendar()
    expect(screen.queryByLabelText('From date')).toBeNull()
    await waitFor(() => expect(calendarQueries().at(-1)).toMatchObject({ status: 'scheduled' }))
  })
})

/* ------------------------------------------------------------------ */
/* Booking                                                             */
/* ------------------------------------------------------------------ */

describe('API appointments — book', () => {
  it('requires a confirmation step, then sends one POST with instants and refreshes the list', async () => {
    await renderAs('scheduler')
    await fillBooking()
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect(writes()).toHaveLength(0)
    expect(await screen.findByText(/Book Pat01 Synthetic with Prov Alpha on/)).toBeTruthy()
    expect(within(screen.getByRole('dialog')).getByText(/America\/New_York/)).toBeTruthy()
    const before = lists().length
    await userEvent.click(screen.getByRole('button', { name: 'Confirm booking' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toHaveLength(1)
    expect(writes()[0].method).toBe('POST')
    expect(writes()[0].body).toEqual({
      patient_id: 1,
      provider_id: 1,
      starts_at: '2026-06-20T14:00:00.000Z',
      ends_at: '2026-06-20T14:30:00.000Z',
      reason: 'Synthetic follow-up',
    })
    await waitFor(() => expect(lists().length).toBeGreaterThan(before))
    expect(screen.getByText('Appointment booked.')).toBeTruthy()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Book appointment' }))
  })

  it('sends a single request when the confirm button is double clicked', async () => {
    await renderAs('scheduler')
    await fillBooking()
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    await userEvent.dblClick(await screen.findByRole('button', { name: 'Confirm booking' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toHaveLength(1)
  })

  it('names the UTC offset in force at the appointment, not at the moment of booking', async () => {
    // "Now" is in June (UTC-04:00); a December appointment is at UTC-05:00. Found in the real-backend run,
    // where the review said "(UTC-06:00)" for a September appointment booked in December.
    await renderAs('scheduler')
    await fillBooking('2026-12-15T10:00', '2026-12-15T10:30')
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect(await screen.findByText('Times are in America/New_York (UTC-05:00).')).toBeTruthy()
  })

  it('validates before sending: patient, provider, times, end after start, reason length', async () => {
    await renderAs('scheduler')
    await userEvent.click(screen.getByRole('button', { name: 'Book appointment' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Review booking' }))
    expect((await screen.findAllByText('Choose a patient')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Choose a provider').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Enter a start time').length).toBeGreaterThan(0)
    await pick('Patient', 'Syn', 'Pat01 Synthetic')
    await pick('Provider', 'Alpha', 'Prov Alpha')
    setValue('Start', '2026-06-20T10:00')
    setValue('End', '2026-06-20T10:00')
    setValue('Reason', 'x'.repeat(501))
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect((await screen.findAllByText('End time must be after the start time')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Reason must be 500 characters or fewer').length).toBeGreaterThan(0)
    expect(writes()).toHaveLength(0)
  })

  it('refuses a start time the clocks skip, and says which offset a repeated time uses', async () => {
    await renderAs('scheduler')
    await fillBooking('2026-03-08T02:30', '2026-03-08T03:30')
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect((await screen.findAllByText(/does not exist in America\/New_York because the clocks move forward/)).length).toBeGreaterThan(0)
    expect(writes()).toHaveLength(0)
    setValue('Start', '2026-11-01T01:30')
    setValue('End', '2026-11-01T02:30')
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    expect(
      await screen.findByText(/This start time occurs twice because the clocks go back\. The earlier one \(UTC-04:00\) will be used/),
    ).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm booking' }))
    await waitFor(() => expect(writes()).toHaveLength(1))
    expect(writes()[0].body).toMatchObject({ starts_at: '2026-11-01T05:30:00.000Z', ends_at: '2026-11-01T07:30:00.000Z' })
  })

  it('keeps the form and the entered values on a conflict and explains it plainly', async () => {
    await renderAs('scheduler')
    // Appointment 1 is Prov Alpha on 1 June 09:00-09:30 local, scheduled.
    await fillBooking('2026-06-01T09:00', '2026-06-01T09:15', 'Kept reason')
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm booking' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toMatch(/This provider already has a scheduled appointment during that time/)
    expect(field('Start')).toHaveProperty('value', '2026-06-01T09:00')
    expect(field('Reason')).toHaveProperty('value', 'Kept reason')
    expect(screen.getByText('Selected: Pat01 Synthetic')).toBeTruthy()
    expect(screen.queryByText(/find another time|available times|suggest/i)).toBeNull()
    expect(writes()).toHaveLength(1)
  })

  it('names which record is gone on a 404 from the server', async () => {
    await renderAs('scheduler')
    await fillBooking()
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    override = (method) => (method === 'POST' ? json({ detail: 'Provider not found' }, 404) : undefined)
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm booking' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/The provider no longer exists/)
    override = (method) => (method === 'POST' ? json({ detail: 'Patient not found' }, 404) : undefined)
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm booking' }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toMatch(/The patient no longer exists/))
  })

  it('can be operated by keyboard and returns focus to the trigger when discarded', async () => {
    await renderAs('scheduler')
    const trigger = screen.getByRole('button', { name: 'Book appointment' })
    trigger.focus()
    await userEvent.keyboard('{Enter}')
    const dialog = (await screen.findByRole('dialog', { name: 'Book appointment' })) as HTMLDialogElement
    const search = within(within(dialog).getByRole('group', { name: 'Patient' })).getByRole('searchbox')
    search.focus()
    await userEvent.keyboard('Syn')
    await screen.findByRole('button', { name: /^Select Pat01 Synthetic/ })
    await userEvent.tab()
    expect(document.activeElement?.textContent).toMatch(/Pat01 Synthetic/)
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('Selected: Pat01 Synthetic')).toBeTruthy()
    act(() => pressEscapeIn(dialog))
    const keep = await screen.findByRole('button', { name: 'Keep editing' })
    expect(document.activeElement).toBe(keep)
    await userEvent.tab()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(trigger)
  })
})

/* ------------------------------------------------------------------ */
/* Rescheduling                                                        */
/* ------------------------------------------------------------------ */

describe('API appointments — reschedule', () => {
  it('is offered only for scheduled appointments', async () => {
    await renderAs('scheduler')
    const reschedule = (row: HTMLElement) => within(row).queryByRole('button', { name: /Reschedule appointment for/ })
    expect(reschedule(bodyRows()[0])).toBeTruthy()
    const cancelledRow = bodyRows().find((row) => within(row).queryByText('Cancelled'))!
    const completedRow = bodyRows().find((row) => within(row).queryByText('Completed'))!
    expect(reschedule(cancelledRow)).toBeNull()
    expect(reschedule(completedRow)).toBeNull()
    expect(within(cancelledRow).queryByRole('button', { name: /Cancel appointment for/ })).toBeNull()
    expect(within(completedRow).queryByRole('button', { name: /Cancel appointment for/ })).toBeNull()
  })

  it('resends the current status and reason in the PUT, after a confirmation showing old and new', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for Pat01 Synthetic/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Reschedule appointment' })
    expect(field('Start')).toHaveProperty('value', '2026-06-01T09:00')
    expect(dialog.textContent).toMatch(/Pat01 Synthetic/)
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(screen.getByRole('button', { name: 'Review change' }))
    expect(writes()).toHaveLength(0)
    expect(
      await screen.findByText(/From Mon, Jun 1, 2026, 9:00 AM – 9:30 AM to Mon, Jun 1, 2026, 11:00 AM – 11:30 AM/),
    ).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm new time' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toHaveLength(1)
    expect(writes()[0].method).toBe('PUT')
    expect(writes()[0].body).toEqual({
      version: 1,
      starts_at: '2026-06-01T15:00:00.000Z',
      ends_at: '2026-06-01T15:30:00.000Z',
      status: 'scheduled',
      reason: 'Reason 1',
    })
    expect(screen.getByText('Appointment rescheduled.')).toBeTruthy()
  })

  it('resends a null reason when the appointment had none', async () => {
    rows[0].reason = null
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    await waitFor(() => expect(writes()).toHaveLength(1))
    expect(writes()[0].body).toHaveProperty('reason', null)
  })

  it('reads nothing before writing: the PUT is conditional on the version the list showed', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    const before = requests.length
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    await waitFor(() => expect(writes()).toHaveLength(1))
    expect(requests.slice(before).filter((r) => r.method === 'GET' && /\/appointments\/1$/.test(r.url.pathname))).toHaveLength(0)
    expect(writes()[0].body).toHaveProperty('version', 1)
  })

  it('refuses a stale reschedule without discarding the entry, shows the new details, and needs a fresh confirmation', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    // Someone else edits the appointment after the list loaded.
    rows[0].reason = 'Changed by someone else'
    rows[0].version = 2
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toMatch(/changed by someone else/)
    expect(alert.textContent).toMatch(/Changed by someone else/)
    expect(writes()).toHaveLength(1) // the refused PUT; nothing was resent
    expect(rows[0].starts_at).toBe('2026-06-01T13:00:00.000Z') // unchanged
    // The entry is kept, on the edit step, and nothing is replayed.
    expect(field('Start')).toHaveProperty('value', '2026-06-01T11:00')
    expect(field('End')).toHaveProperty('value', '2026-06-01T11:30')
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(writes()).toHaveLength(1)
    // A deliberate second confirmation is conditional on the version just read, with the reason it showed.
    await userEvent.click(screen.getByRole('button', { name: 'Review change' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    await waitFor(() => expect(writes()).toHaveLength(2))
    expect(writes()[1].body).toMatchObject({ version: 2, reason: 'Changed by someone else' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(rows[0].starts_at).toBe('2026-06-01T15:00:00.000Z')
  })

  it('never revives a cancelled appointment: the refused PUT blocks the dialog and refreshes the schedule', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    rows[0].status = 'cancelled'
    rows[0].version = 2
    const before = lists().length
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/can no longer be rescheduled/)
    expect(rows[0].status).toBe('cancelled')
    expect(writes()).toHaveLength(1)
    await waitFor(() => expect(lists().length).toBeGreaterThan(before))
    expect(screen.getByRole('button', { name: 'Confirm new time' }).hasAttribute('disabled')).toBe(true)
  })

  it('keeps the dialog open with the new values on a conflict', async () => {
    await renderAs('scheduler')
    // Appointment 4 is also Prov Alpha, on 4 June 09:00 local; move appointment 1 onto it.
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-04T09:00')
    setValue('End', '2026-06-04T09:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/already has a scheduled appointment during that time/)
    expect(field('Start')).toHaveProperty('value', '2026-06-04T09:00')
  })

  it('says the appointment no longer exists on a 404 and refreshes the schedule', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    rows = rows.filter((r) => r.id !== 1)
    const before = lists().length
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/This appointment no longer exists/)
    await waitFor(() => expect(lists().length).toBeGreaterThan(before))
  })
})

/* ------------------------------------------------------------------ */
/* Cancelling                                                          */
/* ------------------------------------------------------------------ */

describe('API appointments — cancel', () => {
  it('asks first, naming the appointment and that it is not undone here, then sends one PATCH', async () => {
    await renderAs('scheduler')
    const trigger = () => within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for Pat01 Synthetic/ })
    await userEvent.click(trigger())
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog.textContent).toMatch(/Pat01 Synthetic/)
    expect(dialog.textContent).toMatch(/Prov Alpha/)
    expect(dialog.textContent).toMatch(/Mon, Jun 1, 2026/)
    expect(dialog.textContent).toMatch(/cannot be undone here/)
    expect(writes()).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Keep appointment' }))
    expect(writes()).toHaveLength(0)
    expect(document.activeElement).toBe(trigger())
    await userEvent.click(trigger())
    await userEvent.dblClick(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(writes().map((w) => [w.method, w.url.pathname.replace(/^.*(?=\/appointments)/, '')])).toEqual([
      ['PATCH', '/appointments/1/cancel'],
    ])
    expect(await screen.findByText('Appointment cancelled.')).toBeTruthy()
    await waitFor(() => expect(within(bodyRows()[0]).getByText('Cancelled')).toBeTruthy())
    expect(within(bodyRows()[0]).queryByRole('button', { name: /Cancel appointment for/ })).toBeNull()
  })

  it('reports a 404 as no longer existing', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for/ }))
    rows = rows.filter((r) => r.id !== 1)
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/This appointment no longer exists/)
  })

  it('sends the version the list showed and refuses a stale cancellation, then needs a fresh confirmation', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for/ }))
    rows[0].starts_at = '2026-06-01T15:00:00.000Z'
    rows[0].ends_at = '2026-06-01T15:30:00.000Z'
    rows[0].version = 2
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/changed by someone else, so it was not cancelled/)
    expect(writes()).toHaveLength(1)
    expect(writes()[0].body).toEqual({ version: 1 })
    expect(rows[0].status).toBe('scheduled')
    expect((await screen.findByRole('alertdialog')).textContent).toMatch(/11:00 AM/)
    await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(writes()).toHaveLength(2)
    expect(writes()[1].body).toEqual({ version: 2 })
    expect(rows[0].status).toBe('cancelled')
  })

  it('does not cancel a completed appointment and says so', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for/ }))
    rows[0].status = 'completed'
    rows[0].version = 2
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/was completed, so it cannot be cancelled/)
    expect(rows[0].status).toBe('completed')
    expect(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }).hasAttribute('disabled')).toBe(true)
  })

  it('works from the calendar details and returns focus to the appointment', async () => {
    await renderAs('scheduler')
    await openCalendar()
    await userEvent.click(screen.getByRole('button', { name: 'Day' }))
    for (let i = 0; i < 9; i++) await userEvent.click(screen.getByRole('button', { name: 'Previous day' }))
    await screen.findByRole('heading', { name: /Monday, June 1, 2026/ })
    await userEvent.click(await screen.findByRole('button', { name: /Pat01 Synthetic/ }))
    const details = await screen.findByRole('dialog')
    await userEvent.click(within(details).getByRole('button', { name: 'Cancel appointment' }))
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Keep appointment' }))
    expect(writes()).toHaveLength(0)
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /Pat01 Synthetic/ }))
  })
})

/* ------------------------------------------------------------------ */
/* Unknown outcomes                                                    */
/* ------------------------------------------------------------------ */

describe('API appointments — unknown outcomes', () => {
  async function reachConfirm() {
    await renderAs('scheduler')
    await fillBooking()
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    return screen.findByRole('button', { name: 'Confirm booking' })
  }

  it('says the outcome is unknown after a network failure, never retries, and blocks submit until refreshed', async () => {
    const confirm = await reachConfirm()
    override = (method) => (method === 'POST' ? Promise.reject(new TypeError('Failed to fetch')) : undefined)
    await userEvent.click(confirm)
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toMatch(/We couldn’t confirm whether this change was saved/)
    expect(writes()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Confirm booking' }).hasAttribute('disabled')).toBe(true)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(writes()).toHaveLength(1)
    override = null
    const before = lists().length
    await userEvent.click(screen.getByRole('button', { name: 'Refresh schedule' }))
    await waitFor(() => expect(lists().length).toBeGreaterThan(before))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Confirm booking' }).hasAttribute('disabled')).toBe(false))
    expect(writes()).toHaveLength(1)
  })

  it('treats a 500 after send the same way, shows no backend text and can start over', async () => {
    const confirm = await reachConfirm()
    override = (method) => (method === 'POST' ? json({ detail: 'secret internals' }, 500) : undefined)
    await userEvent.click(confirm)
    expect((await screen.findByRole('alert')).textContent).toMatch(/We couldn’t confirm whether this change was saved/)
    expect(document.body.textContent).not.toMatch(/secret internals/)
    expect(writes()).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Start over' }))
    expect(await screen.findByRole('button', { name: 'Review booking' })).toBeTruthy()
    expect(field('Reason')).toHaveProperty('value', 'Synthetic follow-up')
    expect(writes()).toHaveLength(1)
  })

  it('checks a reschedule against the server and closes when the change turns out to be saved', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    setValue('Start', '2026-06-01T11:00')
    setValue('End', '2026-06-01T11:30')
    await userEvent.click(await screen.findByRole('button', { name: 'Review change' }))
    override = (method) => {
      if (method !== 'PUT') return undefined
      // The server applied the change, but the answer never arrived.
      rows[0].starts_at = '2026-06-01T15:00:00.000Z'
      rows[0].ends_at = '2026-06-01T15:30:00.000Z'
      return Promise.reject(new TypeError('Failed to fetch'))
    }
    await userEvent.click(await screen.findByRole('button', { name: 'Confirm new time' }))
    await screen.findByText(/We couldn’t confirm whether this change was saved/)
    override = null
    await userEvent.click(screen.getByRole('button', { name: 'Check the appointment' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('The change was saved.')).toBeTruthy()
    expect(writes()).toHaveLength(1)
  })

  it('checks an unknown cancel outcome without sending a second PATCH', async () => {
    await renderAs('scheduler')
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for/ }))
    override = (method) => (method === 'PATCH' ? json({ detail: 'x' }, 502) : undefined)
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel appointment' }))
    expect((await screen.findByRole('alert')).textContent).toMatch(/We couldn’t confirm whether this change was saved/)
    override = null
    await userEvent.click(screen.getByRole('button', { name: 'Check the appointment' }))
    expect(await screen.findByText(/still scheduled/i)).toBeTruthy()
    expect(writes()).toHaveLength(1)
  })
})

/* ------------------------------------------------------------------ */
/* Authorization and sessions                                          */
/* ------------------------------------------------------------------ */

describe('API appointments — permissions and sessions', () => {
  it.each(['viewer', 'unknown-role'])('shows access denied to %s and sends no request', async (nextRole) => {
    await signInAndRender(nextRole)
    expect(await screen.findByRole('heading', { name: /don’t have access to appointments/i })).toBeTruthy()
    expect(requests).toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Book appointment' })).toBeNull()
  })

  it('gives clinicians the schedule read-only, with one line saying why', async () => {
    await renderAs('clinician')
    expect(screen.queryByRole('button', { name: 'Book appointment' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Reschedule appointment for|Cancel appointment for/ })).toBeNull()
    expect(
      screen.getByText(/You can view the schedule\. Booking, rescheduling and cancelling need a scheduler or administrator account/),
    ).toBeTruthy()
  })

  it.each(['admin', 'scheduler'])('gives %s the booking controls', async (nextRole) => {
    await renderAs(nextRole)
    expect(screen.getByRole('button', { name: 'Book appointment' })).toBeTruthy()
    expect(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ })).toBeTruthy()
    expect(screen.queryByText(/You can view the schedule/)).toBeNull()
  })

  it('shows access denied when the server answers 403', async () => {
    override = () => json({ detail: 'Forbidden' }, 403)
    await signInAndRender('scheduler')
    expect(await screen.findByRole('heading', { name: /don’t have access to appointments/i })).toBeTruthy()
  })

  it('ends the session on 401', async () => {
    override = () => json({ detail: 'Unauthorized' }, 401)
    await signInAndRender('scheduler')
    await waitFor(() => expect(getAuthState().session).toBeNull())
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Appointments' })).toBeNull())
  })

  it('closes dialogs on sign-out, sends nothing afterwards and starts a new session clean', async () => {
    await renderAs('scheduler')
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'scheduled')
    await waitFor(() => expect(listQueries().at(-1)).toMatchObject({ status: 'scheduled' }))
    await userEvent.click(screen.getByRole('button', { name: 'Book appointment' }))
    await screen.findByRole('dialog', { name: 'Book appointment' })
    const count = requests.length
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(requests.length).toBe(count)
    token = 'synthetic-token-2'
    await act(async () => {
      await signIn('synthetic', 'synthetic-password')
    })
    await screen.findByRole('region', { name: 'Appointments' })
    expect(screen.getByLabelText('Status')).toHaveProperty('value', 'all')
    expect(listQueries().at(-1)).toEqual({ include_details: 'true', limit: '25', offset: '0' })
  })

  it('drops an in-flight result from a session that ended', async () => {
    const slow = deferred()
    override = (method, url) => (method === 'GET' && /\/appointments$/.test(url.pathname) ? slow.promise : undefined)
    await signInAndRender('scheduler')
    await waitFor(() => expect(lists()).toHaveLength(1))
    act(() => signOut())
    await act(async () => slow.resolve(json(rows.slice(0, 5).map(details), 200, { 'X-Total-Count': '5' })))
    expect(screen.queryByRole('region', { name: 'Appointments' })).toBeNull()
    expect(document.body.textContent).not.toMatch(/Pat01/)
  })
})

/* ------------------------------------------------------------------ */
/* Accessibility                                                       */
/* ------------------------------------------------------------------ */

describe('API appointments — accessibility', () => {
  // jsdom has no layout or colours: the contrast rule is checked in the browser instead.
  const violations = async (element: Element) =>
    (await axe(element, { rules: { region: { enabled: false }, 'color-contrast': { enabled: false } } })).violations.map((v) => v.id)

  it('keeps focus inside the booking dialog when it moves to the confirmation step and back', async () => {
    await renderAs('scheduler')
    await fillBooking()
    await userEvent.click(screen.getByRole('button', { name: 'Review booking' }))
    await screen.findByText(/Book Pat01 Synthetic with Prov Alpha on/)
    const dialog = screen.getByRole('dialog', { name: 'Book appointment' })
    expect(document.activeElement).not.toBe(document.body)
    expect(dialog.contains(document.activeElement)).toBe(true)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Back' }))
    await within(dialog).findByRole('button', { name: 'Review booking' })
    expect(document.activeElement).not.toBe(document.body)
    expect(dialog.contains(document.activeElement)).toBe(true)
  })

  it('has no axe violations in the list, the dialogs and the calendar', async () => {
    const { container } = await renderAs('scheduler')
    expect(await violations(container)).toEqual([])
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Cancel appointment for/ }))
    const confirm = await screen.findByRole('alertdialog')
    expect(await violations(confirm)).toEqual([])
    await userEvent.click(within(confirm).getByRole('button', { name: 'Keep appointment' }))
    await userEvent.click(within(bodyRows()[0]).getByRole('button', { name: /Reschedule appointment for/ }))
    const reschedule = await screen.findByRole('dialog', { name: 'Reschedule appointment' })
    expect(await violations(reschedule)).toEqual([])
    await userEvent.click(within(reschedule).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Book appointment' }))
    const booking = await screen.findByRole('dialog', { name: 'Book appointment' })
    expect(await violations(booking)).toEqual([])
    await userEvent.click(within(booking).getByRole('button', { name: 'Cancel' }))
    await openCalendar()
    await waitFor(() => expect(calendarQueries().length).toBeGreaterThan(0))
    expect(await violations(container)).toEqual([])
  })
})
