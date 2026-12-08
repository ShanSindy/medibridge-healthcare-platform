/**
 * State for a server-searched, server-paged directory (API mode).
 *
 * - Every request is one page (`limit`/`offset`), so the complete directory is never downloaded.
 * - Typing is debounced; `searchNow` (Enter) applies at once. A new search starts from page 1.
 * - Each search, page change or refresh replaces the request; `useAsync` aborts the superseded one
 *   and ignores its response, so an out-of-order answer never replaces newer results.
 * - A page past the end (the total shrank, e.g. records removed elsewhere) falls back to the last page.
 *
 * `empty` and `search` must be stable (module-level values).
 */
import { useCallback, useEffect, useState } from 'react'
import type { ListResult, PageRequest } from '../api/pagination'
import { isApiError } from '../services/http'
import { useAsync } from './useAsync'

export const SEARCH_DELAY_MS = 300

export type DirectorySearch<F, T> = (filters: F, page: PageRequest, signal: AbortSignal) => Promise<ListResult<T>>

export interface DirectoryPage<T> {
  /** The search and page this result belongs to, to tell a current result from a superseded one. */
  key: string
  result: ListResult<T>
}

type Filters<F> = Record<keyof F, string>

const trimmed = <F extends Filters<F>>(filters: F) =>
  (Object.keys(filters) as Array<keyof F>).map((name) => filters[name].trim())
const hasAny = <F extends Filters<F>>(filters: F) => trimmed(filters).some((value) => value !== '')
const same = <F extends Filters<F>>(a: F, b: F) => JSON.stringify(trimmed(a)) === JSON.stringify(trimmed(b))

export function useServerDirectory<F extends Filters<F>, T>(empty: F, pageSize: number, search: DirectorySearch<F, T>) {
  const [draft, setDraft] = useState<F>(empty)
  const [applied, setApplied] = useState<F>(empty)
  const [page, setPage] = useState(1)

  // Debounce typing; an unchanged search (e.g. only spaces added) sends nothing new.
  useEffect(() => {
    if (same(draft, applied)) return
    const timer = setTimeout(() => {
      setApplied(draft)
      setPage(1)
    }, SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [draft, applied])

  const key = JSON.stringify([...trimmed(applied), page])
  const fetchPage = useCallback(
    async (signal: AbortSignal): Promise<DirectoryPage<T>> => {
      const at = (offset: number) => search(applied, { limit: pageSize, offset }, signal)
      let result = await at((page - 1) * pageSize)
      if (result.kind === 'page' && result.items.length === 0 && result.offset > 0 && result.total) {
        result = await at((Math.ceil(result.total / pageSize) - 1) * pageSize)
      }
      return { key, result }
    },
    // `key` captures applied and page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, pageSize, search],
  )
  const list = useAsync(fetchPage)
  const loaded = list.state.status === 'success' ? list.state.data : null

  const setField = useCallback((name: keyof F, value: string) => {
    setDraft((current) => ({ ...current, [name]: value }))
  }, [])

  const searchNow = useCallback(() => {
    setApplied(draft)
    setPage(1)
  }, [draft])

  const clear = useCallback(() => {
    setDraft(empty)
    setApplied(empty)
    setPage(1)
  }, [empty])

  return {
    draft,
    setField,
    searchNow,
    clear,
    setPage,
    list,
    /** The current page result, or null while there is none. */
    result: loaded?.result.kind === 'page' ? loaded.result : null,
    /** Results on screen belong to an earlier search or page, or a refresh is running. */
    updating: (loaded !== null && loaded.key !== key) || list.refreshing,
    /** The server refused the role (403). */
    forbidden: list.state.status === 'error' && isApiError(list.state.error, 'forbidden'),
    /** A search is applied (not just typed). */
    searched: hasAny(applied),
    /** Something is typed or applied, so clearing would change the view. */
    canClear: hasAny(draft) || hasAny(applied),
  }
}
