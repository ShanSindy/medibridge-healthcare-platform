// @vitest-environment jsdom
/** API mode has no synthetic appointments: the page says the schedule is not connected and requests nothing. */
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AppointmentsPage } from './AppointmentsPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'api' as const,
}))

afterEach(() => {
  cleanup()
})

it('shows an honest unavailable state in API mode, with no records and no request', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  render(<AppointmentsPage />)

  expect(screen.getByRole('heading', { name: 'Appointment schedule not available' })).toBeTruthy()
  expect(screen.getByText(/does not read them from the API yet/)).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
  expect(document.body.textContent).not.toMatch(/DEMO-|synthetic demo/i)
  expect(fetchMock).not.toHaveBeenCalled()
})
