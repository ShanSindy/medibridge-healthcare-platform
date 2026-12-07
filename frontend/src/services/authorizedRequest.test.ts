import { afterEach, describe, expect, it, vi } from 'vitest'
import { decideAccess } from '../auth/access'
import { ROUTES } from '../routes'
import { getAuthState, signIn, signOut, subscribeAuth } from './auth'
import { authorizedRequest } from './authorizedRequest'
import { isApiError } from './http'
import { listPatients } from './patients'
import { listProviders } from './providers'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

/** Routes fetch calls: login and /auth/me succeed; other paths use `handler`. */
function stubFetch(handler: (url: string, init: RequestInit) => Promise<Response>) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input)
    if (url.endsWith('/auth/login')) {
      const username = (init.body as URLSearchParams).get('username') ?? ''
      if (username === 'wrong') return Promise.resolve(json({ detail: 'Incorrect username or password' }, 401))
      return Promise.resolve(json({ access_token: `token-${username}`, token_type: 'bearer', expires_in: 1800 }))
    }
    if (url.endsWith('/auth/me')) {
      return Promise.resolve(json({ id: 7, username: 'synthetic.user', role: 'clinician' }))
    }
    return handler(url, init)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const protectedCalls = (fetchMock: ReturnType<typeof stubFetch>) =>
  fetchMock.mock.calls.filter(([url]) => !String(url).includes('/auth/'))

afterEach(() => {
  signOut()
  vi.useRealTimers()
})

