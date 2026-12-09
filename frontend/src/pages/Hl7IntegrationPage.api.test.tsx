// @vitest-environment jsdom
/**
 * API-mode HL7 Integration page against a synthetic in-memory backend (no network, no real data):
 * admin-only message-processing metadata, server filters and paging with no total, hostile
 * responses, sessions and failures.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { signIn, signOut } from '../services/auth'
import { Hl7IntegrationPage } from './Hl7IntegrationPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
  API_BASE_URL: 'http://api.test',
}))

/* ------------------------------------------------------------------ */
/* Synthetic backend                                                   */
/* ------------------------------------------------------------------ */

interface Row {
  id: number
  sending_application: string
  sending_facility: string
  message_type: string
  status: string
  received_at: string
  [extra: string]: unknown
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

/** Newest first, as the backend orders them: id 60 is the most recent. */
function makeRows(count: number): Row[] {
  return Array.from({ length: count }, (_, index) => {
    const id = count - index
    return {
      id,
      sending_application: id % 2 ? 'SYNTH_APP' : 'OTHER_APP',
      sending_facility: id % 3 ? 'SYNTH_FACILITY' : 'OTHER_FACILITY',
      message_type: id % 2 ? 'ADT^A04' : 'ADT^A08',
      status: 'processed',
      received_at: new Date(Date.UTC(2026, 2, 4, 12, 0, 0) - index * 3_600_000).toISOString(),
    }
  })
}

type Reply = Response | Promise<Response>
let role: string
let token: string
let rows: Row[]
let requests: Array<{ method: string; url: URL; auth: string | null }>
let aborted: URL[]
let override: ((method: string, url: URL) => Reply | undefined) | null

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

function backend(method: string, url: URL): Reply {
  const custom = override?.(method, url)
  if (custom) return custom
  if (method !== 'GET' || url.pathname !== '/hl7/messages') return json({ detail: 'Not Found' }, 404)
  const q = url.searchParams
  const limit = Number(q.get('limit') ?? 50)
  const offset = Number(q.get('offset') ?? 0)
  const from = q.get('received_from')
  const to = q.get('received_to')
  const matches = rows.filter(
    (row) =>
      (q.get('sending_application') === null || row.sending_application === q.get('sending_application')) &&
      (q.get('sending_facility') === null || row.sending_facility === q.get('sending_facility')) &&
      (q.get('message_type') === null || row.message_type === q.get('message_type')) &&
      (from === null || Date.parse(row.received_at) >= Date.parse(from)) &&
      (to === null || Date.parse(row.received_at) <= Date.parse(to)),
  )
  return json({ limit, offset, items: matches.slice(offset, offset + limit) })
}

beforeEach(() => {
  role = 'admin'
  token = 'synthetic-token-1'
  rows = makeRows(60)
  requests = []
  aborted = []
  override = null
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/auth/login')) {
        return Promise.resolve(json({ access_token: token, token_type: 'bearer', expires_in: 1800 }))
      }
      if (url.pathname.endsWith('/auth/me')) return Promise.resolve(json({ id: 1, username: 'synthetic', role }))
      const method = init.method ?? 'GET'
      requests.push({ method, url, auth: new Headers(init.headers).get('Authorization') })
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
})

async function signInAndRender(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  return render(
    <PageHeader title="HL7 Integration">
      <Hl7IntegrationPage />
    </PageHeader>,
  )
}
async function renderAdmin() {
  const view = await signInAndRender('admin')
  await screen.findByRole('table', { name: 'HL7 message activity' })
  return view
}

const listed = () => requests.filter((r) => r.url.pathname === '/hl7/messages').map((r) => Object.fromEntries(r.url.searchParams))
const table = () => screen.getByRole('table', { name: 'HL7 message activity' })
const bodyRows = () => within(table()).getAllByRole('row').slice(1)
const ids = () => bodyRows().map((row) => within(row).getAllByRole('cell').at(-1)?.textContent)
const status = () => screen.getByTestId('hl7-result-status').textContent
const stepper = () => screen.getByRole('navigation', { name: 'messages pages' })
const next = () => within(stepper()).getByRole('button', { name: /Next/ })
const previous = () => within(stepper()).getByRole('button', { name: /Previous/ })
const form = () => screen.getByRole('search', { name: 'Filter HL7 messages' })
const setLocal = (label: string, value: string) => fireEvent.change(within(form()).getByLabelText(label), { target: { value } })
const apply = () => userEvent.click(within(form()).getByRole('button', { name: 'Apply filters' }))

/* ------------------------------------------------------------------ */
/* Activity list                                                       */
/* ------------------------------------------------------------------ */

