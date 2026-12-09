// @vitest-environment jsdom
/**
 * API-mode patient management against a synthetic in-memory backend (no network, no real data):
 * server search and paging, stale responses, the profile drawer, registration, editing and
 * permission-aware actions.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { signIn, signOut } from '../services/auth'
import { installDialogStub, pressEscapeIn } from '../test/dialogStub'
import { PatientsPage } from './PatientsPage'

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
  date_of_birth: string
  gender: string
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

const SURNAMES = ['Synthetic', 'Sample', 'Testcase', 'Fixture', 'Mockwell']
function makeRows(count: number): Row[] {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    first_name: `Given${String(i + 1).padStart(2, '0')}`,
    last_name: SURNAMES[i % SURNAMES.length],
    date_of_birth: `19${String(50 + (i % 40)).padStart(2, '0')}-0${(i % 9) + 1}-1${i % 9}`,
    gender: ['female', 'male', 'other', 'unknown'][i % 4],
  }))
}

type Reply = Response | Promise<Response>
let role: string
let rows: Row[]
let requests: Array<{ method: string; url: URL; body: unknown }>
let aborted: URL[]
let override: ((method: string, url: URL) => Reply | undefined) | null

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

function backend(method: string, url: URL, body: unknown): Reply {
  const path = url.pathname.replace(/^.*?(?=\/patients)/, '')
  const custom = override?.(method, url)
  if (custom) return custom
  const one = /^\/patients\/(\d+)$/.exec(path)
  if (method === 'GET' && path === '/patients') {
    const q = url.searchParams
    const prefix = (value: string, p: string | null) => p === null || value.toLowerCase().startsWith(p.toLowerCase())
    const matches = rows.filter(
      (r) => prefix(r.last_name, q.get('family')) && prefix(r.first_name, q.get('given')) && (q.get('identifier') === null || false),
    )
    const limit = Number(q.get('limit') ?? 25)
    const offset = Number(q.get('offset') ?? 0)
    return json(matches.slice(offset, offset + limit), 200, { 'X-Total-Count': String(matches.length) })
  }
  if (one) {
    const row = rows.find((r) => r.id === Number(one[1]))
    if (!row) return json({ detail: 'Patient not found' }, 404)
    if (method === 'GET') return json(row)
    if (method === 'PUT') {
      Object.assign(row, body)
      return json(row)
    }
  }
  if (method === 'POST' && path === '/patients') {
    const created = { id: rows.length + 1, ...(body as Omit<Row, 'id'>) }
    rows.push(created)
    return json(created, 201)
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
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/auth/login')) {
        return Promise.resolve(json({ access_token: 'synthetic-token', token_type: 'bearer', expires_in: 1800 }))
      }
      if (url.pathname.endsWith('/auth/me')) return Promise.resolve(json({ id: 1, username: 'synthetic', role }))
      const method = init.method ?? 'GET'
      const body = typeof init.body === 'string' ? (JSON.parse(init.body) as unknown) : null
      requests.push({ method, url, body })
      const reply = backend(method, url, body)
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

async function renderAs(nextRole: string) {
  role = nextRole
  await signIn('synthetic', 'synthetic-password')
  render(
    <PageHeader title="Patients">
      <PatientsPage />
    </PageHeader>,
  )
  await screen.findByRole('table')
}

const lists = () => requests.filter((r) => r.method === 'GET' && /\/patients$/.test(r.url.pathname)).map((r) => r.url.search)
const writes = () => requests.filter((r) => r.method !== 'GET')
const bodyRows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1)
const status = () => screen.getByTestId('patient-result-status').textContent

/* ------------------------------------------------------------------ */
/* Directory                                                           */
/* ------------------------------------------------------------------ */

