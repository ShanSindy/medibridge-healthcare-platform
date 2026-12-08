/**
 * Server-side search of `GET /patients` (patients:read) and `GET /providers` (providers:read).
 *
 * The unpaged complete lists stay in services/patients.ts and services/providers.ts. Here, filters
 * are prefix matches (case-insensitive) and the response carries `X-Total-Count`; with a page it
 * is one page of the matches, without one every match.
 *
 * Both endpoints send `X-Total-Count` whenever a parameter is sent, so a page without it breaks the
 * contract and is rejected as an invalid response rather than shown with a guessed total.
 */
import { authorizedFetch } from '../services/authorizedRequest'
import { parsePatientList } from '../services/patientMapper'
import { parseProviderList } from '../services/providerMapper'
import type { Patient, Provider } from '../types/domain'
import { checkPageRequest, parseTotalCount, serverPage, type ListResult, type PageRequest } from './pagination'
import type { ApiCallOptions } from './request'
import { fail } from './validate'

export interface PatientSearch {
  family?: string
  given?: string
  identifier?: string
  page?: PageRequest
}

export interface ProviderSearch {
  /** Prefix of the first or last name. */
  name?: string
  specialty?: string
  page?: PageRequest
}

/** An empty search string would be sent as a filter that matches nothing useful; drop it. */
function term(value: string | undefined): string | undefined {
  const trimmed = value?.trim()
  return trimmed ? trimmed : undefined
}

/** The required total of a paged directory response. */
function requiredTotal(headers: Headers): number {
  return parseTotalCount(headers) ?? fail('X-Total-Count')
}

/**
 * The backend returns the complete unfiltered list (and no total) when no parameter is sent, so a
 * search always sends at least one; with no filter and no page, ask for a page explicitly.
 */
function requirePage(page: PageRequest | undefined, hasFilter: boolean): PageRequest | undefined {
  if (page) checkPageRequest(page)
  if (!page && !hasFilter) throw new RangeError('A search needs a filter or a page')
  return page
}

export async function searchPatients(search: PatientSearch, options: ApiCallOptions = {}): Promise<ListResult<Patient>> {
  const filters = { family: term(search.family), given: term(search.given), identifier: term(search.identifier) }
  const page = requirePage(search.page, Object.values(filters).some(Boolean))
  const response = await authorizedFetch('/patients', {
    ...options,
    query: { ...filters, limit: page?.limit, offset: page?.offset },
  })
  const items = parsePatientList(response.data)
  return page ? serverPage(items, page, requiredTotal(response.headers)) : { kind: 'complete', items }
}

export async function searchProviders(search: ProviderSearch, options: ApiCallOptions = {}): Promise<ListResult<Provider>> {
  const filters = { name: term(search.name), specialty: term(search.specialty) }
  const page = requirePage(search.page, Object.values(filters).some(Boolean))
  const response = await authorizedFetch('/providers', {
    ...options,
    query: { ...filters, limit: page?.limit, offset: page?.offset },
  })
  const items = parseProviderList(response.data)
  return page ? serverPage(items, page, requiredTotal(response.headers)) : { kind: 'complete', items }
}
