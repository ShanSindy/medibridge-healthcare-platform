import { useCallback, useEffect, useState } from 'react'
import { isCancellation } from '../services/http'

export type AsyncState<T> =
  | { status: 'loading' }
  | { status: 'error'; error: Error }
  | { status: 'success'; data: T }

/**
 * Runs an async fetcher on mount and exposes loading / error / success state.
 *
 * `fetcher` receives an `AbortSignal` and must be referentially stable (a module-level function
 * or a memoised callback); changing it triggers a refetch. When a newer fetch starts, or the
 * component unmounts, the previous signal is aborted and its result is ignored whatever it is,
 * so an out-of-order response can never overwrite newer state. Cancellation is never shown as
 * an error. Aborting is an optimisation; the ignore-stale guard is what guarantees correctness.
 *
 * `reload` clears the view back to the loading state (used by "Try again").
 * `refresh` refetches in the background and keeps the current data on screen
 * until the new result arrives; a failed refresh surfaces as the error state.
 */
export function useAsync<T>(fetcher: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<AsyncState<T>>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [refreshing, setRefreshing] = useState(false)
  const [lastSuccessAt, setLastSuccessAt] = useState<number | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    let current = true

    fetcher(controller.signal).then(
      (data) => {
        if (!current) return
        setState({ status: 'success', data })
        setLastSuccessAt(Date.now())
        setRefreshing(false)
      },
      (error: unknown) => {
        if (!current || isCancellation(error)) return
        setState({
          status: 'error',
          error: error instanceof Error ? error : new Error('An unexpected error occurred.'),
        })
        setRefreshing(false)
      },
    )

    return () => {
      current = false
      controller.abort()
    }
  }, [fetcher, attempt])

  const reload = useCallback(() => {
    setState({ status: 'loading' })
    setAttempt((value) => value + 1)
  }, [])

  const refresh = useCallback(() => {
    setRefreshing(true)
    setAttempt((value) => value + 1)
  }, [])

  return { state, reload, refresh, refreshing, lastSuccessAt }
}