describe('API patients — directory', () => {
  it('loads the first server page and shows the server total', async () => {
    await renderAs('clinician')
    expect(lists()).toEqual(['?limit=25&offset=0'])
    expect(bodyRows()).toHaveLength(25)
    expect(status()).toBe('Showing 1–25 of 60 patients')
    expect(screen.getByTestId('patient-result-status').getAttribute('role')).toBe('status')
    // Never the unpaged complete directory.
    expect(requests.every((r) => r.url.search !== '')).toBe(true)
  })

  it('pages on the server and stops at the boundaries', async () => {
    await renderAs('clinician')
    const nav = screen.getByRole('navigation', { name: 'patients pages' })
    await userEvent.click(within(nav).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toBe('Showing 26–50 of 60 patients'))
    await userEvent.click(within(nav).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toBe('Showing 51–60 of 60 patients'))
    await userEvent.click(within(nav).getByRole('button', { name: /Next/ }))
    expect(lists()).toEqual(['?limit=25&offset=0', '?limit=25&offset=25', '?limit=25&offset=50'])
  })

  it('searches on the server by last and first name prefix, from the first page', async () => {
    await renderAs('clinician')
    await userEvent.click(within(screen.getByRole('navigation', { name: 'patients pages' })).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 26/))
    await userEvent.type(screen.getByLabelText('Last name'), 'Syn')
    await userEvent.type(screen.getByLabelText('First name'), 'given0')
    await waitFor(() => expect(lists().at(-1)).toBe('?family=Syn&given=given0&limit=25&offset=0'))
    await waitFor(() => expect(status()).toBe('Showing 1–2 of 2 patients'))
    // Debounced: no request per keystroke.
    expect(lists().filter((q) => q.includes('family=S&') || q.includes('family=Sy&'))).toEqual([])
  })

  it('searches by exact identifier and explains the match rule', async () => {
    await renderAs('scheduler')
    const field = screen.getByLabelText('Identifier')
    expect(screen.getByText(/exact match/i)).toBeTruthy()
    await userEvent.type(field, 'urn:synthetic|SYN-1{Enter}')
    await waitFor(() => expect(lists().at(-1)).toBe('?identifier=urn%3Asynthetic%7CSYN-1&limit=25&offset=0'))
    expect(await screen.findByText('No patients match this search')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(() => expect(lists().at(-1)).toBe('?limit=25&offset=0'))
  })

  it('counts a single match in the singular', async () => {
    await renderAs('scheduler')
    override = (_method, url) =>
      url.searchParams.get('identifier') ? json(rows.slice(6, 7), 200, { 'X-Total-Count': '1' }) : undefined
    await userEvent.type(screen.getByLabelText('Identifier'), 'urn:synthetic|SYN-7{Enter}')
    await waitFor(() => expect(status()).toBe('Showing 1–1 of 1 patient'))
  })

  it('never lets a superseded search replace the current results', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (_method, url) => (url.searchParams.get('family') === 'Sa' ? slow.promise : undefined)
    await userEvent.type(screen.getByLabelText('Last name'), 'Sa{Enter}')
    await userEvent.clear(screen.getByLabelText('Last name'))
    await userEvent.type(screen.getByLabelText('Last name'), 'Te{Enter}')
    await waitFor(() => expect(status()).toBe('Showing 1–12 of 12 patients'))
    expect(aborted.some((url) => url.searchParams.get('family') === 'Sa')).toBe(true)
    await act(async () => slow.resolve(json(rows.slice(0, 3), 200, { 'X-Total-Count': '3' })))
    expect(status()).toBe('Showing 1–12 of 12 patients')
  })

  it('moves to the last page when the total shrinks below the current page', async () => {
    await renderAs('clinician')
    const nav = () => screen.getByRole('navigation', { name: 'patients pages' })
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await userEvent.click(within(nav()).getByRole('button', { name: /Next/ }))
    await waitFor(() => expect(status()).toMatch(/^Showing 51/))
    rows = rows.slice(0, 40)
    await userEvent.click(screen.getByRole('button', { name: 'Refresh patients' }))
    await waitFor(() => expect(status()).toBe('Showing 26–40 of 40 patients'))
    expect(lists().slice(-2)).toEqual(['?limit=25&offset=50', '?limit=25&offset=25'])
  })

  it('rejects a page without a total instead of inventing one', async () => {
    override = (_method, url) => (/\/patients$/.test(url.pathname) ? json(rows.slice(0, 25)) : undefined)
    role = 'clinician'
    await signIn('synthetic', 'synthetic-password')
    render(
      <PageHeader title="Patients">
        <PatientsPage />
      </PageHeader>,
    )
    expect(await screen.findByText('Unable to load patients')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(document.body.textContent).not.toMatch(/of 25 patients/)
  })

  it('shows a safe error with retry, and no synthetic fallback', async () => {
    let fail = true
    override = (_method, url) => (fail && /\/patients$/.test(url.pathname) ? json({ detail: 'db exploded for Ada' }, 500) : undefined)
    role = 'clinician'
    await signIn('synthetic', 'synthetic-password')
    render(
      <PageHeader title="Patients">
        <PatientsPage />
      </PageHeader>,
    )
    const alert = (await screen.findByText('Unable to load patients')).closest('[role="alert"]') as HTMLElement
    expect(alert.textContent).not.toMatch(/Ada/)
    expect(screen.queryByRole('table')).toBeNull()
    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await screen.findByRole('table')
  })
})

