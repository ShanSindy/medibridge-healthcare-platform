// @vitest-environment jsdom
/**
 * The application shell in API mode: the top bar and the sidebar note say which pages read live
 * data. Every page the dashboard connects to the backend must be named, nothing may still claim
 * to be "not connected", and the note must say that access follows the signed-in role.
 */
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppShell } from './AppShell'

vi.mock(import('../../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

const CONNECTED_PAGES = ['Dashboard', 'Patients', 'Providers', 'Appointments', 'FHIR Explorer', 'HL7 Integration', 'Audit Logs']

beforeEach(() => {
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  )
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
})
afterEach(cleanup)

function renderShell() {
  render(
    <AppShell currentPath="/patients" section="Clinical" pageLabel="Patients" title="Patients">
      <p>Page body</p>
    </AppShell>,
  )
}

describe('AppShell — API mode connectivity copy', () => {
  it('names every connected page in the top bar and says nothing is "not connected yet"', () => {
    renderShell()
    const banner = screen.getByRole('banner')
    // The badge uses short names to fit the header; the sidebar note below uses the full page names.
    for (const page of ['Dashboard', 'Patients', 'Providers', 'Appointments', 'FHIR', 'HL7', 'Audit']) {
      expect(banner.textContent).toContain(page)
    }
    expect(banner.textContent).not.toMatch(/not connected/i)
    expect(banner.textContent).not.toContain('Other pages')
  })

  it('names every connected page in the sidebar note and says access follows the role', () => {
    renderShell()
    const note = screen.getAllByText('API mode', { selector: 'p' })[0].parentElement as HTMLElement
    for (const page of CONNECTED_PAGES) expect(within(note).getByText(new RegExp(page))).toBeTruthy()
    expect(note.textContent).toMatch(/role/i)
    expect(note.textContent).not.toMatch(/not\s+connected/i)
  })
})
