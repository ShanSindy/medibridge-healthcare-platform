/**
 * Appointment write client and the strict schedule page reader, against stubbed responses
 * (synthetic values only).
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { isApiError } from '../services/http'
import {
  cancelAppointment,
  createAppointment,
  getAppointment,
  listAppointmentPage,
  rescheduleAppointment,
} from './appointments'

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

const RECORD = {
  id: 9,
  patient_id: 3,
  provider_id: 4,
  starts_at: '2026-06-15T13:30:00Z',
  ends_at: '2026-06-15T14:00:00Z',
  reason: 'Synthetic check-up',
  status: 'scheduled',
  created_at: '2026-06-01T10:00:00Z',
  version: 3,
}
const options = { getToken: () => 'synthetic-token', onUnauthorized: () => {} }

function stub(response: () => Response) {
  const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(() => Promise.resolve(response()))
  vi.stubGlobal('fetch', fetchMock)
  const call = (index = 0) => {
    const [input, init = {}] = fetchMock.mock.calls[index]
    return { url: new URL(String(input), 'http://localhost'), init }
  }
  return { fetchMock, call }
}

afterEach(() => vi.unstubAllGlobals())

describe('createAppointment', () => {
  const input = {
    patientId: 3,
    providerId: 4,
    startsAt: '2026-06-15T13:30:00.000Z',
    endsAt: '2026-06-15T14:00:00.000Z',
    reason: 'Synthetic check-up',
  }

  it('POSTs an explicit body in the backend field names and parses the 201 record', async () => {
    const { call, fetchMock } = stub(() => json(RECORD, 201))
    const created = await createAppointment({ ...input, extra: 'ignored' } as typeof input, options)
    const { url, init } = call()
    expect(url.pathname).toMatch(/\/appointments$/)
    expect(init.method).toBe('POST')
    expect(JSON.parse(String(init.body))).toEqual({
      patient_id: 3,
      provider_id: 4,
      starts_at: '2026-06-15T13:30:00.000Z',
      ends_at: '2026-06-15T14:00:00.000Z',
      reason: 'Synthetic check-up',
    })
    expect(created).toMatchObject({ id: 9, status: 'scheduled', reason: 'Synthetic check-up' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('sends a null reason when there is none', async () => {
    const { call } = stub(() => json({ ...RECORD, reason: null }, 201))
    await createAppointment({ ...input, reason: null }, options)
    expect(JSON.parse(String(call().init.body)).reason).toBeNull()
  })

  it('refuses a timestamp without an offset before any request', async () => {
    const { fetchMock } = stub(() => json(RECORD, 201))
    await expect(createAppointment({ ...input, startsAt: '2026-06-15T09:30:00' }, options)).rejects.toBeInstanceOf(RangeError)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('treats a 200 answer, a cancelled record or a malformed body as an invalid response', async () => {
    stub(() => json(RECORD, 200))
    await expect(createAppointment(input, options)).rejects.toMatchObject({ kind: 'invalid_response' })
    stub(() => json({ ...RECORD, status: 'cancelled' }, 201))
    await expect(createAppointment(input, options)).rejects.toMatchObject({ kind: 'invalid_response' })
    stub(() => json({ id: 9 }, 201))
    await expect(createAppointment(input, options)).rejects.toMatchObject({ kind: 'invalid_response' })
  })

  it('maps 409 and 404 to the conflict and not_found kinds with the recognised message', async () => {
    stub(() => json({ detail: 'This provider already has a scheduled appointment during the requested time.' }, 409))
    const conflict = await createAppointment(input, options).catch((error: unknown) => error)
    expect(isApiError(conflict, 'conflict')).toBe(true)
    stub(() => json({ detail: 'Provider not found' }, 404))
    const missing = await createAppointment(input, options).catch((error: unknown) => error)
    expect(isApiError(missing, 'not_found') && missing.message).toBe('Provider not found')
  })

  it('never resends after a failure (one request for a network error and for a 500)', async () => {
    const network = vi.fn(() => Promise.reject(new TypeError('Failed to fetch')))
    vi.stubGlobal('fetch', network)
    await expect(createAppointment(input, options)).rejects.toMatchObject({ kind: 'network' })
    expect(network).toHaveBeenCalledTimes(1)
    const { fetchMock } = stub(() => json({ detail: 'boom' }, 500))
    await expect(createAppointment(input, options)).rejects.toMatchObject({ kind: 'server' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('rescheduleAppointment', () => {
  const change = {
    version: 3,
    startsAt: '2026-06-16T13:30:00.000Z',
    endsAt: '2026-06-16T14:00:00.000Z',
    status: 'scheduled' as const,
    reason: 'Synthetic check-up',
  }

  it('PUTs all four fields, including the unchanged status and reason', async () => {
    const { call } = stub(() => json({ ...RECORD, starts_at: change.startsAt, ends_at: change.endsAt }))
    const updated = await rescheduleAppointment(9, change, options)
    expect(call().url.pathname).toMatch(/\/appointments\/9$/)
    expect(call().init.method).toBe('PUT')
    expect(JSON.parse(String(call().init.body))).toEqual({
      version: 3,
      starts_at: change.startsAt,
      ends_at: change.endsAt,
      status: 'scheduled',
      reason: 'Synthetic check-up',
    })
    expect(updated.startsAt).toBe(change.startsAt)
  })

  it('reports a stale version and a state conflict by their codes, and sends nothing again', async () => {
    const stale = stub(() => json({ detail: 'x', code: 'appointment_version_conflict' }, 409))
    await expect(rescheduleAppointment(9, change, options)).rejects.toMatchObject({
      kind: 'conflict',
      conflictCode: 'appointment_version_conflict',
    })
    expect(stale.fetchMock).toHaveBeenCalledTimes(1)
    stub(() => json({ detail: 'x', code: 'appointment_state_conflict' }, 409))
    await expect(rescheduleAppointment(9, change, options)).rejects.toMatchObject({
      conflictCode: 'appointment_state_conflict',
    })
  })

  it('keeps the provider overlap conflict free of a code, and ignores a code it does not know', async () => {
    stub(() => json({ detail: 'This provider already has a scheduled appointment during the requested time.' }, 409))
    const overlap = await rescheduleAppointment(9, change, options).catch((error: unknown) => error)
    expect(overlap).toMatchObject({ kind: 'conflict', conflictCode: undefined })
    stub(() => json({ detail: 'x', code: 'something_else' }, 409))
    await expect(rescheduleAppointment(9, change, options)).rejects.toMatchObject({ kind: 'conflict', conflictCode: undefined })
  })

  it('rejects a response without a version as an invalid response', async () => {
    stub(() => json({ ...RECORD, version: undefined }))
    await expect(getAppointment(9, options)).rejects.toMatchObject({ kind: 'invalid_response' })
  })

  it('resends a null reason as null', async () => {
    const { call } = stub(() => json({ ...RECORD, reason: null }))
    await rescheduleAppointment(9, { ...change, reason: null }, options)
    expect(JSON.parse(String(call().init.body))).toHaveProperty('reason', null)
  })

  it('rejects a body for another appointment and a bad id', async () => {
    stub(() => json({ ...RECORD, id: 10 }))
    await expect(rescheduleAppointment(9, change, options)).rejects.toMatchObject({ kind: 'invalid_response' })
    await expect(rescheduleAppointment(0, change, options)).rejects.toBeInstanceOf(RangeError)
  })
})

describe('cancelAppointment and getAppointment', () => {
  it('PATCHes /cancel with the version the user saw and requires a cancelled record', async () => {
    const { call } = stub(() => json({ ...RECORD, status: 'cancelled' }))
    const cancelled = await cancelAppointment(9, 3, options)
    expect(call().url.pathname).toMatch(/\/appointments\/9\/cancel$/)
    expect(call().init.method).toBe('PATCH')
    expect(JSON.parse(String(call().init.body))).toEqual({ version: 3 })
    expect(cancelled.status).toBe('cancelled')
    stub(() => json(RECORD))
    await expect(cancelAppointment(9, 3, options)).rejects.toMatchObject({ kind: 'invalid_response' })
    await expect(cancelAppointment(9, 0, options)).rejects.toBeInstanceOf(RangeError)
  })

  it('reads one appointment and reports 404', async () => {
    const { call } = stub(() => json(RECORD))
    expect((await getAppointment(9, options)).id).toBe(9)
    expect(call().url.pathname).toMatch(/\/appointments\/9$/)
    stub(() => json({ detail: 'Appointment not found' }, 404))
    await expect(getAppointment(9, options)).rejects.toMatchObject({ kind: 'not_found' })
  })
})

describe('listAppointmentPage', () => {
  const page = { limit: 25, offset: 0 }

  it('always asks for a page with details and returns the total from X-Total-Count', async () => {
    const { call } = stub(() =>
      json([{ ...RECORD, patient_name: 'Ada Synthetic', provider_name: 'Dr. Test', provider_specialty: 'Cardiology' }], 200, {
        'X-Total-Count': '41',
      }),
    )
    const result = await listAppointmentPage({ status: 'scheduled', providerId: 4, page }, options)
    expect(call().url.search).toBe('?provider_id=4&status=scheduled&include_details=true&limit=25&offset=0')
    expect(result).toMatchObject({ kind: 'page', total: 41, limit: 25, offset: 0, mayHaveMore: true })
    expect(result.items[0].details?.patientName).toBe('Ada Synthetic')
  })

  it('treats a missing X-Total-Count as an invalid response', async () => {
    stub(() => json([RECORD]))
    await expect(listAppointmentPage({ page }, options)).rejects.toMatchObject({ kind: 'invalid_response' })
  })
})
