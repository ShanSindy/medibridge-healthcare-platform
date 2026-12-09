// @vitest-environment jsdom
/**
 * API-mode FHIR Explorer against a synthetic in-memory FHIR server (no network, no real data):
 * supported searches only, validated paging links, read-only resource views, capability summary,
 * permissions, sessions and failures.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageHeader } from '../components/layout/PageHeader'
import { signIn, signOut } from '../services/auth'
import { installDialogStub, pressEscapeIn } from '../test/dialogStub'
import { FhirExplorerPage } from './FhirExplorerPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
  API_BASE_URL: 'http://api.test',
}))

/* ------------------------------------------------------------------ */
/* Synthetic FHIR server                                               */
/* ------------------------------------------------------------------ */

type Reply = Response | Promise<Response>
type FhirType = 'Patient' | 'Practitioner' | 'PractitionerRole'

const fhirJson = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/fhir+json' } })
const outcome = (diagnostics: string, status: number, code = 'processing') =>
  fhirJson({ resourceType: 'OperationOutcome', issue: [{ severity: 'error', code, diagnostics }] }, status)

const FAMILIES = ['Synthetic', 'Sample', 'Testcase', 'Fixture', 'Mockwell']
const SPECIALTIES = ['Cardiology', 'Dermatology', 'Neurology']

function makePatients(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    resourceType: 'Patient',
    id: String(i + 1),
    name: [{ use: 'official', family: FAMILIES[i % FAMILIES.length], given: [`Given${String(i + 1).padStart(2, '0')}`] }],
    gender: i % 2 ? 'male' : 'female',
    birthDate: '1980-02-03',
    ...(i % 3 === 0 ? { identifier: [{ system: 'urn:example:mrn', value: `MRN-${i + 1}` }] } : {}),
  }))
}
function makePractitioners(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    resourceType: 'Practitioner',
    id: String(i + 1),
    name: [{ use: 'official', family: FAMILIES[i % FAMILIES.length], given: [`Doc${i + 1}`] }],
    ...(i % 2 ? { telecom: [{ system: 'email', value: `doc${i + 1}@example.test` }] } : {}),
  }))
}
function makeRoles(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    resourceType: 'PractitionerRole',
    id: String(i + 1),
    practitioner: { reference: `Practitioner/${i + 1}` },
    specialty: [{ text: SPECIALTIES[i % SPECIALTIES.length] }],
  }))
}

const CAPABILITY = {
  resourceType: 'CapabilityStatement',
  title: 'Synthetic Capability Statement',
  fhirVersion: '4.0.1',
  software: { name: 'Synthetic Server', version: '0.1.0' },
  format: ['application/fhir+json'],
  rest: [
    {
      mode: 'server',
      resource: [
        {
          type: 'Patient',
          interaction: [{ code: 'read' }, { code: 'search-type' }],
          searchParam: [
            { name: 'family', type: 'string' },
            { name: 'given', type: 'string' },
            { name: 'identifier', type: 'token' },
          ],
        },
        { type: 'Practitioner', interaction: [{ code: 'read' }], searchParam: [{ name: 'family', type: 'string' }] },
      ],
    },
  ],
}

let role: string
let token: string
let data: Record<FhirType, Array<Record<string, unknown>>>
let requests: Array<{ method: string; url: URL; auth: string | null }>
let aborted: URL[]
let override: ((method: string, url: URL) => Reply | undefined) | null

function deferred() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => (resolve = done))
  return { promise, resolve }
}

const prefix = (value: unknown, wanted: string | null) =>
  wanted === null || (typeof value === 'string' && value.toLowerCase().startsWith(wanted.toLowerCase()))

