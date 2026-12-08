/**
 * FHIR R4 reads and searches (`application/fhir+json`):
 * - Patient (patients:read): search by family, given, identifier.
 * - Practitioner (providers:read): search by family, given.
 * - PractitionerRole (providers:read): search by specialty.
 * Searches return a `searchset` Bundle with `total` and `self`/`next`/`previous` links; `_count` is
 * 1–100 (default 10). Errors from FHIR routes are OperationOutcome resources (see services/http.ts).
 *
 * Navigation links come from the server's response, so they are treated as untrusted input. A link
 * is followed only if it points at the same FHIR search on the configured API; anything else is
 * refused before a request is made, so the bearer token is never sent elsewhere. `entry.fullUrl`
 * is an identifier, never fetched.
 */
import { API_BASE_URL } from '../config/api'
import { authorizedFetch, authorizedRequest } from '../services/authorizedRequest'
import { apiRequest } from '../services/http'
import type { ApiCallOptions } from './request'
import { array, fail, integer, record, string } from './validate'

export const FHIR_SEARCH_TYPES = ['Patient', 'Practitioner', 'PractitionerRole'] as const
export type FhirSearchType = (typeof FHIR_SEARCH_TYPES)[number]

/** A resource as received: its type and id are checked; other content is left to the consumer. */
export interface FhirResource {
  resourceType: string
  id: string
  [field: string]: unknown
}

declare const linkBrand: unique symbol
/** A navigation link that passed `resolveFhirLink`; only these can be followed. */
export type FhirPageLink = string & { readonly [linkBrand]: FhirSearchType }

export interface FhirSearchPage {
  resourceType: FhirSearchType
  /** Number of matches across all pages, as reported by the server. */
  total: number
  resources: FhirResource[]
  next: FhirPageLink | null
  previous: FhirPageLink | null
}

export interface FhirSearchParams {
  family?: string
  given?: string
  identifier?: string
  specialty?: string
  /** Page size, 1–100. */
  count?: number
}

const SEARCH_PARAMS: Record<FhirSearchType, ReadonlyArray<Exclude<keyof FhirSearchParams, 'count'>>> = {
  Patient: ['family', 'given', 'identifier'],
  Practitioner: ['family', 'given'],
  PractitionerRole: ['specialty'],
}
/** Every query parameter a navigation link may carry, per resource type. */
const LINK_PARAMS: Record<FhirSearchType, ReadonlySet<string>> = {
  Patient: new Set(['family', 'given', 'identifier', '_count', '_offset']),
  Practitioner: new Set(['family', 'given', '_count', '_offset']),
  PractitionerRole: new Set(['specialty', '_count', '_offset']),
}
const ID = /^[A-Za-z0-9\-.]{1,64}$/

function resource(value: unknown, path: string, expectedType: string): FhirResource {
  const item = record(value, path)
  if (string(item.resourceType, `${path}.resourceType`) !== expectedType) fail(`${path}.resourceType`)
  if (!ID.test(string(item.id, `${path}.id`))) fail(`${path}.id`)
  return item as FhirResource
}

/**
 * Accepts a link only if it is the same FHIR search on the configured API: a path-only URL
 * (`/fhir/<Type>?…`, how the backend writes them, relative to the API root) or an absolute URL on
 * the API's own origin and base path. Returns the API-relative path, or null to refuse it.
 */
export function resolveFhirLink(
  url: unknown,
  type: FhirSearchType,
  apiBaseUrl: string = API_BASE_URL,
  pageOrigin: string = globalThis.location?.origin ?? 'http://localhost',
): FhirPageLink | null {
  if (typeof url !== 'string' || url.length > 2048 || /[\\\s]/.test(url)) return null
  let apiRoot: URL
  let target: URL
  try {
    apiRoot = new URL(apiBaseUrl.replace(/\/+$/, '') + '/', pageOrigin)
    // Path-only links are relative to the API root, not to the page.
    const pathOnly = url.startsWith('/') && !url.startsWith('//')
    target = pathOnly ? new URL(url.slice(1), apiRoot) : new URL(url)
  } catch {
    return null
  }
  if (target.origin !== apiRoot.origin || target.username || target.password || target.hash) return null
  if (!target.pathname.startsWith(apiRoot.pathname)) return null
  const apiPath = '/' + target.pathname.slice(apiRoot.pathname.length)
  if (apiPath !== `/fhir/${type}`) return null
  const allowed = LINK_PARAMS[type]
  for (const name of target.searchParams.keys()) if (!allowed.has(name)) return null
  // Every value is checked, and a repeated parameter is refused: servers differ on which one they use.
  for (const name of target.searchParams.keys()) if (target.searchParams.getAll(name).length > 1) return null
  for (const name of ['_count', '_offset']) {
    const value = target.searchParams.get(name)
    if (value !== null && !/^\d{1,9}$/.test(value)) return null
  }
  return `${apiPath}${target.search}` as FhirPageLink
}

