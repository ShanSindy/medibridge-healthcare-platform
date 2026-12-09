// @vitest-environment jsdom
/** API mode has no synthetic appointments: without a session the page shows nothing and requests nothing. */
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

it('shows no schedule and makes no request in API mode without a session', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  render(<AppointmentsPage />)

  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('region', { name: 'Appointments' })).toBeNull()
  expect(document.body.textContent).not.toMatch(/DEMO-|synthetic demo/i)
  expect(fetchMock).not.toHaveBeenCalled()
})