describe('API HL7 activity: list', () => {
  it('loads the newest 25 messages with the signed-in token, and states no total', async () => {
    await renderAdmin()
    expect(listed()).toEqual([{ limit: '25', offset: '0' }])
    expect(requests.every((r) => r.auth === 'Bearer synthetic-token-1' && r.method === 'GET')).toBe(true)
    expect(ids()).toHaveLength(25)
    expect(ids()[0]).toBe('60')
    expect(ids()[24]).toBe('36')
    expect(status()).toBe('Showing 1–25, newest first')
    expect(screen.getByTestId('hl7-result-status').getAttribute('role')).toBe('status')
    expect(document.body.textContent).not.toMatch(/\bof 60\b|\b60 messages\b|total/i)
  })

  it('shows the columns the endpoint provides, and nothing else', async () => {
    await renderAdmin()
    expect(within(table()).getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Received',
      'Message type',
      'Status',
      'Sending application',
      'Sending facility',
      'ID',
    ])
    const first = within(bodyRows()[0]).getAllByRole('cell')
    expect(first[1].textContent).toBe('ADT^A08 · Update patient')
    expect(first[2].textContent).toBe('processed')
    expect(first[3].textContent).toBe('OTHER_APP')
    expect(first[4].textContent).toBe('OTHER_FACILITY')
    expect(within(bodyRows()[1]).getAllByRole('cell')[1].textContent).toBe('ADT^A04 · Register patient')
  })

  it('shows times in the local zone, naming the zone once', async () => {
    await renderAdmin()
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
    expect(screen.getAllByText(new RegExp(`Times are shown in ${zone.replace('/', '\\/')}`))).toHaveLength(1)
    const expected = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'medium' }).format(new Date(rows[0].received_at))
    const cell = within(bodyRows()[0]).getAllByRole('cell')[0]
    expect(cell.textContent).toBe(expected)
    expect(within(cell).getByText(expected).getAttribute('datetime')).toBe(rows[0].received_at)
  })

  it('shows unknown message types and statuses verbatim, without inventing a vocabulary', async () => {
    rows[0].message_type = 'ADT^A99'
    rows[0].status = 'quarantined-by-rule-7'
    rows[1].status = 'processed'
    await renderAdmin()
    const [first, second] = bodyRows().map((row) => within(row).getAllByRole('cell'))
    expect(first[1].textContent).toBe('ADT^A99')
    expect(first[2].textContent).toBe('quarantined-by-rule-7')
    expect(second[2].textContent).toBe('processed')
  })

  it('never renders payload or patient fields a hostile response adds', async () => {
    rows[0] = {
      ...rows[0],
      payload: 'MSH|^~\\&|LEAKED_PAYLOAD',
      raw_message: 'PID|1||LEAKED-MRN',
      patient_name: 'Leaky McPatient',
      patient: { first_name: 'Leaky' },
      details: 'LEAKED_DETAILS',
    }
    await renderAdmin()
    expect(document.body.textContent).not.toMatch(/LEAKED|Leaky/)
  })

  it('renders text from the server as text, not markup', async () => {
    rows[0].sending_application = '<img src=x onerror=alert(1)>'
    await renderAdmin()
    expect(within(bodyRows()[0]).getByText('<img src=x onerror=alert(1)>')).toBeTruthy()
    expect(document.querySelector('img[src="x"]')).toBeNull()
  })

  it('says so when no message has been recorded', async () => {
    rows = []
    await signInAndRender('admin')
    expect(await screen.findByText('No HL7 messages have been recorded yet')).toBeTruthy()
    expect(status()).toBe('No messages recorded yet.')
    expect(screen.queryByRole('navigation', { name: 'messages pages' })).toBeNull()
  })

  it('has no way to submit a message', async () => {
    await renderAdmin()
    expect(document.querySelector('textarea')).toBeNull()
    expect(screen.queryByRole('button', { name: /^(Send|Submit|Post|Upload|Import|Add|Create|New|Delete|Remove|Reprocess|Retry message)\b/i })).toBeNull()
    expect(requests.every((r) => r.method === 'GET' && r.url.pathname === '/hl7/messages')).toBe(true)
  })
})

/* ------------------------------------------------------------------ */
/* Paging                                                              */
/* ------------------------------------------------------------------ */

