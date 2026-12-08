/**
 * One request at a time for a view that is driven by user actions (search, next page, refresh).
 *
 * Starting a request aborts the previous one, and a result is applied only if it still belongs to
 * the latest request, so an answer that arrives late, or after unmount, can never replace newer
 * state. Cancellation is never shown as an error. `keep` leaves the current result on screen
 * (`busy`) while the next one loads; a failed load replaces it with the error.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { isCancellation } from '../../services/http'

export type Load<T> =
  | { status: 'loading' }
  | { status: 'error'; error: Error }
  | { status: 'success'; data: T }

export function useGuardedLoad<T>() {
  const [state, setState] = useState<Load<T>>({ status: 'loading' })
  const [busy, setBusy] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const ticket = useRef(0)

  useEffect(
    () => () => {
      ticket.current += 1
      controller.current?.abort()
    },
    [],
  )

  const run = useCallback((task: (signal: AbortSignal) => Promise<T>, keep = false) => {
    controller.current?.abort()
    const own = new AbortController()
    controller.current = own
    const mine = ++ticket.current
    setState((current) => (keep && current.status === 'success' ? current : { status: 'loading' }))
    setBusy(keep)
    task(own.signal).then(
      (data) => {
        if (mine !== ticket.current) return
        setState({ status: 'success', data })
        setBusy(false)
      },
      (error: unknown) => {
        if (mine !== ticket.current || isCancellation(error)) return
        setState({ status: 'error', error: error instanceof Error ? error : new Error('An unexpected error occurred.') })
        setBusy(false)
      },
    )
  }, [])

  return { state, busy, run }
}