export function parseSearchBundle(payload: unknown, type: FhirSearchType): FhirSearchPage {
  const bundle = record(payload, 'bundle')
  if (bundle.resourceType !== 'Bundle') fail('resourceType')
  if (bundle.type !== 'searchset') fail('type')
  const links = new Map<string, unknown>()
  for (const [index, link] of array(bundle.link ?? [], 'link', record).entries()) {
    links.set(string(link.relation, `link[${index}].relation`), link.url)
  }
  const entries = array(bundle.entry ?? [], 'entry', record)
  const follow = (relation: string): FhirPageLink | null => {
    if (!links.has(relation)) return null
    // A link the client may not follow safely is an invalid response, not a silent end of results.
    return resolveFhirLink(links.get(relation), type) ?? fail(`link.${relation}`)
  }
  return {
    resourceType: type,
    total: integer(bundle.total, 'total'),
    resources: entries.map((entry, index) => resource(entry.resource, `entry[${index}].resource`, type)),
    next: follow('next'),
    previous: follow('previous'),
  }
}

export async function searchFhir(
  type: FhirSearchType,
  params: FhirSearchParams = {},
  options: ApiCallOptions = {},
): Promise<FhirSearchPage> {
  const { count } = params
  if (count !== undefined && (!Number.isSafeInteger(count) || count < 1 || count > 100)) {
    throw new RangeError('_count must be an integer from 1 to 100')
  }
  const query: Record<string, string | number | undefined> = { _count: count }
  for (const name of SEARCH_PARAMS[type]) query[name] = params[name]?.trim() || undefined
  const payload = await authorizedRequest(`/fhir/${type}`, { ...options, query, accept: 'fhir' })
  return parseSearchBundle(payload, type)
}

/** Loads the page a `next` or `previous` link points to. Only links from `parseSearchBundle` are accepted. */
export async function followFhirLink(
  link: FhirPageLink,
  type: FhirSearchType,
  options: ApiCallOptions = {},
): Promise<FhirSearchPage> {
  // Re-checked here as well, so a value forged outside this module is refused before any request.
  const path = resolveFhirLink(link, type)
  if (path === null) throw new RangeError('Refusing to follow an untrusted FHIR link')
  const response = await authorizedFetch(path, { ...options, accept: 'fhir' })
  return parseSearchBundle(response.data, type)
}

export async function readFhir(type: FhirSearchType, id: string, options: ApiCallOptions = {}): Promise<FhirResource> {
  // Ids made only of dots are path segments ('.', '..'), which URL resolution would move to another path.
  if (!ID.test(id) || /^\.+$/.test(id)) throw new RangeError('Invalid FHIR resource id')
  const payload = await authorizedRequest(`/fhir/${type}/${encodeURIComponent(id)}`, { ...options, accept: 'fhir' })
  const result = resource(payload, 'resource', type)
  if (result.id !== id) fail('resource.id')
  return result
}

export interface FhirCapabilitySummary {
  title: string | null
  fhirVersion: string | null
  /** Software name and version as the server states them. */
  software: string | null
  formats: string[]
  resources: Array<{
    type: string
    interactions: string[]
    searchParams: Array<{ name: string; type: string | null }>
  }>
}

const text = (value: unknown): string | null => (typeof value === 'string' && value.trim() !== '' ? value : null)
const items = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])
const members = (value: unknown): Record<string, unknown> | null =>
  typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : null

/**
 * `GET /fhir/metadata`: the server's own CapabilityStatement, public (no credentials are sent).
 * Only what it states is summarised: values of the wrong type are dropped, and nothing is added.
 * It describes what the server reports; it is not evidence of conformance.
 */
export async function readCapabilityStatement(
  options: { signal?: AbortSignal; baseUrl?: string } = {},
): Promise<FhirCapabilitySummary> {
  const payload = record(await apiRequest('/fhir/metadata', { ...options, accept: 'fhir' }), 'capabilityStatement')
  if (payload.resourceType !== 'CapabilityStatement') fail('resourceType')
  const software = members(payload.software)
  const softwareName = text(software?.name)
  const softwareVersion = text(software?.version)
  const resources = items(payload.rest).flatMap((rest) =>
    items(members(rest)?.resource).flatMap((entry) => {
      const resource = members(entry)
      const type = text(resource?.type)
      if (!resource || !type) return []
      return [
        {
          type,
          interactions: items(resource.interaction).flatMap((interaction) => text(members(interaction)?.code) ?? []),
          searchParams: items(resource.searchParam).flatMap((param) => {
            const name = text(members(param)?.name)
            return name ? [{ name, type: text(members(param)?.type) }] : []
          }),
        },
      ]
    }),
  )
  return {
    title: text(payload.title),
    fhirVersion: text(payload.fhirVersion),
    software: softwareName ? [softwareName, softwareVersion].filter(Boolean).join(' ') : null,
    formats: items(payload.format).flatMap((format) => text(format) ?? []),
    resources,
  }
}