function matches(type: FhirType, q: URLSearchParams) {
  return data[type].filter((resource) => {
    const names = (resource.name as Array<{ family: string; given: string[] }> | undefined) ?? []
    const specialty = ((resource.specialty as Array<{ text: string }> | undefined) ?? [])[0]?.text
    const identifiers = (resource.identifier as Array<{ value: string }> | undefined) ?? []
    return (
      prefix(names[0]?.family, q.get('family')) &&
      prefix(names[0]?.given[0], q.get('given')) &&
      prefix(specialty, q.get('specialty')) &&
      (q.get('identifier') === null || identifiers.some((i) => i.value === q.get('identifier')))
    )
  })
}

function fhirBackend(method: string, url: URL): Reply {
  const custom = override?.(method, url)
  if (custom) return custom
  const path = url.pathname.replace(/^\/?/, '/')
  if (method !== 'GET') return fhirJson({ detail: 'Method Not Allowed' }, 405)
  if (path === '/fhir/metadata') return fhirJson(CAPABILITY)
  const read = /^\/fhir\/(Patient|Practitioner|PractitionerRole)\/([^/]+)$/.exec(path)
  if (read) {
    const found = data[read[1] as FhirType].find((resource) => resource.id === read[2])
    return found ? fhirJson(found) : outcome(`${read[1]} not found`, 404, 'not-found')
  }
  const search = /^\/fhir\/(Patient|Practitioner|PractitionerRole)$/.exec(path)
  if (search) {
    const type = search[1] as FhirType
    const q = url.searchParams
    const count = Number(q.get('_count') ?? 10)
    const offset = Number(q.get('_offset') ?? 0)
    const all = matches(type, q)
    const link = (relation: string, at: number) => {
      const next = new URLSearchParams([...q.entries()].filter(([name]) => name !== '_offset'))
      next.set('_offset', String(at))
      return { relation, url: `/fhir/${type}?${next.toString()}` }
    }
    return fhirJson({
      resourceType: 'Bundle',
      type: 'searchset',
      total: all.length,
      link: [
        link('self', offset),
        ...(offset + count < all.length ? [link('next', offset + count)] : []),
        ...(offset > 0 ? [link('previous', Math.max(0, offset - count))] : []),
      ],
      entry: all.slice(offset, offset + count).map((resource) => ({ fullUrl: `urn:uuid:${type}-${resource.id}`, resource })),
    })
  }
  return fhirJson({ detail: 'Not Found' }, 404)
}

let restoreDialog: () => void

beforeEach(() => {
  restoreDialog = installDialogStub()
  role = 'admin'
  token = 'synthetic-token-1'
  data = { Patient: makePatients(25), Practitioner: makePractitioners(12), PractitionerRole: makeRoles(12) }
  requests = []
  aborted = []
  override = null
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname.endsWith('/auth/login')) {
        return Promise.resolve(fhirJson({ access_token: token, token_type: 'bearer', expires_in: 1800 }))
      }
      if (url.pathname.endsWith('/auth/me')) return Promise.resolve(fhirJson({ id: 1, username: 'synthetic', role }))
      const method = init.method ?? 'GET'
      requests.push({ method, url, auth: new Headers(init.headers).get('Authorization') })
      const reply = fhirBackend(method, url)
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
    <PageHeader title="FHIR Explorer">
      <FhirExplorerPage />
    </PageHeader>,
  )
}
async function renderAs(nextRole: string) {
  const view = await signInAndRender(nextRole)
  await screen.findByRole('list', { name: 'FHIR search results' })
  return view
}

const searches = (type: FhirType = 'Patient') =>
  requests.filter((r) => r.url.pathname === `/fhir/${type}`).map((r) => Object.fromEntries(r.url.searchParams))
const rawSearches = (type: FhirType = 'Patient') =>
  requests.filter((r) => r.url.pathname === `/fhir/${type}`).map((r) => r.url.pathname + r.url.search)
