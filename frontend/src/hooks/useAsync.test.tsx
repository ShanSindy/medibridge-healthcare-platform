// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../services/http'
import { useAsync } from './useAsync'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

afterEach(() => {
  cleanup()
})

describe('useAsync', () => {
  it('passes a signal and aborts it on unmount', async () => {
    let signal: AbortSignal | undefined
    const fetcher = (given: AbortSignal) => {
      signal = given
      return new Promise<string>(() => {})
    }
    const { unmount } = renderHook(() => useAsync(fetcher))
    expect(signal?.aborted).toBe(false)
    unmount()
    expect(signal?.aborted).toBe(true)
  })

  it('ignores an older response that arrives after a newer one (out of order)', async () => {
    const first = deferred<string>()
    const second = deferred<string>()
    const signals: AbortSignal[] = []
    const fetchers = [first, second].map((reply) => (signal: AbortSignal) => {
      signals.push(signal)
      return reply.promise
    })
    const { result, rerender } = renderHook(({ fetcher }) => useAsync(fetcher), {
      initialProps: { fetcher: fetchers[0] },
    })

    rerender({ fetcher: fetchers[1] })
    expect(signals[0].aborted).toBe(true)
    await act(async () => second.resolve('newer'))
    await act(async () => first.resolve('older'))

    expect(result.current.state).toEqual({ status: 'success', data: 'newer' })
  })

  it('never shows a cancellation as an error', async () => {
    const reply = deferred<string>()
    const { result } = renderHook(() => useAsync(() => reply.promise))
    await act(async () => reply.reject(new ApiError('cancelled', 'The request was cancelled.')))
    expect(result.current.state).toEqual({ status: 'loading' })
  })

  it('shows a real failure, and reload clears it and refetches', async () => {
    const fetcher = vi.fn().mockRejectedValueOnce(new ApiError('server', 'Synthetic failure', 500)).mockResolvedValue('ok')
    const { result } = renderHook(() => useAsync(fetcher))
    await waitFor(() => expect(result.current.state.status).toBe('error'))

    act(() => result.current.reload())
    await waitFor(() => expect(result.current.state).toEqual({ status: 'success', data: 'ok' }))
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('aborts an in-flight refresh when another starts, and keeps data on screen meanwhile', async () => {
    const replies = [deferred<string>(), deferred<string>(), deferred<string>()]
    const signals: AbortSignal[] = []
    let call = 0
    const fetcher = (signal: AbortSignal) => {
      signals.push(signal)
      return replies[call++].promise
    }
    const { result } = renderHook(() => useAsync(fetcher))
    await act(async () => replies[0].resolve('first'))

    act(() => result.current.refresh())
    act(() => result.current.refresh())
    expect(signals[1].aborted).toBe(true)
    expect(result.current.state).toEqual({ status: 'success', data: 'first' })

    await act(async () => replies[1].resolve('stale'))
    await act(async () => replies[2].resolve('latest'))
    expect(result.current.state).toEqual({ status: 'success', data: 'latest' })
    expect(result.current.refreshing).toBe(false)
  })
})
