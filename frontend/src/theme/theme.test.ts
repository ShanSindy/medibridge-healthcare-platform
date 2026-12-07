// @vitest-environment jsdom
/** Theme preference: storage handling, resolution, application and the pre-paint script's parity. */
import { afterEach, describe, expect, it } from 'vitest'
import {
  THEME_STORAGE_KEY,
  applyTheme,
  readThemePreference,
  resolveTheme,
  writeThemePreference,

} from './theme'
// The pre-paint script's source, as served from public/.
import initScriptSource from '../../public/theme-init.js?raw'

function memoryStorage(initial: Record<string, string> = {}): Storage {
  const data = new Map(Object.entries(initial))
  return {
    get length() {
      return data.size
    },
    clear: () => data.clear(),
    getItem: (key) => data.get(key) ?? null,
    key: (index) => [...data.keys()][index] ?? null,
    removeItem: (key) => void data.delete(key),
    setItem: (key, value) => void data.set(key, String(value)),
  }
}

/** Storage that throws on every access, as in some private-browsing modes or with storage blocked. */
const throwingStorage = new Proxy({} as Storage, {
  get() {
    throw new DOMException('denied', 'SecurityError')
  },
})

afterEach(() => {
  delete document.documentElement.dataset.theme
  document.documentElement.style.colorScheme = ''
})

describe('readThemePreference', () => {
  it.each(['light', 'dark', 'system'] as const)('returns the stored preference %s', (value) => {
    expect(readThemePreference(memoryStorage({ [THEME_STORAGE_KEY]: value }))).toBe(value)
  })

  it.each([null, '', 'blue', 'DARK', '"dark"', '{"theme":"dark"}'])('treats %j as System', (value) => {
    const storage = memoryStorage(value === null ? {} : { [THEME_STORAGE_KEY]: value })
    expect(readThemePreference(storage)).toBe('system')
  })

  it('treats unavailable or failing storage as System', () => {
    expect(readThemePreference(null)).toBe('system')
    expect(readThemePreference(throwingStorage)).toBe('system')
  })
})

describe('writeThemePreference', () => {
  it('stores only the preference under its own key', () => {
    const storage = memoryStorage()
    expect(writeThemePreference('dark', storage)).toBe(true)
    expect(storage.getItem(THEME_STORAGE_KEY)).toBe('dark')
    expect(storage.length).toBe(1)
  })

  it('reports failure instead of throwing when storage is unavailable', () => {
    expect(writeThemePreference('dark', throwingStorage)).toBe(false)
    expect(writeThemePreference('dark', null)).toBe(false)
  })
})

describe('resolveTheme', () => {
  it.each([
    ['light', false, 'light'],
    ['light', true, 'light'],
    ['dark', false, 'dark'],
    ['dark', true, 'dark'],
    ['system', false, 'light'],
    ['system', true, 'dark'],
  ] as const)('%s with OS dark=%s resolves to %s', (preference, prefersDark, expected) => {
    expect(resolveTheme(preference, prefersDark)).toBe(expected)
  })
})

describe('applyTheme', () => {
  it('marks the document with the resolved theme', () => {
    applyTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    applyTheme('light')
    expect(document.documentElement.dataset.theme).toBe('light')
  })
})

describe('public/theme-init.js (runs before the first paint)', () => {
  const source = initScriptSource

  function runInitScript(stored: string | null, prefersDark: boolean, storageFails = false): string | undefined {
    delete document.documentElement.dataset.theme
    const storage = storageFails ? throwingStorage : memoryStorage(stored === null ? {} : { [THEME_STORAGE_KEY]: stored })
    const matchMedia = (query: string) => ({ matches: query === '(prefers-color-scheme: dark)' && prefersDark })
    // The script only reads window.localStorage, window.matchMedia and document.documentElement.
    new Function('window', 'document', source)({ localStorage: storage, matchMedia }, document)
    return document.documentElement.dataset.theme
  }

  const cases: Array<[string | null, boolean]> = [
    ['light', true],
    ['dark', false],
    ['system', true],
    ['system', false],
    [null, true],
    ['corrupt', true],
    ['corrupt', false],
  ]

  it.each(cases)('stored %j with OS dark=%s matches the runtime module', (stored, prefersDark) => {
    const expected = resolveTheme(readThemePreference(memoryStorage(stored === null ? {} : { [THEME_STORAGE_KEY]: stored })), prefersDark)
    expect(runInitScript(stored, prefersDark)).toBe(expected)
  })

  it('falls back to the OS preference when storage throws', () => {
    expect(runInitScript(null, true, true)).toBe('dark')
    expect(runInitScript(null, false, true)).toBe('light')
  })

  it('contains no network access or dynamic code', () => {
    expect(source).not.toMatch(/fetch|XMLHttpRequest|import\(|eval|document\.write|innerHTML/)
  })
})