const cards = () => within(screen.getByRole('list', { name: 'FHIR search results' })).getAllByRole('listitem')
const titles = () => cards().map((card) => within(card).getByRole('heading').textContent)
const status = () => screen.getByTestId('fhir-result-status').textContent
const pager = () => screen.getByRole('navigation', { name: 'Search result pages' })
const next = () => within(pager()).getByRole('button', { name: /Next/ })
const previous = () => within(pager()).getByRole('button', { name: /Previous/ })
const typeSelect = () => screen.getByLabelText('Resource type') as HTMLSelectElement

/* ------------------------------------------------------------------ */
/* Search                                                              */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: search', () => {
  it('lists the first page of patients, with the Bundle total and the signed-in token', async () => {
    await renderAs('clinician')
    expect(searches()).toEqual([{ _count: '10' }])
    expect(requests.every((r) => r.auth === 'Bearer synthetic-token-1')).toBe(true)
    expect(cards()).toHaveLength(10)
    expect(status()).toBe('25 matches, 10 on this page')
    expect(screen.getByTestId('fhir-result-status').getAttribute('role')).toBe('status')
    expect(titles()[0]).toBe('Given01 Synthetic')
  })

  it('summarises only the fields that are present', async () => {
    await renderAs('clinician')
    const [first, second] = cards()
    expect(within(first).getByText('female')).toBeTruthy()
    expect(within(first).getByText('Feb 3, 1980')).toBeTruthy()
    expect(within(first).getByText('MRN-1 (urn:example:mrn)')).toBeTruthy()
    expect(within(second).queryByText(/MRN/)).toBeNull()
    expect(within(second).queryByText('Identifier')).toBeNull()
    expect(document.body.textContent).not.toMatch(/undefined|null/)
  })

  it('sends only the parameters each resource type supports, with _count=10', async () => {
    await renderAs('admin')
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Family name'), 'Syn')
    await user.type(screen.getByLabelText('Given name'), 'Giv')
    await user.type(screen.getByLabelText('Identifier'), 'MRN-1')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() => expect(searches().at(-1)).toEqual({ _count: '10', family: 'Syn', given: 'Giv', identifier: 'MRN-1' }))

    await user.selectOptions(typeSelect(), 'Practitioner')
    await screen.findByRole('list', { name: 'FHIR search results' })
    expect(screen.queryByLabelText('Identifier')).toBeNull()
    expect(screen.queryByLabelText('Specialty')).toBeNull()
    await user.type(screen.getByLabelText('Family name'), 'Samp')
    await user.type(screen.getByLabelText('Given name'), 'Doc{Enter}')
    await waitFor(() => expect(searches('Practitioner').at(-1)).toEqual({ _count: '10', family: 'Samp', given: 'Doc' }))

    await user.selectOptions(typeSelect(), 'PractitionerRole')
    await screen.findByRole('list', { name: 'FHIR search results' })
    expect(screen.queryByLabelText('Family name')).toBeNull()
    await user.type(screen.getByLabelText('Specialty'), 'Cardio{Enter}')
    await waitFor(() => expect(searches('PractitionerRole').at(-1)).toEqual({ _count: '10', specialty: 'Cardio' }))
    await waitFor(() => expect(titles()).toEqual(['Practitioner/1', 'Practitioner/4', 'Practitioner/7', 'Practitioner/10']))
    // Nothing else was ever sent.
    for (const request of requests) {
      expect([...request.url.searchParams.keys()].every((k) => ['_count', '_offset', 'family', 'given', 'identifier', 'specialty'].includes(k))).toBe(true)
    }
  })

  it('searches, pages and opens a resource from the keyboard alone, trimming what was typed', async () => {
    await renderAs('clinician')
    const user = userEvent.setup()
    const family = screen.getByLabelText('Family name')
    for (let presses = 0; presses < 12 && document.activeElement !== family; presses += 1) await user.tab()
    expect(document.activeElement).toBe(family)
    await user.keyboard('  Sample  {Enter}')
    await waitFor(() => expect(searches().at(-1)).toEqual({ _count: '10', family: 'Sample' }))
    await waitFor(() => expect(status()).toBe('5 matches'))
    // Tab on to the first result's button and open it with Enter, then close it with Escape.
    const view = within(cards()[0]).getByRole('button', { name: /^View resource/ })
    for (let presses = 0; presses < 12 && document.activeElement !== view; presses += 1) await user.tab()
    expect(document.activeElement).toBe(view)
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('table', { name: 'Resource fields' })
    act(() => pressEscapeIn(dialog as HTMLDialogElement))
    await waitFor(() => expect(document.activeElement).toBe(view))
  })

  it('clears the search and returns to the unfiltered first page', async () => {
    await renderAs('clinician')
    const user = userEvent.setup()
    const clear = screen.getByRole('button', { name: 'Clear search' })
    expect(clear).toHaveProperty('disabled', true)
    await user.type(screen.getByLabelText('Family name'), 'Sample{Enter}')
    await waitFor(() => expect(status()).toBe('5 matches'))
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(() => expect(searches().at(-1)).toEqual({ _count: '10' }))
    await waitFor(() => expect(status()).toBe('25 matches, 10 on this page'))
    expect(screen.getByLabelText('Family name')).toHaveProperty('value', '')
  })

  it('says so when nothing matches', async () => {
    await renderAs('clinician')
    await userEvent.type(screen.getByLabelText('Family name'), 'Nobody{Enter}')
    expect(await screen.findByText('No resources match this search')).toBeTruthy()
    expect(status()).toBe('0 matches')
    expect(screen.queryByRole('navigation', { name: 'Search result pages' })).toBeNull()
  })

  it('counts a single match in the singular', async () => {
    await renderAs('clinician')
    await userEvent.type(screen.getByLabelText('Identifier'), 'MRN-4{Enter}')
    await waitFor(() => expect(status()).toBe('1 match'))
  })
})