describe('API HL7 activity: paging', () => {
  it('steps by 25 and stops when a short page proves the end', async () => {
    await renderAdmin()
    expect(previous().getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first'))
    expect(ids()[0]).toBe('35')
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('Showing 51–60, newest first'))
    expect(ids()).toHaveLength(10)
    expect(next().getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(previous())
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first'))
    expect(listed().map((q) => q.offset)).toEqual(['0', '25', '50', '25'])
    expect(listed().every((q) => q.limit === '25')).toBe(true)
  })

  it('stays on the current page, and says so, when the next page is empty', async () => {
    rows = makeRows(50)
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first'))
    expect(ids()[0]).toBe('25')
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first. No further messages.'))
    expect(listed().at(-1)).toEqual({ limit: '25', offset: '50' })
    expect(ids()).toHaveLength(25)
    expect(ids()[0]).toBe('25')
    expect(next().getAttribute('aria-disabled')).toBe('true')
    // A refresh asks again, so a message that arrived meanwhile can be reached.
    rows = [...makeRows(5).map((row) => ({ ...row, id: row.id + 100 })), ...rows]
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first'))
    expect(next().getAttribute('aria-disabled')).toBeNull()
  })

  it('rejects an envelope that echoes a different page than the one requested', async () => {
    override = (_method, url) => json({ limit: 25, offset: Number(url.searchParams.get('offset')) + 25, items: [] })
    await signInAndRender('admin')
    expect((await screen.findByRole('alert')).textContent).toContain('unexpected format')
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('rejects an envelope that echoes another limit', async () => {
    override = () => json({ limit: 50, offset: 0, items: rows.slice(0, 25) })
    await signInAndRender('admin')
    expect((await screen.findByRole('alert')).textContent).toContain('unexpected format')
  })

  it('rejects a page larger than requested and a malformed row', async () => {
    override = () => json({ limit: 25, offset: 0, items: rows.slice(0, 30) })
    await signInAndRender('admin')
    expect(await screen.findByRole('alert')).toBeTruthy()
    cleanup()
    signOut()
    override = () => json({ limit: 25, offset: 0, items: [{ id: 'x' }] })
    await signInAndRender('admin')
    expect(await screen.findByRole('alert')).toBeTruthy()
  })
})

/* ------------------------------------------------------------------ */
/* Filters                                                             */
/* ------------------------------------------------------------------ */

describe('API HL7 activity: filters', () => {
  it('sends the filters exactly as entered, only when applied, and returns to the first page', async () => {
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(status()).toMatch(/^Showing 26/))
    const user = userEvent.setup()
    await user.selectOptions(within(form()).getByLabelText('Message type'), 'ADT^A04')
    await user.type(within(form()).getByLabelText('Sending application'), '  SYNTH_APP ')
    await user.type(within(form()).getByLabelText('Sending facility'), 'SYNTH_FACILITY')
    setLocal('Received from', '2026-03-03T00:00')
    setLocal('Received to', '2026-03-04T23:30')
    // Nothing is sent while typing.
    expect(listed()).toHaveLength(2)
    await apply()
    await waitFor(() => expect(listed().at(-1)).toMatchObject({ offset: '0' }))
    expect(listed().at(-1)).toEqual({
      limit: '25',
      offset: '0',
      message_type: 'ADT^A04',
      sending_application: 'SYNTH_APP',
      sending_facility: 'SYNTH_FACILITY',
      received_from: new Date('2026-03-03T00:00').toISOString(),
      received_to: new Date('2026-03-04T23:30').toISOString(),
    })
    await waitFor(() => expect(status()).toMatch(/^Showing 1–/))
    for (const row of bodyRows()) {
      expect(within(row).getAllByRole('cell')[1].textContent).toBe('ADT^A04 · Register patient')
      expect(within(row).getAllByRole('cell')[3].textContent).toBe('SYNTH_APP')
    }
  })

  it('applies with Enter, and omits empty fields', async () => {
    await renderAdmin()
    const user = userEvent.setup()
    await user.type(within(form()).getByLabelText('Sending application'), 'OTHER_APP{Enter}')
    await waitFor(() => expect(listed().at(-1)).toEqual({ limit: '25', offset: '0', sending_application: 'OTHER_APP' }))
  })

  it('pages within the filtered result, keeping the filters', async () => {
    await renderAdmin()
    await userEvent.selectOptions(within(form()).getByLabelText('Message type'), 'ADT^A08')
    await apply()
    await waitFor(() => expect(status()).toBe('Showing 1–25, newest first'))
    expect(listed().at(-1)).toMatchObject({ message_type: 'ADT^A08', offset: '0' })
    // Typing a different filter without applying it does not change what paging asks for.
    await userEvent.type(within(form()).getByLabelText('Sending application'), 'IGNORED')
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('Showing 26–30, newest first'))
    expect(listed().at(-1)).toEqual({ limit: '25', offset: '25', message_type: 'ADT^A08' })
  })

  it('refuses an end that is not after the start, without sending anything', async () => {
    await renderAdmin()
    const before = listed().length
    setLocal('Received from', '2026-03-04T10:00')
    setLocal('Received to', '2026-03-04T10:00')
    await apply()
    const field = within(form()).getByLabelText('Received to')
    expect(field.getAttribute('aria-invalid')).toBe('true')
    expect(screen.getByText('The end must be later than the start.')).toBeTruthy()
    expect(listed()).toHaveLength(before)
    setLocal('Received to', '2026-03-04T11:00')
    await apply()
    await waitFor(() => expect(listed()).toHaveLength(before + 1))
    expect(field.getAttribute('aria-invalid')).toBeNull()
  })

  it('says when the filters match nothing, and clears them to the first page', async () => {
    await renderAdmin()
    const user = userEvent.setup()
    await user.type(within(form()).getByLabelText('Sending application'), 'NOBODY{Enter}')
    expect(await screen.findByText('No messages match these filters')).toBeTruthy()
    expect(status()).toBe('No messages match these filters.')
    await user.click(within(form()).getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(listed().at(-1)).toEqual({ limit: '25', offset: '0' }))
    await waitFor(() => expect(status()).toBe('Showing 1–25, newest first'))
    expect(within(form()).getByLabelText('Sending application')).toHaveProperty('value', '')
    expect(within(form()).getByLabelText('Message type')).toHaveProperty('value', '')
  })

  it('states that sender fields match exact text', async () => {
    await renderAdmin()
    expect(within(form()).getByLabelText('Sending application').getAttribute('aria-describedby')).toBeTruthy()
    expect(within(form()).getAllByText(/Exact text/)).toHaveLength(2)
  })

  it('offers only the message types the backend accepts', async () => {
    await renderAdmin()
    const select = within(form()).getByLabelText('Message type') as HTMLSelectElement
    expect([...select.options].map((option) => option.value)).toEqual(['', 'ADT^A04', 'ADT^A08'])
  })
})

/* ------------------------------------------------------------------ */
/* Concurrency                                                         */
/* ------------------------------------------------------------------ */

describe('API HL7 activity: stale responses', () => {
  it('ignores an earlier filter result that answers after a later one', async () => {
    await renderAdmin()
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('sending_application') === 'SYNTH_APP' ? slow.promise : undefined)
    const user = userEvent.setup()
    await user.type(within(form()).getByLabelText('Sending application'), 'SYNTH_APP{Enter}')
    await waitFor(() => expect(listed().at(-1)).toMatchObject({ sending_application: 'SYNTH_APP' }))
    await user.clear(within(form()).getByLabelText('Sending application'))
    await user.type(within(form()).getByLabelText('Sending application'), 'OTHER_APP{Enter}')
    await waitFor(() => expect(within(bodyRows()[0]).getAllByRole('cell')[3].textContent).toBe('OTHER_APP'))
    expect(aborted.some((url) => url.searchParams.get('sending_application') === 'SYNTH_APP')).toBe(true)
    await act(async () => slow.resolve(json({ limit: 25, offset: 0, items: rows.slice(1, 3) })))
    expect(within(bodyRows()[0]).getAllByRole('cell')[3].textContent).toBe('OTHER_APP')
  })

  it('keeps the rows visible, marked busy, while a page loads', async () => {
    await renderAdmin()
    const slow = deferred()
    override = () => slow.promise
    await userEvent.click(next())
    expect(table().closest('[aria-busy="true"]')).toBeTruthy()
    expect(bodyRows()).toHaveLength(25)
    await act(async () => slow.resolve(json({ limit: 25, offset: 25, items: rows.slice(25, 50) })))
    await waitFor(() => expect(status()).toBe('Showing 26–50, newest first'))
    expect(table().closest('[aria-busy="true"]')).toBeNull()
  })

  it('refreshes the current page on request', async () => {
    await renderAdmin()
    await userEvent.click(next())
    await waitFor(() => expect(status()).toMatch(/^Showing 26/))
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(listed().at(-1)).toEqual({ limit: '25', offset: '25' }))
  })
})

