export interface PageSlice<T> {
  /** Rows on the current page. */
  rows: T[]
  /** The current page, clamped to 1…pageCount. */
  page: number
  pageCount: number
  /** 1-based index of the first and last row shown; 0 when there are no rows. */
  first: number
  last: number
  total: number
}

/**
 * Client-side paging of rows already loaded (presentation only; the API has no paging yet).
 * An out-of-range page, e.g. after a filter shrinks the list, is clamped to the last page.
 */
export function paginate<T>(rows: readonly T[], page: number, pageSize: number): PageSlice<T> {
  if (!Number.isInteger(pageSize) || pageSize < 1) throw new RangeError('pageSize must be a positive integer')
  const total = rows.length
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const current = Math.min(Math.max(1, Math.trunc(page) || 1), pageCount)
  const start = (current - 1) * pageSize
  const slice = rows.slice(start, start + pageSize)
  return {
    rows: slice,
    page: current,
    pageCount,
    first: total === 0 ? 0 : start + 1,
    last: start + slice.length,
    total,
  }
}