/* ------------------------------------------------------------------ */
/* Paging                                                              */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: paging', () => {
  it('follows the links the server sent, and nothing else', async () => {
    await renderAs('clinician')
    expect(previous().getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(next())
    await waitFor(() => expect(titles()[0]).toBe('Given11 Synthetic'))
    await userEvent.click(next())
    await waitFor(() => expect(titles()).toHaveLength(5))
    expect(next().getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(next())
    await userEvent.click(previous())
    await waitFor(() => expect(titles()[0]).toBe('Given11 Synthetic'))
    expect(rawSearches()).toEqual([
      '/fhir/Patient?_count=10',
      '/fhir/Patient?_count=10&_offset=10',
      '/fhir/Patient?_count=10&_offset=20',
      '/fhir/Patient?_count=10&_offset=10',
    ])
    expect(requests.every((r) => r.auth === 'Bearer synthetic-token-1' && r.url.origin === 'http://api.test')).toBe(true)
  })

  it('keeps the search terms when paging', async () => {
    data.Patient = makePatients(40)
    await renderAs('clinician')
    await userEvent.type(screen.getByLabelText('Family name'), 'S{Enter}')
    await waitFor(() => expect(status()).toBe('16 matches, 10 on this page'))
    await userEvent.click(next())
    await waitFor(() => expect(status()).toBe('16 matches, 6 on this page'))
    expect(searches().at(-1)).toEqual({ _count: '10', family: 'S', _offset: '10' })
  })

  it.each([
    ['another origin', 'https://evil.test/fhir/Patient?_count=10&_offset=10'],
    ['another resource type', '/fhir/Practitioner?_count=10&_offset=10'],
    ['an unexpected parameter', '/fhir/Patient?_count=10&_offset=10&redirect=https://evil.test'],
    ['an absolute URL on a different port', 'http://api.test:9999/fhir/Patient?_offset=10'],
  ])('rejects a Bundle whose next link points to %s, without requesting it', async (_name, url) => {
    override = (_method, u) =>
      u.pathname === '/fhir/Patient'
        ? fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 25, link: [{ relation: 'next', url }], entry: [] })
        : undefined
    await signInAndRender('clinician')
    expect(await screen.findByText('Unable to load FHIR resources')).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toContain('unexpected format')
    expect(screen.queryByRole('list', { name: 'FHIR search results' })).toBeNull()
    expect(requests.map((r) => r.url.origin)).toEqual(['http://api.test'])
    expect(requests).toHaveLength(1)
  })

  it('never sends the token to a link that arrives on a later page', async () => {
    await renderAs('clinician')
    override = (_method, u) =>
      u.searchParams.get('_offset') === '10'
        ? fhirJson({
            resourceType: 'Bundle',
            type: 'searchset',
            total: 25,
            link: [{ relation: 'next', url: 'https://evil.test/fhir/Patient?_offset=20' }],
            entry: [],
          })
        : undefined
    await userEvent.click(next())
    expect(await screen.findByText('Unable to load FHIR resources')).toBeTruthy()
    expect(requests.every((r) => r.url.origin === 'http://api.test')).toBe(true)
  })

  it('ignores a page that answers after a newer search', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (_method, u) => (u.searchParams.get('_offset') === '10' ? slow.promise : undefined)
    await userEvent.click(next())
    await waitFor(() => expect(searches().at(-1)).toEqual({ _count: '10', _offset: '10' }))
    override = null
    await userEvent.type(screen.getByLabelText('Family name'), 'Sample{Enter}')
    await waitFor(() => expect(status()).toBe('5 matches'))
    expect(aborted.some((u) => u.searchParams.get('_offset') === '10')).toBe(true)
    await act(async () =>
      slow.resolve(
        fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 25, entry: data.Patient.slice(10, 20).map((resource) => ({ resource })) }),
      ),
    )
    expect(status()).toBe('5 matches')
    expect(titles()).toHaveLength(5)
  })

  it('ignores an earlier search that answers after a later one', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (_method, u) => (u.searchParams.get('family') === 'Sa' ? slow.promise : undefined)
    await userEvent.type(screen.getByLabelText('Family name'), 'Sa{Enter}')
    await userEvent.clear(screen.getByLabelText('Family name'))
    await userEvent.type(screen.getByLabelText('Family name'), 'Fix{Enter}')
    await waitFor(() => expect(status()).toBe('5 matches'))
    await act(async () =>
      slow.resolve(fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 1, entry: [{ resource: data.Patient[0] }] })),
    )
    expect(status()).toBe('5 matches')
    expect(titles()[0]).toBe('Given04 Fixture')
  })

  it('keeps the results visible, marked busy, while a page loads', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = () => slow.promise
    await userEvent.click(next())
    expect(screen.getByRole('list', { name: 'FHIR search results' }).closest('[aria-busy="true"]')).toBeTruthy()
    expect(cards()).toHaveLength(10)
    await act(async () => slow.resolve(fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 25, entry: [] })))
  })
})