/* ------------------------------------------------------------------ */
/* Failures                                                            */
/* ------------------------------------------------------------------ */

describe('API HL7 activity: failures', () => {
  it('shows a safe message for a server error, with retry', async () => {
    let failing = true
    override = () => (failing ? json({ detail: 'psycopg exploded at hl7_messages_pkey' }, 500) : undefined)
    await signInAndRender('admin')
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('HTTP 500')
    expect(alert.textContent).not.toMatch(/psycopg|hl7_messages_pkey/)
    expect(screen.queryByRole('table', { name: 'HL7 message activity' })).toBeNull()
    failing = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await screen.findByRole('table', { name: 'HL7 message activity' })
  })

  it('shows a fixed message for a rejected filter (422), not the server text', async () => {
    await renderAdmin()
    override = () => json({ detail: 'internal: bad value at row 9' }, 422)
    await userEvent.type(within(form()).getByLabelText('Sending application'), 'X{Enter}')
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('The request was not valid.')
    expect(alert.textContent).not.toMatch(/internal|row 9/)
  })

  it('shows the access-denied state when the server refuses the role', async () => {
    override = () => json({ detail: 'Forbidden' }, 403)
    await signInAndRender('admin')
    expect(await screen.findByText(/don’t have access to HL7 message activity/)).toBeTruthy()
    expect(screen.queryByRole('table', { name: 'HL7 message activity' })).toBeNull()
  })

  it('ends the session on a rejected token and shows no messages', async () => {
    override = () => json({ detail: 'Not authenticated' }, 401)
    await signInAndRender('admin')
    await waitFor(() => expect(screen.queryByRole('search')).toBeNull())
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('treats a network failure as an error, not as an empty log', async () => {
    override = () => Promise.reject(new TypeError('Failed to fetch'))
    await signInAndRender('admin')
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.queryByText(/No HL7 messages/)).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Permissions, sessions, labelling                                    */
/* ------------------------------------------------------------------ */

describe('API HL7 page: permissions and sessions', () => {
  it.each(['clinician', 'scheduler', 'viewer', 'auditor'])('denies %s without sending any request', async (r) => {
    await signInAndRender(r)
    expect(await screen.findByText(/don’t have access to HL7 Integration/)).toBeTruthy()
    expect(requests).toEqual([])
    expect(screen.queryByRole('search')).toBeNull()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('starts afresh for a new session and ignores the previous session’s late response', async () => {
    await renderAdmin()
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('sending_application') === 'OTHER_APP' ? slow.promise : undefined)
    await userEvent.type(within(form()).getByLabelText('Sending application'), 'OTHER_APP{Enter}')
    await waitFor(() => expect(listed().at(-1)).toMatchObject({ sending_application: 'OTHER_APP' }))
    override = null
    token = 'synthetic-token-2'
    await act(async () => {
      await signIn('synthetic-other', 'synthetic-password')
    })
    await screen.findByRole('table', { name: 'HL7 message activity' })
    expect(within(form()).getByLabelText('Sending application')).toHaveProperty('value', '')
    await act(async () => slow.resolve(json({ limit: 25, offset: 0, items: [{ ...rows[0], sending_facility: 'LATE_FACILITY' }] })))
    expect(document.body.textContent).not.toContain('LATE_FACILITY')
  })

  it('removes the messages when the user signs out', async () => {
    await renderAdmin()
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull())
  })

  it('labels the static pipeline and sample as examples, apart from the live activity', async () => {
    await renderAdmin()
    const examples = screen.getByRole('region', { name: 'Educational example (not live data)' })
    expect(within(examples).getByRole('heading', { name: 'Processing pipeline' })).toBeTruthy()
    expect(within(examples).getByText(/Synthetic example for illustration/)).toBeTruthy()
    expect(examples.contains(table())).toBe(false)
    expect(screen.queryByText('No message log in demo mode')).toBeNull()
    expect(screen.queryByText(/Demo mode — no messages are loaded/)).toBeNull()
  })

  it('can be used from the keyboard alone', async () => {
    await renderAdmin()
    const user = userEvent.setup()
    const application = within(form()).getByLabelText('Sending application')
    for (let presses = 0; presses < 12 && document.activeElement !== application; presses += 1) await user.tab()
    expect(document.activeElement).toBe(application)
    await user.keyboard('SYNTH_APP{Enter}')
    await waitFor(() => expect(listed().at(-1)).toMatchObject({ sending_application: 'SYNTH_APP' }))
    const nextButton = next()
    for (let presses = 0; presses < 30 && document.activeElement !== nextButton; presses += 1) await user.tab()
    expect(document.activeElement).toBe(nextButton)
    await user.keyboard('{Enter}')
    await waitFor(() => expect(listed().at(-1)).toMatchObject({ sending_application: 'SYNTH_APP', offset: '25' }))
  })

  it('has no automatically detectable accessibility violations', async () => {
    const { container } = await renderAdmin()
    expect((await axe(container, { rules: { 'color-contrast': { enabled: false } } })).violations).toEqual([])
  })
})
