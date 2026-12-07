/**
 * Demo/API separation at runtime. Vitest exposes the build-time data source as a global, so an
 * API-mode build can be simulated here; build-separation.test.ts checks the real build output.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { isApiError } from '../../services/http'
import { listDemoAppointments } from '../../services/appointments'
import { getDashboardOverview } from '../../services/dashboard'
import { listPatients } from '../../services/patients'
import { getProvider, listProviders } from '../../services/providers'
import { loadDemoData } from './load'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('loadDemoData', () => {
  it('provides the synthetic datasets in a demo build', async () => {
    const data = await loadDemoData()
    expect(data.demoPatients.length).toBeGreaterThan(0)
    expect(data.demoPatients.every((patient) => patient.recordSource === 'demo')).toBe(true)
  })

  it('refuses in an API build', async () => {
    vi.stubGlobal('__MEDIBRIDGE_DATA_SOURCE__', 'api')
    const error = await loadDemoData().catch((caught) => caught)
    expect(isApiError(error, 'unavailable')).toBe(true)
  })
})

describe('an API build never serves demo records', () => {
  it.each([
    ['listPatients', () => listPatients({ source: 'demo' })],
    ['listProviders', () => listProviders({ source: 'demo' })],
    ['getProvider', () => getProvider(1, { source: 'demo' })],
    ['listDemoAppointments', () => listDemoAppointments()],
    ['getDashboardOverview', () => getDashboardOverview()],
  ])('%s rejects even when demo data is asked for, and makes no request', async (_name, call) => {
    vi.stubGlobal('__MEDIBRIDGE_DATA_SOURCE__', 'api')
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const error = await call().catch((caught) => caught)
    expect(isApiError(error, 'unavailable')).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('an unauthorised API request fails instead of falling back to demo records', async () => {
    vi.stubGlobal('__MEDIBRIDGE_DATA_SOURCE__', 'api')
    vi.stubGlobal('fetch', vi.fn())
    const error = await listPatients({ source: 'api', getToken: () => null }).catch((caught) => caught)
    expect(isApiError(error, 'unauthorized')).toBe(true)
  })

  it('a failed API request fails instead of falling back to demo records', async () => {
    vi.stubGlobal('__MEDIBRIDGE_DATA_SOURCE__', 'api')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const error = await listProviders({ source: 'api', getToken: () => 'synthetic-token' }).catch((caught) => caught)
    expect(isApiError(error, 'network')).toBe(true)
  })
})