/* ------------------------------------------------------------------ */
/* Resource view                                                       */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: reading a resource', () => {
  const open = async (index = 0) => {
    const button = within(cards()[index]).getByRole('button', { name: /^View resource/ })
    await userEvent.click(button)
    return { button, dialog: await screen.findByRole('dialog') }
  }

  it('reads the resource and shows its fields and the raw JSON, read-only', async () => {
    await renderAs('clinician')
    const { dialog } = await open(0)
    expect(requests.at(-1)?.url.pathname).toBe('/fhir/Patient/1')
    expect(requests.at(-1)?.method).toBe('GET')
    await within(dialog).findByText('MRN-1 (urn:example:mrn)')
    const fields = within(dialog).getByRole('table', { name: 'Resource fields' })
    expect(within(fields).getByText('Resource type').closest('tr')?.textContent).toContain('Patient')
    expect(within(fields).getByText('Birth date').closest('tr')?.textContent).toContain('Feb 3, 1980')
    const raw = within(dialog).getByText('Raw JSON (read-only)').closest('details') as HTMLDetailsElement
    expect(raw.open).toBe(false)
    expect(raw.textContent).toContain('"resourceType": "Patient"')
    expect(within(dialog).queryByRole('button', { name: /Save|Edit|Delete/ })).toBeNull()
  })

  it('shows no row for a field the resource does not have', async () => {
    await renderAs('clinician')
    const { dialog } = await open(1)
    await within(dialog).findByRole('table', { name: 'Resource fields' })
    expect(within(dialog).queryByText('Identifier')).toBeNull()
    expect(dialog.textContent).not.toMatch(/undefined|null/)
  })

  it('closes with Escape and returns focus to the button that opened it', async () => {
    await renderAs('clinician')
    const { button, dialog } = await open(0)
    await within(dialog).findByRole('table', { name: 'Resource fields' })
    act(() => pressEscapeIn(dialog as HTMLDialogElement))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(button)
  })

  it('says a resource no longer exists on 404, with the fixed message', async () => {
    await renderAs('clinician')
    data.Patient = data.Patient.slice(1)
    const { dialog } = await open(0)
    expect(await within(dialog).findByText('That resource no longer exists.')).toBeTruthy()
    expect(within(dialog).queryByText(/Patient not found/)).toBeNull()
  })

  it('shows a safe message when the read fails, with retry', async () => {
    await renderAs('clinician')
    let failing = true
    override = (_method, u) => (failing && /\/fhir\/Patient\/1$/.test(u.pathname) ? outcome('boom at line 3 of fhir.py', 500) : undefined)
    const { dialog } = await open(0)
    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toContain('HTTP 500')
    expect(alert.textContent).not.toMatch(/boom|fhir\.py/)
    failing = false
    await userEvent.click(within(dialog).getByRole('button', { name: 'Try again' }))
    await within(dialog).findByRole('table', { name: 'Resource fields' })
  })

  it('rejects a resource of the wrong type or id', async () => {
    await renderAs('clinician')
    override = (_method, u) => (/\/fhir\/Patient\/1$/.test(u.pathname) ? fhirJson({ ...data.Patient[1] }) : undefined)
    const { dialog } = await open(0)
    expect((await within(dialog).findByRole('alert')).textContent).toContain('unexpected format')
  })
})

