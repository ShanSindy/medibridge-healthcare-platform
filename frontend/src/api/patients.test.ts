/**
 * Patient record client (`GET/POST/PUT /patients`) against stubbed responses; synthetic values only.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { isApiError } from '../services/http'
import { createPatient, getPatient, updatePatient, type PatientInput } from './patients'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const RECORD = { id: 7, first_name: 'Ada', last_name: 'Synthetic', date_of_birth: '1980-04-02', gender: 'female' }
const INPUT: PatientInput = { firstName: 'Ada', lastName: 'Synthetic', dateOfBirth: '1980-04-02', gender: 'female' }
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

describe('patient client', () => {
  it('reads one patient and maps it', async () => {
    const { call } = stub(() => json(RECORD))
    const patient = await getPatient(7, options)
    expect(call().url.pathname).toMatch(/\/patients\/7$/)
    expect(call().init.method ?? 'GET').toBe('GET')
    expect(patient).toMatchObject({ id: 7, firstName: 'Ada', lastName: 'Synthetic', dateOfBirth: '1980-04-02', gender: 'female' })
    expect(patient.mrn).toBeNull()
  })

  it('creates a patient with a JSON body in the backend field names', async () => {
    const { call } = stub(() => json(RECORD, 201))
    const patient = await createPatient(INPUT, options)
    const { url, init } = call()
    expect(url.pathname).toMatch(/\/patients$/)
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json')
    expect(JSON.parse(String(init.body))).toEqual({
      first_name: 'Ada',
      last_name: 'Synthetic',
      date_of_birth: '1980-04-02',
      gender: 'female',
    })
    expect(patient.id).toBe(7)
  })

  it('updates a patient with PUT', async () => {
    const { call } = stub(() => json({ ...RECORD, first_name: 'Ida' }))
    const patient = await updatePatient(7, { ...INPUT, firstName: 'Ida' }, options)
    expect(call().url.pathname).toMatch(/\/patients\/7$/)
    expect(call().init.method).toBe('PUT')
    expect(JSON.parse(String(call().init.body)).first_name).toBe('Ida')
    expect(patient.firstName).toBe('Ida')
  })

  it('reports a missing patient with the recognised message', async () => {
    stub(() => json({ detail: 'Patient not found' }, 404))
    const error = await getPatient(9, options).catch((caught: unknown) => caught)
    expect(isApiError(error, 'not_found')).toBe(true)
    expect((error as Error).message).toBe('Patient not found')
  })

  it('rejects a malformed record without showing its content', async () => {
    stub(() => json({ ...RECORD, date_of_birth: 'MRN-SYN-0042' }))
    const error = await getPatient(7, options).catch((caught: unknown) => caught)
    expect(isApiError(error, 'invalid_response')).toBe(true)
    expect((error as Error).message).not.toMatch(/MRN-SYN-0042/)
  })

  it.each([0, -1, 1.5, Number.NaN])('refuses patient id %s before any request', async (id) => {
    const { fetchMock } = stub(() => json(RECORD))
    await expect(getPatient(id, options)).rejects.toThrow(RangeError)
    await expect(updatePatient(id, INPUT, options)).rejects.toThrow(RangeError)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
