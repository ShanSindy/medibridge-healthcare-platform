/**
 * The list shapes the backend actually returns. Nothing here invents a total.
 *
 * - `complete`: an unpaged response that holds every matching record (e.g. `GET /patients` with no
 *   paging parameters). Client-side paging (lib/pagination.ts) applies only to these.
 * - `page`: one server page from limit/offset. `total` is the backend's count when it sends one
 *   (`X-Total-Count`), otherwise `null`; then `mayHaveMore` is the only hint, and it is a hint:
 *   a full page may be followed by an empty one.
 *
 * FHIR searchset Bundles carry their own total and navigation links (see api/fhir.ts).
 */
import { fail } from './validate'

export type ListResult<T> =
  | { kind: 'complete'; items: T[] }
  | { kind: 'page'; items: T[]; limit: number; offset: number; total: number | null; mayHaveMore: boolean }

export interface PageRequest {
  /** 1–100 on every paged endpoint. */
  limit: number
  offset: number
}

export const MAX_PAGE_SIZE = 100

/** Throws before any request for a page size or offset the backend would reject. */
export function checkPageRequest({ limit, offset }: PageRequest): void {
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > MAX_PAGE_SIZE) {
    throw new RangeError(`limit must be an integer from 1 to ${MAX_PAGE_SIZE}`)
  }
  if (!Number.isSafeInteger(offset) || offset < 0) throw new RangeError('offset must be a non-negative integer')
}

/** `X-Total-Count` as a number, or `null` when absent. A present but malformed value is an invalid response. */
export function parseTotalCount(headers: Headers): number | null {
  const value = headers.get('X-Total-Count')
  if (value === null) return null
  if (!/^\d+$/.test(value.trim()) || !Number.isSafeInteger(Number(value))) fail('X-Total-Count')
  return Number(value)
}

/**
 * A server page. With a total, `mayHaveMore` is exact and the page must fit inside it; without
 * one, only a short page proves the end has been reached.
 */
export function serverPage<T>(items: T[], request: PageRequest, total: number | null): ListResult<T> {
  if (items.length > request.limit) fail('items')
  if (total !== null && items.length > 0 && request.offset + items.length > total) fail('X-Total-Count')
  const mayHaveMore = total === null ? items.length === request.limit : request.offset + items.length < total
  return { kind: 'page', items, limit: request.limit, offset: request.offset, total, mayHaveMore }
}
