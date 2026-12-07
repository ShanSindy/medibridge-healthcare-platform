// @vitest-environment jsdom
/** Demo-mode patient list paging: 20 rows a page, and a filter change returns to the first page. */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_SETTINGS } from '../services/settingsStore'
import { PatientsPage } from './PatientsPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'demo' as const,
}))

beforeEach(() => {
  // No artificial demo latency, so the synthetic list loads at once.
  window.localStorage.setItem(
    'medibridge.settings.v1',
    JSON.stringify({ ...DEFAULT_SETTINGS, demo: { latencyMs: 0, simulateFailure: false } }),
  )
})
afterEach(() => {
  cleanup()
  window.localStorage.clear()
})

const bodyRows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1)
const range = () => screen.getByRole('navigation', { name: 'patients pages' }).querySelector('[aria-live]')?.textContent

describe('Patients — paging', () => {
  it('shows 20 rows per page and moves between pages', async () => {
    render(<PatientsPage />)
    await screen.findByRole('table')
    expect(bodyRows()).toHaveLength(20)
    expect(range()).toMatch(/^1–20 of (\d+) patients · Page 1 of \d+$/)
    // The count above the table states the total, never that every row is shown.
    expect(screen.queryByText(/Showing/)).toBeNull()
    expect(screen.getByText((_, el) => el?.tagName === 'P' && /^\d+ patients$/.test(el.textContent ?? ''))).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(range()).toMatch(/^21–\d+ of \d+ patients · Page 2 of \d+$/)
    expect(bodyRows().length).toBeGreaterThan(0)
  })

  it('returns to the first page when the search changes', async () => {
    render(<PatientsPage />)
    await screen.findByRole('table')
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(range()).toMatch(/· Page 2 of 2$/)
    // Every synthetic MRN contains "1002", so the list keeps two pages: only a reset explains page 1.
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search patients' }), '1002')
    expect(range()).toMatch(/^1–20 of \d+ patients · Page 1 of 2$/)
    expect(bodyRows()).toHaveLength(20)
  })

  it('counts matches, not shown rows, when a filter narrows the list', async () => {
    render(<PatientsPage />)
    await screen.findByRole('table')
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Filter by gender' }), 'female')
    const count = screen.getByText((_, el) => el?.tagName === 'P' && /^\d+ of \d+ patients match$/.test(el.textContent ?? ''))
    const [matched, total] = (count.textContent ?? '').match(/\d+/g)!.map(Number)
    expect(matched).toBe(bodyRows().length)
    expect(matched).toBeLessThan(total)
    expect(screen.queryByRole('navigation', { name: 'patients pages' })).toBeNull()
  })
})
