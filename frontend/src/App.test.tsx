// @vitest-environment jsdom
/**
 * The whole application in API mode: route guards, role-aware navigation, sign-in and
 * sign-out, session expiry and the removal of patient data from the screen. The network
 * is a stubbed `fetch`; all records are synthetic.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import App from './App'
import { signOut } from './services/auth'

vi.mock(import('./config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
  API_BASE_URL: 'http://api.test',
}))

const PATIENT = { id: 31, first_name: 'Quill', last_name: 'Syntheticson', date_of_birth: '1980-02-03', gender: 'female' }

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })
}

/** A `GET /patients` page as the backend sends it: paged requests always carry `X-Total-Count`. */
const patientPage = () => json([PATIENT], 200, { 'X-Total-Count': '1' })

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

type Handler = (path: string) => Promise<Response>

/** Login always succeeds with `role`; other paths go to `handler` (default: empty lists). */
function stubApi(role: string, handler: Handler = () => Promise.resolve(json([]))) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const path = new URL(String(input)).pathname
    if (path === '/auth/login') {
      return Promise.resolve(json({ access_token: `token-${role}`, token_type: 'bearer', expires_in: 1800 }))
    }
    if (path === '/auth/me') return Promise.resolve(json({ id: 5, username: `synthetic.${role}`, role }))
    if (path === '/health') return Promise.resolve(json({ status: 'healthy' }))
    return handler(path)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const requestedPaths = (fetchMock: ReturnType<typeof stubApi>) =>
  fetchMock.mock.calls.map(([input]) => new URL(String(input)).pathname)

function openAt(path: string) {
  window.location.hash = `#${path}`
  return render(<App />)
}

async function signInThroughForm(username = 'synthetic.user') {
  const user = userEvent.setup()
  await user.type(screen.getByLabelText(/username/i), username)
  await user.type(screen.getByLabelText(/password/i), 'synthetic-password')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
  return user
}

async function expectNoAxeViolations(container: HTMLElement) {
  // jsdom cannot compute colours, so contrast is checked in the browser review instead.
  const results = await axe(container, { rules: { 'color-contrast': { enabled: false } } })
  expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
}

beforeEach(() => {
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  )
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
})

afterEach(() => {
  act(() => signOut())
  cleanup()
  window.location.hash = ''
})

describe('signed out', () => {
  it('shows sign-in on a protected route, keeps the route and makes no protected request', async () => {
    const fetchMock = stubApi('clinician')
    openAt('/patients')

    expect(await screen.findByRole('heading', { name: 'Sign in to view Patients' })).toBeTruthy()
    expect(window.location.hash).toBe('#/patients')
    expect(requestedPaths(fetchMock)).not.toContain('/patients')
  })

  it('opens the requested page after signing in, on the same route', async () => {
    const fetchMock = stubApi('clinician', (path) => Promise.resolve((path === '/patients' ? patientPage() : json([]))))
    openAt('/patients')

    await signInThroughForm()

    expect(await screen.findAllByText(/Syntheticson/)).not.toHaveLength(0)
    expect(window.location.hash).toBe('#/patients')
    expect(requestedPaths(fetchMock)).toContain('/patients')
  })

  it('reports a failed sign-in without claiming that a session expired', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(json({ detail: 'Incorrect username or password' }, 401)))
    vi.stubGlobal('fetch', fetchMock)
    openAt('/patients')

    await signInThroughForm()

    expect((await screen.findByRole('alert')).textContent).toBe('Incorrect username or password.')
    expect(screen.queryByText('Your session has ended')).toBeNull()
  })

  it('the public settings page needs no sign-in', async () => {
    stubApi('clinician')
    openAt('/settings')
    expect(screen.queryByRole('heading', { name: /^Sign in to view/ })).toBeNull()
  })

  it('has no automatically detectable accessibility violations on the sign-in page', async () => {
    stubApi('clinician')
    const { container } = openAt('/patients')
    await screen.findByRole('heading', { name: 'Sign in to view Patients' })
    await expectNoAxeViolations(container)
  })
})

describe('direct navigation without permission', () => {
  it.each([
    ['clinician', '/audit-logs', 'Audit Logs'],
    ['clinician', '/hl7', 'HL7 Integration'],
    ['scheduler', '/audit-logs', 'Audit Logs'],
    ['viewer', '/patients', 'Patients'],
    ['viewer', '/appointments', 'Appointments'],
    ['superuser', '/patients', 'Patients'],
  ])('%s opening %s sees an access-denied state and the page never mounts', async (role, path, label) => {
    const fetchMock = stubApi(role)
    openAt(path)
    await signInThroughForm()

    expect(await screen.findByRole('heading', { name: `You don’t have access to ${label}` })).toBeTruthy()
    expect(requestedPaths(fetchMock).filter((requested) => !['/auth/login', '/auth/me'].includes(requested))).toEqual([])
  })

  it('has no automatically detectable accessibility violations on the access-denied page', async () => {
    stubApi('viewer')
    const { container } = openAt('/patients')
    await signInThroughForm()
    await screen.findByRole('heading', { name: 'You don’t have access to Patients' })
    await expectNoAxeViolations(container)
  })
})