/* ------------------------------------------------------------------ */
/* Failures                                                            */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: failures', () => {
  it.each([
    [422, 'Invalid FHIR request parameters', 'Invalid FHIR request parameters'],
    [422, 'internal: ValueError at row 7', 'The request was not valid.'],
    [500, 'psycopg exploded', 'HTTP 500'],
  ])('shows a safe message for an OperationOutcome %i, never the server text', async (status, diagnostics, expected) => {
    override = (_method, u) => (u.pathname === '/fhir/Patient' ? outcome(diagnostics, status) : undefined)
    await signInAndRender('clinician')
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain(expected)
    expect(alert.textContent).not.toMatch(/psycopg|ValueError|row 7/)
    expect(screen.queryByRole('list', { name: 'FHIR search results' })).toBeNull()
  })

  it('offers retry after a failure', async () => {
    let failing = true
    override = (_method, u) => (failing && u.pathname === '/fhir/Patient' ? outcome('x', 500) : undefined)
    await signInAndRender('clinician')
    await screen.findByRole('alert')
    failing = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByRole('list', { name: 'FHIR search results' })
  })

  it('shows the access-denied state for a type the server refuses', async () => {
    override = (_method, u) => (u.pathname === '/fhir/Patient' ? outcome('Forbidden', 403, 'forbidden') : undefined)
    await signInAndRender('clinician')
    expect(await screen.findByText('You don’t have access to Patient resources')).toBeTruthy()
    // The other types remain usable.
    await userEvent.selectOptions(typeSelect(), 'Practitioner')
    await screen.findByRole('list', { name: 'FHIR search results' })
  })

  it('rejects a response that is not a search Bundle', async () => {
    override = (_method, u) => (u.pathname === '/fhir/Patient' ? fhirJson({ resourceType: 'Bundle', type: 'collection', total: 1 }) : undefined)
    await signInAndRender('clinician')
    expect((await screen.findByRole('alert')).textContent).toContain('unexpected format')
  })

  it('rejects a Bundle holding another resource type', async () => {
    override = (_method, u) =>
      u.pathname === '/fhir/Patient'
        ? fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 1, entry: [{ resource: data.Practitioner[0] }] })
        : undefined
    await signInAndRender('clinician')
    expect((await screen.findByRole('alert')).textContent).toContain('unexpected format')
  })

  it('ends the session on a rejected token and shows no resources', async () => {
    override = (_method, u) => (u.pathname === '/fhir/Patient' ? outcome('Not authenticated', 401) : undefined)
    await signInAndRender('clinician')
    await waitFor(() => expect(screen.queryByRole('search')).toBeNull())
    expect(screen.queryByRole('list', { name: 'FHIR search results' })).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Capability statement                                                */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: server capabilities', () => {
  it('is fetched only when opened, without credentials, and shows what the server states', async () => {
    await renderAs('clinician')
    expect(requests.some((r) => r.url.pathname === '/fhir/metadata')).toBe(false)
    const toggle = screen.getByRole('button', { name: 'Server capabilities' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    await userEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    const region = await screen.findByRole('region', { name: 'Server capabilities' })
    await within(region).findByText('4.0.1')
    const request = requests.find((r) => r.url.pathname === '/fhir/metadata')
    expect(request?.auth).toBeNull()
    expect(within(region).getByText('Synthetic Server 0.1.0')).toBeTruthy()
    const table = within(region).getByRole('table', { name: 'Resource types the server reports' })
    const patientRow = within(table).getByText('Patient').closest('tr') as HTMLElement
    expect(patientRow.textContent).toContain('read, search-type')
    expect(patientRow.textContent).toContain('family, given, identifier')
    expect(within(table).getByText('Practitioner').closest('tr')?.textContent).toContain('family')
    expect(within(region).getByText(/This summarises what the server reports; it is not a conformance claim\./)).toBeTruthy()
    expect(region.textContent).not.toMatch(/conforms|compliant|certified|fully supports/i)
  })

  it('shows a safe error with retry when the statement cannot be read', async () => {
    await renderAs('clinician')
    let failing = true
    override = (_method, u) => (failing && u.pathname === '/fhir/metadata' ? outcome('secret', 500) : undefined)
    await userEvent.click(screen.getByRole('button', { name: 'Server capabilities' }))
    const region = await screen.findByRole('region', { name: 'Server capabilities' })
    const alert = await within(region).findByRole('alert')
    expect(alert.textContent).not.toContain('secret')
    failing = false
    await userEvent.click(within(region).getByRole('button', { name: 'Try again' }))
    await within(region).findByText('4.0.1')
  })

  it('can be closed again', async () => {
    await renderAs('clinician')
    const toggle = screen.getByRole('button', { name: 'Server capabilities' })
    await userEvent.click(toggle)
    await screen.findByRole('region', { name: 'Server capabilities' })
    await userEvent.click(toggle)
    expect(screen.queryByRole('region', { name: 'Server capabilities' })).toBeNull()
  })
})

/* ------------------------------------------------------------------ */
/* Permissions, sessions, labelling                                    */
/* ------------------------------------------------------------------ */

describe('API FHIR Explorer: permissions and sessions', () => {
  it('offers a viewer only the types the role may read, and never requests Patient', async () => {
    await signInAndRender('viewer')
    await screen.findByRole('list', { name: 'FHIR search results' })
    expect([...typeSelect().options].map((option) => option.value)).toEqual(['Practitioner', 'PractitionerRole'])
    expect(typeSelect().value).toBe('Practitioner')
    await userEvent.selectOptions(typeSelect(), 'PractitionerRole')
    await screen.findByRole('list', { name: 'FHIR search results' })
    expect(requests.some((r) => r.url.pathname.startsWith('/fhir/Patient'))).toBe(false)
  })

  it.each(['admin', 'clinician', 'scheduler'])('offers %s all three types', async (r) => {
    await renderAs(r)
    expect([...typeSelect().options].map((option) => option.value)).toEqual(['Patient', 'Practitioner', 'PractitionerRole'])
  })

  it('makes no request, and mounts no explorer, for an unrecognised role', async () => {
    await signInAndRender('auditor')
    expect(await screen.findByText(/don’t have access to the FHIR Explorer/)).toBeTruthy()
    expect(requests).toEqual([])
    expect(screen.queryByRole('search')).toBeNull()
  })

  it('makes only GET requests and offers no write control', async () => {
    await renderAs('admin')
    expect(requests.every((r) => r.method === 'GET')).toBe(true)
    expect(screen.queryByRole('button', { name: /^(Add|Create|New|Save|Edit|Delete|Remove|Submit|Send|Upload|Import)\b/ })).toBeNull()
    expect(document.body.textContent).not.toMatch(/Appointment resource/i)
  })

  it('starts afresh for a new session and ignores the previous session’s late response', async () => {
    await renderAs('clinician')
    const slow = deferred()
    override = (_method, u) => (u.searchParams.get('family') === 'Sample' ? slow.promise : undefined)
    await userEvent.type(screen.getByLabelText('Family name'), 'Sample{Enter}')
    await waitFor(() => expect(searches().at(-1)).toMatchObject({ family: 'Sample' }))
    override = null
    token = 'synthetic-token-2'
    role = 'viewer'
    await act(async () => {
      await signIn('synthetic-other', 'synthetic-password')
    })
    await screen.findByRole('list', { name: 'FHIR search results' })
    expect(typeSelect().value).toBe('Practitioner')
    expect(screen.getByLabelText('Family name')).toHaveProperty('value', '')
    await act(async () =>
      slow.resolve(fhirJson({ resourceType: 'Bundle', type: 'searchset', total: 1, entry: [{ resource: data.Patient[1] }] })),
    )
    expect(document.body.textContent).not.toContain('Given02')
  })

  it('removes every result when the user signs out', async () => {
    await renderAs('clinician')
    act(() => signOut())
    await waitFor(() => expect(screen.queryByRole('list', { name: 'FHIR search results' })).toBeNull())
    expect(document.body.textContent).not.toContain('Given01')
  })

  it('labels the reference material as examples, separate from live results', async () => {
    await renderAs('clinician')
    const examples = screen.getByRole('region', { name: 'Examples and reference (not live results)' })
    expect(within(examples).getByText(/Illustrative only/)).toBeTruthy()
    expect(within(examples).getByRole('table', { name: 'FHIR R4 resources supported by the backend' })).toBeTruthy()
    // Live results are not inside the examples section, nor the examples inside the live one.
    expect(examples.contains(screen.getByRole('list', { name: 'FHIR search results' }))).toBe(false)
    expect(screen.queryByText('Demo mode — no requests are sent')).toBeNull()
    expect(screen.queryByText(/Backend ready · UI planned/)).toBeNull()
  })

  it('has no automatically detectable accessibility violations', async () => {
    const { container } = await renderAs('clinician')
    expect((await axe(container, { rules: { 'color-contrast': { enabled: false } } })).violations).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Server capabilities' }))
    await screen.findByText('4.0.1')
    expect((await axe(container, { rules: { 'color-contrast': { enabled: false } } })).violations).toEqual([])
  })
})