describe('authorizedRequest', () => {
  it('makes no request without a session', async () => {
    const fetchMock = stubFetch(() => Promise.resolve(json([])))
    const error = await authorizedRequest('/patients', { signInMessage: 'Sign in first.' }).catch((caught) => caught)
    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect((error as Error).message).toBe('Sign in first.')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('demo-mode route access does not authorize a real API request', async () => {
    const fetchMock = stubFetch(() => Promise.resolve(json([])))
    for (const route of ROUTES) expect(decideAccess(route.access, 'demo', null)).toBe('allow')

    const outcomes = await Promise.all([
      listPatients({ source: 'api' }).catch((caught) => caught),
      listProviders({ source: 'api' }).catch((caught) => caught),
      authorizedRequest('/audit-logs').catch((caught) => caught),
    ])

    expect(outcomes.every((outcome) => isApiError(outcome, 'unauthorized'))).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('ends the session once, with reason "expired", when the server rejects its token', async () => {
    stubFetch(() => Promise.resolve(json({ detail: 'Could not validate credentials' }, 401)))
    await signIn('first', 'synthetic-password')
    const listener = vi.fn()
    const unsubscribe = subscribeAuth(listener)

    const error = await authorizedRequest('/patients').catch((caught) => caught)
    unsubscribe()

    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect(getAuthState()).toEqual({ session: null, endedReason: 'expired' })
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('keeps the session on 403', async () => {
    stubFetch(() => Promise.resolve(json({ detail: 'Insufficient permissions' }, 403)))
    const session = await signIn('first', 'synthetic-password')

    const error = await authorizedRequest('/audit-logs').catch((caught) => caught)

    expect(isApiError(error, 'forbidden')).toBe(true)
    expect(getAuthState().session).toBe(session)
  })

  it('ends the session only once when concurrent requests are all rejected', async () => {
    const replies = [deferred<Response>(), deferred<Response>(), deferred<Response>()]
    let call = 0
    stubFetch(() => replies[call++].promise)
    await signIn('first', 'synthetic-password')
    const listener = vi.fn()
    const unsubscribe = subscribeAuth(listener)

    const requests = ['/patients', '/providers', '/appointments'].map((path) =>
      authorizedRequest(path).catch((caught) => caught),
    )
    replies.forEach((reply) => reply.resolve(json({ detail: 'expired' }, 401)))
    const errors = await Promise.all(requests)
    unsubscribe()

    expect(errors.every((error) => isApiError(error, 'unauthorized'))).toBe(true)
    expect(listener).toHaveBeenCalledTimes(1)
    expect(getAuthState().endedReason).toBe('expired')
  })

  it('does not let a late 401 from an earlier session end a newer one', async () => {
    const late = deferred<Response>()
    stubFetch(() => late.promise)
    await signIn('first', 'synthetic-password')
    const pending = authorizedRequest('/patients').catch((caught) => caught)

    signOut()
    const newer = await signIn('second', 'synthetic-password')
    late.resolve(json({ detail: 'expired' }, 401))
    const error = await pending

    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect(getAuthState().session).toBe(newer)
    expect(getAuthState().endedReason).toBeNull()
  })

  it('does not let a late 401 end a newer session that received the identical token', async () => {
    // JWT claims have one-second precision, so two quick sign-ins can receive the same string.
    const late = deferred<Response>()
    stubFetch(() => late.promise)
    const earlier = await signIn('same', 'synthetic-password')
    const pending = authorizedRequest('/patients').catch((caught) => caught)

    signOut()
    const newer = await signIn('same', 'synthetic-password')
    expect(newer.accessToken).toBe(earlier.accessToken)
    expect(newer.id).not.toBe(earlier.id)
    late.resolve(json({ detail: 'expired' }, 401))
    const error = await pending

    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect(getAuthState().session).toBe(newer)
    expect(getAuthState().endedReason).toBeNull()
  })

  it('still ends the current session on 401 when an earlier session had the identical token', async () => {
    stubFetch(() => Promise.resolve(json({ detail: 'expired' }, 401)))
    await signIn('same', 'synthetic-password')
    signOut()
    await signIn('same', 'synthetic-password')

    await authorizedRequest('/patients').catch(() => undefined)

    expect(getAuthState()).toEqual({ session: null, endedReason: 'expired' })
  })

  it.each([
    ['sign-out', () => signOut()],
    ['replacement by a session with the identical token', async () => {
      signOut()
      await signIn('same', 'synthetic-password')
    }],
  ])('discards a response whose body is still being read at %s', async (_name, endSession) => {
    const body = deferred<void>()
    const encoder = new TextEncoder()
    stubFetch(() =>
      Promise.resolve(
        new Response(
          new ReadableStream({
            async start(controller) {
              controller.enqueue(encoder.encode('[{"id": 1, "first_name": '))
              await body.promise
              controller.enqueue(encoder.encode('"Synthetic", "last_name": "Patient"}]'))
              controller.close()
            },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )
    await signIn('same', 'synthetic-password')
    const pending = listPatients({ source: 'api' }).catch((caught) => caught)

    await new Promise((settle) => setTimeout(settle, 0)) // the request has started reading the body
    await endSession()
    body.resolve()
    const outcome = await pending

    expect(isApiError(outcome, 'unauthorized')).toBe(true)
    expect(getAuthState().endedReason).not.toBe('expired')
  })

  it('discards a successful response that arrives after its session ended', async () => {
    const reply = deferred<Response>()
    stubFetch(() => reply.promise)
    await signIn('first', 'synthetic-password')
    const pending = authorizedRequest('/patients').catch((caught) => caught)

    signOut()
    reply.resolve(json([{ id: 1, first_name: 'Synthetic', last_name: 'Patient' }]))
    const outcome = await pending

    expect(isApiError(outcome, 'unauthorized')).toBe(true)
    expect(getAuthState()).toEqual({ session: null, endedReason: 'signed_out' })
  })

  it('discards a successful response that arrives after a different user signed in', async () => {
    const reply = deferred<Response>()
    stubFetch(() => reply.promise)
    await signIn('first', 'synthetic-password')
    const pending = authorizedRequest('/patients').catch((caught) => caught)

    signOut()
    await signIn('second', 'synthetic-password')
    reply.resolve(json([]))

    expect(isApiError(await pending, 'unauthorized')).toBe(true)
  })

  it('applies the same session handling to the patient and provider services', async () => {
    stubFetch(() => Promise.resolve(json({ detail: 'expired' }, 401)))
    await signIn('first', 'synthetic-password')
    await listPatients({ source: 'api' }).catch(() => undefined)
    expect(getAuthState().endedReason).toBe('expired')

    await signIn('second', 'synthetic-password')
    await listProviders({ source: 'api' }).catch(() => undefined)
    expect(getAuthState()).toEqual({ session: null, endedReason: 'expired' })
  })
})

describe('authorizedRequest — errors, cancellation and replaced sessions', () => {
  it.each([
    ['a server error', () => json({ detail: 'internal' }, 500)],
    ['a 403', () => json({ detail: 'Forbidden' }, 403)],
    ['a malformed body', () => new Response('<html>', { status: 200, headers: { 'Content-Type': 'text/html' } })],
  ])('reports %s for a replaced session (identical token) as the session ending', async (_name, reply) => {
    const late = deferred<Response>()
    stubFetch(() => late.promise)
    await signIn('same', 'synthetic-password')
    const pending = authorizedRequest('/patients').catch((caught) => caught)

    signOut()
    const newer = await signIn('same', 'synthetic-password')
    late.resolve(reply())
    const error = await pending

    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect((error as Error).message).toMatch(/session ended/)
    expect(getAuthState().session).toBe(newer)
  })

  it('reports a cancelled request as cancelled and leaves the session alone', async () => {
    stubFetch(
      (_url, init) =>
        new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        }),
    )
    const session = await signIn('first', 'synthetic-password')
    const controller = new AbortController()
    const pending = authorizedRequest('/patients', { signal: controller.signal }).catch((caught) => caught)

    controller.abort()
    const error = await pending

    expect(isApiError(error, 'cancelled')).toBe(true)
    expect(getAuthState()).toEqual({ session, endedReason: null })
  })

  it('makes no request when the signal is already aborted', async () => {
    const fetchMock = stubFetch(() => Promise.resolve(json([])))
    await signIn('first', 'synthetic-password')
    const controller = new AbortController()
    controller.abort()

    const error = await authorizedRequest('/patients', { signal: controller.signal }).catch((caught) => caught)

    expect(isApiError(error, 'cancelled')).toBe(true)
    expect(protectedCalls(fetchMock)).toHaveLength(0)
  })
})

describe('session lifecycle', () => {
  it('a failed sign-in leaves an existing session untouched', async () => {
    stubFetch(() => Promise.resolve(json([])))
    const session = await signIn('first', 'synthetic-password')

    const error = await signIn('wrong', 'bad-password').catch((caught) => caught)

    expect(isApiError(error, 'unauthorized')).toBe(true)
    expect(getAuthState().session).toBe(session)
    expect(getAuthState().endedReason).toBeNull()
  })

  it('a failed sign-in while signed out changes nothing (no "expired" report)', async () => {
    stubFetch(() => Promise.resolve(json([])))
    const before = getAuthState()
    const listener = vi.fn()
    const unsubscribe = subscribeAuth(listener)
    await signIn('wrong', 'bad-password').catch(() => undefined)
    unsubscribe()
    expect(getAuthState()).toBe(before)
    expect(getAuthState().endedReason).not.toBe('expired')
    expect(listener).not.toHaveBeenCalled()
  })

  it('ends the session at expiry without any request', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    const fetchMock = stubFetch(() => Promise.resolve(json([])))
    await signIn('first', 'synthetic-password')

    vi.advanceTimersByTime(30 * 60 * 1000)

    expect(getAuthState()).toEqual({ session: null, endedReason: 'expired' })
    expect(protectedCalls(fetchMock)).toHaveLength(0)
  })

  it('still ends the session at expiry when the timer fires early (clock set back)', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    stubFetch(() => Promise.resolve(json([])))
    await signIn('first', 'synthetic-password')
    const expiresAt = getAuthState().session!.expiresAt

    vi.setSystemTime(Date.now() - 60_000) // the timer now fires a minute before expiry
    vi.advanceTimersByTime(expiresAt - Date.now() - 60_000)
    expect(getAuthState().session).not.toBeNull()

    vi.advanceTimersByTime(60_000)
    expect(getAuthState()).toEqual({ session: null, endedReason: 'expired' })
  })

  it('gives each sign-in a new, non-secret session id', async () => {
    stubFetch(() => Promise.resolve(json([])))
    const first = await signIn('first', 'synthetic-password')
    signOut()
    const second = await signIn('first', 'synthetic-password')
    expect(second.id).toBeGreaterThan(first.id)
    expect(String(second.id)).not.toContain(second.accessToken)
  })

  it('signing out reports "signed_out" and makes no request', async () => {
    const fetchMock = stubFetch(() => Promise.resolve(json([])))
    await signIn('first', 'synthetic-password')
    signOut()
    expect(getAuthState()).toEqual({ session: null, endedReason: 'signed_out' })
    expect(protectedCalls(fetchMock)).toHaveLength(0)
  })
})