describe('role-aware navigation', () => {
  const links = () =>
    within(screen.getAllByRole('navigation', { name: 'Primary' })[0])
      .getAllByRole('link')
      .map((link) => link.textContent?.trim())

  it.each([
    ['admin', ['Dashboard', 'Patients', 'Providers', 'Appointments', 'FHIR Explorer', 'HL7 Integration', 'Audit Logs', 'Settings']],
    ['clinician', ['Dashboard', 'Patients', 'Providers', 'Appointments', 'FHIR Explorer', 'Settings']],
    ['scheduler', ['Dashboard', 'Patients', 'Providers', 'Appointments', 'FHIR Explorer', 'Settings']],
    ['viewer', ['Dashboard', 'Providers', 'FHIR Explorer', 'Settings']],
    ['superuser', ['Dashboard', 'Settings']],
  ])('%s sees exactly the pages it may open', async (role, expected) => {
    stubApi(role)
    openAt('/settings')
    window.location.hash = '#/patients'
    await act(async () => window.dispatchEvent(new HashChangeEvent('hashchange')))
    await signInThroughForm()
    await waitFor(() => expect(links().filter((label) => label !== '')).toEqual(expected.map((label) => expect.stringContaining(label))))
  })
})

describe('session end clears patient data', () => {
  async function showPatients(handler?: Handler) {
    const fetchMock = stubApi('clinician', handler ?? ((path) => Promise.resolve((path === '/patients' ? patientPage() : json([])))))
    openAt('/patients')
    const user = await signInThroughForm()
    await screen.findAllByText(/Syntheticson/)
    return { fetchMock, user }
  }

  it('on sign-out', async () => {
    const { user } = await showPatients()
    await user.click(screen.getAllByRole('button', { name: 'Sign out' })[0])

    expect(await screen.findByRole('heading', { name: 'Sign in to view Patients' })).toBeTruthy()
    expect(screen.queryByText(/Syntheticson/)).toBeNull()
  })

  it('when the server rejects the token (401), and says the session ended', async () => {
    let rejected = false
    const { user } = await showPatients((path) =>
      Promise.resolve(path === '/patients' && rejected ? json({ detail: 'expired' }, 401) : (path === '/patients' ? patientPage() : json([]))),
    )
    rejected = true
    // Leave and return to the page so it requests patients again with the rejected token.
    window.location.hash = '#/settings'
    await act(async () => window.dispatchEvent(new HashChangeEvent('hashchange')))
    window.location.hash = '#/patients'
    await act(async () => window.dispatchEvent(new HashChangeEvent('hashchange')))

    expect(await screen.findByText('Your session has ended')).toBeTruthy()
    expect(screen.queryByText(/Syntheticson/)).toBeNull()
    expect(user).toBeTruthy()
  })

  it('and a response that arrives after sign-out never brings the data back', async () => {
    const late = deferred<Response>()
    stubApi('clinician', (path) => (path === '/patients' ? late.promise : Promise.resolve(json([]))))
    openAt('/patients')
    const user = await signInThroughForm()
    await user.click(screen.getAllByRole('button', { name: 'Sign out' })[0])

    await act(async () => late.resolve(patientPage()))

    expect(await screen.findByRole('heading', { name: 'Sign in to view Patients' })).toBeTruthy()
    expect(screen.queryByText(/Syntheticson/)).toBeNull()
  })

  it('has no automatically detectable accessibility violations on the patient list', async () => {
    await showPatients()
    await expectNoAxeViolations(document.body)
  })
})

describe('server-side refusal (403) while the mirror allows the page', () => {
  it('shows the page’s own forbidden state and keeps the session', async () => {
    stubApi('clinician', (path) => Promise.resolve(path === '/patients' ? json({ detail: 'Insufficient permissions' }, 403) : json([])))
    openAt('/patients')
    await signInThroughForm()

    expect(await screen.findByRole('heading', { name: 'You don’t have access to patient records' })).toBeTruthy()
    expect(screen.getByText('synthetic.clinician', { selector: 'p' })).toBeTruthy()
    expect(screen.queryByRole('heading', { name: /^Sign in to view/ })).toBeNull()
  })
})

describe('accessibility of the server-refusal state', () => {
  it('has no automatically detectable violations', async () => {
    stubApi('clinician', (path) => Promise.resolve(path === '/patients' ? json({ detail: 'Insufficient permissions' }, 403) : json([])))
    const { container } = openAt('/patients')
    await signInThroughForm()
    await screen.findByRole('heading', { name: 'You don’t have access to patient records' })
    await expectNoAxeViolations(container)
  })
})