/* ------------------------------------------------------------------ */
/* Permissions                                                         */
/* ------------------------------------------------------------------ */

describe('API patients — permissions', () => {
  it('shows no registration or edit controls to a scheduler', async () => {
    await renderAs('scheduler')
    expect(screen.queryByRole('button', { name: 'Register patient' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Synthetic, Given01' }))
    await screen.findByRole('dialog', { name: 'Given01 Synthetic' })
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull()
    expect(writes()).toEqual([])
  })

  it('makes no patient request for a viewer', async () => {
    role = 'viewer'
    await signIn('synthetic', 'synthetic-password')
    render(
      <PageHeader title="Patients">
        <PatientsPage />
      </PageHeader>,
    )
    expect(await screen.findByText(/don’t have access to patient records/)).toBeTruthy()
    expect(requests).toEqual([])
  })
})

/* ------------------------------------------------------------------ */
/* Profile                                                             */
/* ------------------------------------------------------------------ */

describe('API patients — profile drawer', () => {
  it('loads the current record and shows only fields the backend provides', async () => {
    await renderAs('clinician')
    const opener = screen.getByRole('button', { name: 'Synthetic, Given01' })
    await userEvent.click(opener)
    const drawer = await screen.findByRole('dialog', { name: 'Given01 Synthetic' })
    await within(drawer).findByText('Patient ID')
    expect(requests.at(-1)?.url.pathname).toMatch(/\/patients\/1$/)
    expect(within(drawer).getByText('Female')).toBeTruthy()
    expect(within(drawer).getByText(/name, date of birth and gender/)).toBeTruthy()
    await userEvent.click(within(drawer).getByRole('button', { name: 'Close patient profile' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(opener)
  })

  it('says when the record no longer exists', async () => {
    await renderAs('clinician')
    rows = rows.filter((r) => r.id !== 1)
    await userEvent.click(screen.getByRole('button', { name: 'Synthetic, Given01' }))
    const drawer = await screen.findByRole('dialog')
    expect(await within(drawer).findByText('This patient record no longer exists')).toBeTruthy()
  })
})

/* ------------------------------------------------------------------ */
/* Registration and editing                                            */
/* ------------------------------------------------------------------ */

async function openRegistration() {
  await userEvent.click(screen.getByRole('button', { name: 'Register patient' }))
  return screen.findByRole('dialog', { name: 'Register patient' })
}

async function fill(form: HTMLElement, values: { first?: string; last?: string; dob?: string; gender?: string }) {
  const f = within(form)
  if (values.first !== undefined) {
    await userEvent.clear(f.getByLabelText(/^First name/))
    await userEvent.type(f.getByLabelText(/^First name/), values.first)
  }
  if (values.last !== undefined) {
    await userEvent.clear(f.getByLabelText(/^Last name/))
    await userEvent.type(f.getByLabelText(/^Last name/), values.last)
  }
  if (values.dob !== undefined) {
    await userEvent.clear(f.getByLabelText(/^Date of birth/))
    await userEvent.type(f.getByLabelText(/^Date of birth/), values.dob)
  }
  if (values.gender !== undefined) await userEvent.selectOptions(f.getByLabelText(/^Gender/), values.gender)
}

describe('API patients — registration', () => {
  it('validates before any request and focuses a linked error summary', async () => {
    await renderAs('clinician')
    const form = await openRegistration()
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    const summary = within(form).getByRole('alert')
    expect(document.activeElement).toBe(summary)
    expect(within(summary).getByRole('link', { name: 'Enter the first name' }).getAttribute('href')).toMatch(/^#/)
    expect(within(form).getByLabelText(/^First name/).getAttribute('aria-invalid')).toBe('true')
    expect(within(form).getAllByText('Select a gender')).toHaveLength(2)
    expect(writes()).toEqual([])
  })

  it('registers once, even on a double click, then announces it and refreshes the list', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (method) => (method === 'POST' ? slow.promise : undefined)
    const form = await openRegistration()
    await fill(form, { first: '  Ada ', last: 'Newpatient', dob: '1985-06-15', gender: 'female' })
    const submit = within(form).getByRole('button', { name: 'Register patient' })
    await userEvent.dblClick(submit)
    expect(within(form).getByRole('button', { name: 'Saving…' })).toBeTruthy()
    // Nothing can be changed while the request is in flight.
    for (const label of [/^First name/, /^Last name/, /^Date of birth/, /^Gender/]) {
      expect(within(form).getByLabelText(label)).toHaveProperty('disabled', true)
    }
    expect(writes()).toHaveLength(1)
    expect(writes()[0].body).toEqual({ first_name: 'Ada', last_name: 'Newpatient', date_of_birth: '1985-06-15', gender: 'female' })
    const before = lists().length
    await act(async () =>
      slow.resolve(json({ id: 61, first_name: 'Ada', last_name: 'Newpatient', date_of_birth: '1985-06-15', gender: 'female' }, 201)),
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('Registered Ada Newpatient (patient ID 61).')).toBeTruthy()
    await waitFor(() => expect(lists().length).toBe(before + 1))
  })

  it('shows a recognised server validation message and keeps the form', async () => {
    await renderAs('admin')
    override = (method) =>
      method === 'POST' ? json({ detail: [{ loc: ['body', 'date_of_birth'], msg: 'x', type: 'value_error' }] }, 422) : undefined
    const form = await openRegistration()
    await fill(form, { first: 'Ada', last: 'Newpatient', dob: '1985-06-15', gender: 'other' })
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    expect(await within(form).findByText('Date of birth is not valid.')).toBeTruthy()
    expect(within(form).getByLabelText(/^First name/)).toHaveProperty('value', 'Ada')
  })

  it('never claims an unconfirmed registration failed, and never resends it by itself', async () => {
    await renderAs('admin')
    override = (method) => (method === 'POST' ? Promise.reject(new TypeError('Failed to fetch')) : undefined)
    const form = await openRegistration()
    await fill(form, { first: 'Ada', last: 'Newpatient', dob: '1985-06-15', gender: 'other' })
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    const alert = await within(form).findByText('We couldn’t confirm whether the patient was registered')
    expect(alert.closest('[role=alert]')?.textContent).toMatch(/search the directory for this patient before registering again/)
    expect(within(form).queryByText('The patient was not saved')).toBeNull()
    expect(writes()).toHaveLength(1)
    expect(within(form).getByLabelText(/^First name/)).toHaveProperty('value', 'Ada')
  })

  it('treats a server error after a registration as unconfirmed too', async () => {
    await renderAs('admin')
    override = (method) => (method === 'POST' ? json({ detail: 'Internal Server Error' }, 502) : undefined)
    const form = await openRegistration()
    await fill(form, { first: 'Ada', last: 'Newpatient', dob: '1985-06-15', gender: 'other' })
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    expect(await within(form).findByText('We couldn’t confirm whether the patient was registered')).toBeTruthy()
    expect(within(form).queryByText(/Please try again/)).toBeNull()
    expect(writes()).toHaveLength(1)
  })

  it('asks before discarding entered details', async () => {
    await renderAs('clinician')
    const form = await openRegistration()
    await fill(form, { first: 'Ada' })
    await userEvent.click(within(form).getByRole('button', { name: 'Cancel' }))
    const confirm = await screen.findByRole('alertdialog', { name: 'Discard these details?' })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Keep editing' }))
    expect(within(form).getByLabelText(/^First name/)).toHaveProperty('value', 'Ada')
    await userEvent.click(within(form).getByRole('button', { name: 'Cancel' }))
    await userEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Discard' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toEqual([])
  })
})

describe('API patients — registration (Escape)', () => {
  it('asks before Escape discards entered details, and closes at once when nothing was entered', async () => {
    await renderAs('clinician')
    let form = await openRegistration()
    act(() => pressEscapeIn(form as HTMLDialogElement))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    form = await openRegistration()
    await fill(form, { last: 'Typed' })
    act(() => pressEscapeIn(form as HTMLDialogElement))
    expect(await screen.findByRole('alertdialog', { name: 'Discard these details?' })).toBeTruthy()
    expect(within(form).getByLabelText(/^Last name/)).toHaveProperty('value', 'Typed')
  })
})

describe('API patients — editing', () => {
  it('edits the current record from the profile and refreshes the profile', async () => {
    await renderAs('clinician')
    await userEvent.click(screen.getByRole('button', { name: 'Synthetic, Given01' }))
    const drawer = await screen.findByRole('dialog', { name: 'Given01 Synthetic' })
    await userEvent.click(await within(drawer).findByRole('button', { name: 'Edit patient' }))
    const form = await screen.findByRole('dialog', { name: 'Edit patient' })
    const first = await within(form).findByLabelText(/^First name/)
    expect(first).toHaveProperty('value', 'Given01')
    await fill(form, { first: 'Renamed' })
    await userEvent.click(within(form).getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Saved changes to Renamed Synthetic.')
    expect(writes().map((w) => [w.method, w.url.pathname.replace(/^.*(?=\/patients)/, ''), w.body])).toEqual([
      ['PUT', '/patients/1', { first_name: 'Renamed', last_name: 'Synthetic', date_of_birth: rows[0].date_of_birth, gender: 'female' }],
    ])
    expect(await screen.findByRole('dialog', { name: 'Renamed Synthetic' })).toBeTruthy()
  })

  it('returns focus to the row after editing from the profile and closing it', async () => {
    await renderAs('clinician')
    const opener = screen.getByRole('button', { name: 'Synthetic, Given01' })
    await userEvent.click(opener)
    const drawer = await screen.findByRole('dialog', { name: 'Given01 Synthetic' })
    await userEvent.click(await within(drawer).findByRole('button', { name: 'Edit patient' }))
    const form = await screen.findByRole('dialog', { name: 'Edit patient' })
    await fill(form, { first: 'Refocus' })
    await userEvent.click(within(form).getByRole('button', { name: 'Save changes' }))
    const updated = await screen.findByRole('dialog', { name: 'Refocus Synthetic' })
    await userEvent.click(within(updated).getByRole('button', { name: 'Close patient profile' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Synthetic, Refocus' }))
  })

  it('opens the edit form from the row and reports a record deleted meanwhile', async () => {
    await renderAs('admin')
    await userEvent.click(screen.getByRole('button', { name: 'Edit Given01 Synthetic' }))
    const form = await screen.findByRole('dialog', { name: 'Edit patient' })
    await within(form).findByLabelText(/^First name/)
    rows = rows.filter((r) => r.id !== 1)
    await fill(form, { last: 'Changed' })
    await userEvent.click(within(form).getByRole('button', { name: 'Save changes' }))
    expect(await within(form).findByText(/This patient record no longer exists/)).toBeTruthy()
  })

  it('never claims an unconfirmed edit failed', async () => {
    await renderAs('admin')
    await userEvent.click(screen.getByRole('button', { name: 'Edit Given01 Synthetic' }))
    const form = await screen.findByRole('dialog', { name: 'Edit patient' })
    await within(form).findByLabelText(/^First name/)
    override = (method) => (method === 'PUT' ? Promise.reject(new TypeError('Failed to fetch')) : undefined)
    await fill(form, { last: 'Changed' })
    await userEvent.click(within(form).getByRole('button', { name: 'Save changes' }))
    const alert = await within(form).findByText('We couldn’t confirm whether your changes were saved')
    expect(alert.closest('[role=alert]')?.textContent).toMatch(/reopen the patient to check/)
    expect(within(form).queryByText('The patient was not saved')).toBeNull()
    expect(writes()).toHaveLength(1)
  })

  it('aborts a registration in flight when the session is replaced, and ignores its late response', async () => {
    await renderAs('admin')
    const slow = deferred()
    override = (method) => (method === 'POST' ? slow.promise : undefined)
    const form = await openRegistration()
    await fill(form, { first: 'Ada', last: 'Newpatient', dob: '1985-06-15', gender: 'other' })
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    expect(writes()).toHaveLength(1)
    role = 'scheduler'
    await act(async () => {
      await signIn('synthetic-other', 'synthetic-password')
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(aborted.some((url) => /\/patients$/.test(url.pathname))).toBe(true)
    await act(async () =>
      slow.resolve(json({ id: 61, first_name: 'Ada', last_name: 'Newpatient', date_of_birth: '1985-06-15', gender: 'other' }, 201)),
    )
    await screen.findByRole('table')
    expect(screen.queryByText(/Registered Ada Newpatient/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Register patient' })).toBeNull()
    expect(writes()).toHaveLength(1)
  })

  it('discards an open form when the session ends', async () => {
    await renderAs('clinician')
    await openRegistration()
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(writes()).toEqual([])
  })
})

/* ------------------------------------------------------------------ */
/* Accessibility                                                       */
/* ------------------------------------------------------------------ */

const axeRules = { rules: { region: { enabled: false }, 'color-contrast': { enabled: false } } }

describe('API patients — accessibility', () => {
  it('has no axe violations in the directory', async () => {
    await renderAs('clinician')
    expect((await axe(document.body, axeRules)).violations.map((v) => v.id)).toEqual([])
  })

  it('has no axe violations in the profile drawer', async () => {
    await renderAs('clinician')
    await userEvent.click(screen.getByRole('button', { name: 'Synthetic, Given01' }))
    const drawer = await screen.findByRole('dialog', { name: 'Given01 Synthetic' })
    await within(drawer).findByText('Patient ID')
    expect((await axe(document.body, axeRules)).violations.map((v) => v.id)).toEqual([])
  })

  it('has no axe violations in the registration form, including its error summary', async () => {
    await renderAs('clinician')
    const form = await openRegistration()
    expect((await axe(document.body, axeRules)).violations.map((v) => v.id)).toEqual([])
    await userEvent.click(within(form).getByRole('button', { name: 'Register patient' }))
    within(form).getByRole('alert')
    expect((await axe(document.body, axeRules)).violations.map((v) => v.id)).toEqual([])
  })
})
