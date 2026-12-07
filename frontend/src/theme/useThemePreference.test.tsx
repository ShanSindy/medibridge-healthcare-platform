// @vitest-environment jsdom
/** The shared theme preference: applying, persisting, following the OS under System and other tabs. */
import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Listener = (event: { matches: boolean }) => void
let osDark = false
let darkListeners: Listener[] = []

function setOsDark(value: boolean) {
  osDark = value
  for (const listener of darkListeners) listener({ matches: value })
}

beforeEach(() => {
  osDark = false
  darkListeners = []
  localStorage.clear()
  delete document.documentElement.dataset.theme
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      get matches() {
        return query === '(prefers-color-scheme: dark)' && osDark
      },
      addEventListener: (_: string, listener: Listener) => {
        if (query === '(prefers-color-scheme: dark)') darkListeners.push(listener)
      },
      removeEventListener: (_: string, listener: Listener) => {
        darkListeners = darkListeners.filter((item) => item !== listener)
      },
    })),
  )
  vi.resetModules() // a fresh store for every test
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function load() {
  return (await import('./useThemePreference')).useThemePreference
}

describe('useThemePreference', () => {
  it('starts from the stored preference and applies it', async () => {
    localStorage.setItem('medibridge.theme', 'dark')
    const { result } = renderHook(await load())
    expect(result.current.preference).toBe('dark')
    expect(result.current.resolved).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('defaults to System, following the operating system', async () => {
    osDark = true
    const { result } = renderHook(await load())
    expect(result.current.preference).toBe('system')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('applies and stores a new preference', async () => {
    const { result } = renderHook(await load())
    act(() => result.current.setPreference('dark'))
    expect(result.current.preference).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(localStorage.getItem('medibridge.theme')).toBe('dark')
  })

  it('follows an operating-system change only while the preference is System', async () => {
    const { result } = renderHook(await load())
    act(() => setOsDark(true))
    expect(result.current.resolved).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')

    act(() => result.current.setPreference('light'))
    act(() => setOsDark(false))
    act(() => setOsDark(true))
    expect(result.current.resolved).toBe('light')
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('keeps every user of the preference in step', async () => {
    const useThemePreference = await load()
    const first = renderHook(useThemePreference)
    const second = renderHook(useThemePreference)
    act(() => first.result.current.setPreference('dark'))
    expect(second.result.current.preference).toBe('dark')
  })

  it('follows a change made in another tab and ignores unrelated keys and invalid values', async () => {
    const { result } = renderHook(await load())
    act(() => {
      localStorage.setItem('medibridge.theme', 'dark')
      window.dispatchEvent(new StorageEvent('storage', { key: 'medibridge.theme', newValue: 'dark' }))
    })
    expect(result.current.preference).toBe('dark')

    act(() => {
      localStorage.setItem('other.key', 'light')
      window.dispatchEvent(new StorageEvent('storage', { key: 'other.key', newValue: 'light' }))
    })
    expect(result.current.preference).toBe('dark')

    act(() => {
      localStorage.setItem('medibridge.theme', 'neon')
      window.dispatchEvent(new StorageEvent('storage', { key: 'medibridge.theme', newValue: 'neon' }))
    })
    expect(result.current.preference).toBe('system')
  })

  it('still applies the choice for this session when it cannot be stored', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota', 'QuotaExceededError')
    })
    const { result } = renderHook(await load())
    act(() => result.current.setPreference('dark'))
    expect(result.current.preference).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(result.current.persisted).toBe(false)
    setItem.mockRestore()
  })

  it('stops listening to the operating system when no component uses it', async () => {
    const { unmount } = renderHook(await load())
    expect(darkListeners).toHaveLength(1)
    unmount()
    expect(darkListeners).toHaveLength(0)
  })
})
