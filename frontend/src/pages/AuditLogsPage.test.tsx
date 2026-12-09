// @vitest-environment jsdom
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { AuditLogsPage } from './AuditLogsPage'

afterEach(cleanup)

describe('AuditLogsPage', () => {
  it('makes the horizontally scrollable table region reachable by keyboard', () => {
    render(<AuditLogsPage />)
    const region = screen.getByRole('region', { name: 'Audit events (demo mode: none loaded)' })
    expect(region.getAttribute('tabindex')).toBe('0')
    expect(region.contains(screen.getByRole('table'))).toBe(true)
  })
})

describe('AuditLogsPage — presentation', () => {
  it('names the table columns in reading order', () => {
    render(<AuditLogsPage />)
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent)
    expect(headers).toEqual(['Time', 'User', 'Action', 'Resource', 'Outcome'])
  })

  it('shows how outcomes will appear, in words with an icon, and fabricates no events', () => {
    render(<AuditLogsPage />)
    const outcomes = screen.getByRole('list', { name: 'Outcome values' })
    expect(within(outcomes).getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Success', 'Failure'])
    // Only the header row and the empty state: no example events.
    expect(screen.getAllByRole('row')).toHaveLength(2)
    expect(screen.getByText('No audit events to display')).toBeTruthy()
  })
})
