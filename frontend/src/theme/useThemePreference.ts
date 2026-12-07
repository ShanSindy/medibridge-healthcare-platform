import { useCallback, useSyncExternalStore } from 'react'
import {
  DARK_QUERY,
  THEME_STORAGE_KEY,
  applyTheme,
  readThemePreference,
  resolveTheme,
  systemPrefersDark,
  writeThemePreference,
  type ResolvedTheme,
  type ThemePreference,
} from './theme'

/*
 * One shared store for the theme preference, so every control (the header menu, Settings) shows
 * the same value. It listens to the operating-system preference and to changes made in other
 * tabs only while at least one component uses it.
 */
interface ThemeState {
  preference: ThemePreference
  resolved: ResolvedTheme
  /** False when the last choice could not be saved (it still applies until the page is reloaded). */
  persisted: boolean
}

let state: ThemeState | null = null
const listeners = new Set<() => void>()
let stopListening: (() => void) | null = null

function current(): ThemeState {
  if (!state) {
    const preference = readThemePreference()
    state = { preference, resolved: resolveTheme(preference, systemPrefersDark()), persisted: true }
  }
  return state
}

function update(next: Partial<ThemeState>) {
  const merged = { ...current(), ...next }
  merged.resolved = resolveTheme(merged.preference, systemPrefersDark())
  state = merged
  applyTheme(merged.resolved)
  for (const listener of listeners) listener()
}

function startListening(): () => void {
  const media = typeof window.matchMedia === 'function' ? window.matchMedia(DARK_QUERY) : null
  const onSystemChange = () => {
    if (current().preference === 'system') update({})
  }
  const onStorage = (event: StorageEvent) => {
    // key null: another tab cleared storage.
    if (event.key === THEME_STORAGE_KEY || event.key === null) update({ preference: readThemePreference() })
  }
  media?.addEventListener('change', onSystemChange)
  window.addEventListener('storage', onStorage)
  return () => {
    media?.removeEventListener('change', onSystemChange)
    window.removeEventListener('storage', onStorage)
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  if (!stopListening) {
    stopListening = startListening()
    update({}) // the OS preference may have changed since the page loaded
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0 && stopListening) {
      stopListening()
      stopListening = null
    }
  }
}

export function useThemePreference(): ThemeState & { setPreference: (preference: ThemePreference) => void } {
  const snapshot = useSyncExternalStore(subscribe, current, current)
  const setPreference = useCallback((preference: ThemePreference) => {
    update({ preference, persisted: writeThemePreference(preference) })
  }, [])
  return { ...snapshot, setPreference }
}
