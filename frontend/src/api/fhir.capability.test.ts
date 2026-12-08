import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readCapabilityStatement } from './fhir'

const fhirJson = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/fhir+json' } })

const STATEMENT = {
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
            { name: 'family', type: 'string', documentation: 'ignored' },
            { name: 'identifier', type: 'token' },
          ],
        },
        { type: 'Practitioner', interaction: [{ code: 'read' }] },
      ],
    },
  ],
}

let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

describe('readCapabilityStatement', () => {
  it('requests /fhir/metadata without credentials and summarises what the server states', async () => {
    fetchMock.mockResolvedValue(fhirJson(STATEMENT))
    const summary = await readCapabilityStatement({ baseUrl: 'http://api.test' })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('http://api.test/fhir/metadata')
    expect(new Headers(init.headers).has('Authorization')).toBe(false)
    expect(summary).toEqual({
      title: 'Synthetic Capability Statement',
      fhirVersion: '4.0.1',
      software: 'Synthetic Server 0.1.0',
      formats: ['application/fhir+json'],
      resources: [
        {
          type: 'Patient',
          interactions: ['read', 'search-type'],
          searchParams: [
            { name: 'family', type: 'string' },
            { name: 'identifier', type: 'token' },
          ],
        },
        { type: 'Practitioner', interactions: ['read'], searchParams: [] },
      ],
    })
  })

  it('leaves out what the statement does not contain', async () => {
    fetchMock.mockResolvedValue(fhirJson({ resourceType: 'CapabilityStatement' }))
    expect(await readCapabilityStatement({ baseUrl: 'http://api.test' })).toEqual({
      title: null,
      fhirVersion: null,
      software: null,
      formats: [],
      resources: [],
    })
  })

  it('ignores values of the wrong type instead of showing them', async () => {
    fetchMock.mockResolvedValue(
      fhirJson({
        resourceType: 'CapabilityStatement',
        fhirVersion: 4,
        format: ['application/fhir+json', 7],
        rest: [{ mode: 'server', resource: [{ type: 3 }, { type: 'Patient', interaction: [{ code: 1 }, { code: 'read' }], searchParam: [{ name: null }] }] }],
      }),
    )
    const summary = await readCapabilityStatement({ baseUrl: 'http://api.test' })
    expect(summary.fhirVersion).toBeNull()
    expect(summary.formats).toEqual(['application/fhir+json'])
    expect(summary.resources).toEqual([{ type: 'Patient', interactions: ['read'], searchParams: [] }])
  })

  it('rejects a response that is not a CapabilityStatement', async () => {
    fetchMock.mockResolvedValue(fhirJson({ resourceType: 'Bundle' }))
    await expect(readCapabilityStatement({ baseUrl: 'http://api.test' })).rejects.toMatchObject({ kind: 'invalid_response' })
  })

  it('reports a server error with the fixed message, not the server text', async () => {
    fetchMock.mockResolvedValue(fhirJson({ resourceType: 'OperationOutcome', issue: [{ diagnostics: 'secret detail' }] }, 500))
    const error = await readCapabilityStatement({ baseUrl: 'http://api.test' }).catch((caught: Error) => caught)
    expect(error).toMatchObject({ kind: 'server' })
    expect((error as Error).message).not.toContain('secret')
  })
})
