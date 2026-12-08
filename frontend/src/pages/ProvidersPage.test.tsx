// @vitest-environment jsdom
/** Demo-mode provider directory: synthetic records, labelled as such, filtered in the browser, no network. */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_SETTINGS } from '../services/settingsStore'
import { installDialogStub } from '../test/dialogStub'
import { ProvidersPage } from './ProvidersPage'

vi.mock(import('../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'demo' as const,
}))

let restoreDialog: () => void
const fetchMock = vi.fn()

beforeEach(() => {
  restoreDialog = installDialogStub()
  vi.stubGlobal('fetch', fetchMock)
  // No artificial demo latency, so the synthetic list loads at once.
  window.localStorage.setItem(
    'medibridge.settings.v1',
    JSON.stringify({ ...DEFAULT_SETTINGS, demo: { latencyMs: 0, simulateFailure: false } }),
  )
})
afterEach(() => {
  cleanup()
  window.localStorage.clear()
  vi.unstubAllGlobals()
  fetchMock.mockReset()
  restoreDialog()
})

const list = () => screen.getByRole('list', { name: 'Providers (synthetic demo data)' })

describe('Providers — demo mode', () => {
  it('shows the synthetic directory, labelled as demo data, without any network request', async () => {
    render(<ProvidersPage />)
    await screen.findByRole('list', { name: 'Providers (synthetic demo data)' })
    expect(within(list()).getAllByRole('article').length).toBeGreaterThan(1)
    expect(screen.getAllByText(/demo/i).length).toBeGreaterThan(0)
    expect(screen.queryByText('Live API data')).toBeNull()
    expect(screen.queryByRole('search')).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('filters the synthetic records in the browser and opens their details', async () => {
    render(<ProvidersPage />)
    await screen.findByRole('list', { name: 'Providers (synthetic demo data)' })
    await userEvent.type(screen.getByLabelText('Search providers'), 'Whitaker')
    await within(list()).findByRole('heading', { name: 'Dr. James Whitaker' })
    expect(within(list()).getAllByRole('article')).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'View details for Dr. James Whitaker' }))
    const dialog = await screen.findByRole('dialog', { name: 'Dr. James Whitaker' })
    expect(await within(dialog).findByText('Internal Medicine')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
