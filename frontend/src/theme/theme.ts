/**
 * Theme preference: Light, Dark or System (follow the operating system).
 *
 * Only the preference itself is stored, in this browser's localStorage under THEME_STORAGE_KEY;
 * nothing about the user or their session. A missing, unreadable or unrecognised value means
 * System, and storage failures never throw. public/theme-init.js applies the same rules before
 * the first paint (it cannot import this module); src/theme/theme.test.ts checks that they agree.
 */
export type ThemePreference = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'medibridge.theme'
export const DARK_QUERY = '(prefers-color-scheme: dark)'
export const THEME_PREFERENCES: readonly ThemePreference[] = ['light', 'dark', 'system']

function isPreference(value: unknown): value is ThemePreference {
  return value === 'light' || value === 'dark' || value === 'system'
}

/** The browser's localStorage, or null where it cannot be reached. */
export function browserStorage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

export function readThemePreference(storage: Storage | null = browserStorage()): ThemePreference {
  try {
    const value = storage?.getItem(THEME_STORAGE_KEY)
    return isPreference(value) ? value : 'system'
  } catch {
    return 'system'
  }
}

/** Saves the preference; returns false (without throwing) when it cannot be stored. */
export function writeThemePreference(preference: ThemePreference, storage: Storage | null = browserStorage()): boolean {
  if (!storage) return false
  try {
    storage.setItem(THEME_STORAGE_KEY, preference)
    return true
  } catch {
    return false
  }
}

export function resolveTheme(preference: ThemePreference, prefersDark: boolean): ResolvedTheme {
  if (preference === 'system') return prefersDark ? 'dark' : 'light'
  return preference
}

export function systemPrefersDark(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches
}

/** Marks the document with the theme and matches the browser UI colour (theme-color) to its surface. */
export function applyTheme(theme: ResolvedTheme, root: HTMLElement = document.documentElement): void {
  root.dataset.theme = theme
  const meta = root.ownerDocument.querySelector('meta[name="theme-color"]')
  const surface = getComputedStyle(root).getPropertyValue('--color-surface').trim()
  if (meta && surface) meta.setAttribute('content', surface)
}

export function isThemePreference(value: unknown): value is ThemePreference {
  return isPreference(value)
}
