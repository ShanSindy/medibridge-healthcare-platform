// @vitest-environment jsdom
/** Demo dashboard: the providers-by-specialty summary lists every specialty with its provider count. */
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { demoProviders as DEMO_PROVIDERS } from '../data/demo/providers'
import { OverviewPage } from './OverviewPage'

vi.mock(import('../config/api'), async (importOriginal) => ({ ...(await importOriginal()), DATA_SOURCE: 'demo' as const }))

afterEach(cleanup)

describe('Demo dashboard — providers by specialty', () => {
  it('lists each specialty once with its provider count', async () => {
    render(<OverviewPage />)
    const list = await screen.findByRole('list', { name: 'Providers by specialty' }, { timeout: 3000 })
    const items = within(list).getAllByRole('listitem')
    const specialties = new Set(DEMO_PROVIDERS.map((provider) => provider.specialty))
    expect(items).toHaveLength(specialties.size)
    const counted = items.reduce((sum, item) => sum + Number(item.querySelector('[data-count]')?.textContent), 0)
    expect(counted).toBe(DEMO_PROVIDERS.length)
    for (const item of items) expect(specialties.has(item.querySelector('[data-label]')?.textContent ?? '')).toBe(true)
  })
})

describe('Demo dashboard — layout', () => {
  it('shows system status once, in the column beside the activity feed', async () => {
    render(<OverviewPage />)
    const activity = await screen.findByRole('region', { name: 'Recent activity' }, { timeout: 3000 })
    const status = await screen.findByRole('region', { name: 'System status' })
    expect(screen.getAllByRole('region', { name: 'System status' })).toHaveLength(1)
    // Same row: the status card sits in the column next to the feed, with Integration readiness above it.
    const row = activity.parentElement!
    expect(row.contains(status)).toBe(true)
    expect(status.parentElement!.contains(screen.getByRole('region', { name: 'Integration readiness' }))).toBe(true)
  })
})
