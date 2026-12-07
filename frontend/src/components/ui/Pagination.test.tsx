// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { Pagination } from './Pagination'

afterEach(cleanup)

const middle = { page: 2, pageCount: 3, first: 21, last: 40, total: 45 }

describe('Pagination', () => {
  it('renders nothing when every row fits on one page', () => {
    const { container } = render(
      <Pagination slice={{ page: 1, pageCount: 1, first: 1, last: 5, total: 5 }} noun="patients" onPageChange={vi.fn()} />,
    )
    expect(container.innerHTML).toBe('')
  })

  it('names the navigation and announces the visible range politely', () => {
    render(<Pagination slice={middle} noun="patients" onPageChange={vi.fn()} />)
    const nav = screen.getByRole('navigation', { name: 'patients pages' })
    const live = nav.querySelector('[aria-live="polite"]')
    expect(live?.textContent).toBe('21–40 of 45 patients · Page 2 of 3')
  })

  it('moves to the previous and next page', async () => {
    const onPageChange = vi.fn()
    render(<Pagination slice={middle} noun="patients" onPageChange={onPageChange} />)
    await userEvent.click(screen.getByRole('button', { name: 'Previous' }))
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(onPageChange.mock.calls).toEqual([[1], [3]])
  })

  it('keeps the boundary buttons focusable but inert and marked aria-disabled', async () => {
    const onPageChange = vi.fn()
    const { rerender } = render(
      <Pagination slice={{ ...middle, page: 1, first: 1, last: 20 }} noun="patients" onPageChange={onPageChange} />,
    )
    const previous = screen.getByRole('button', { name: 'Previous' })
    expect(previous.getAttribute('aria-disabled')).toBe('true')
    expect((previous as HTMLButtonElement).disabled).toBe(false)
    await userEvent.click(previous)

    rerender(<Pagination slice={{ ...middle, page: 3, first: 41, last: 45 }} noun="patients" onPageChange={onPageChange} />)
    const next = screen.getByRole('button', { name: 'Next' })
    expect(next.getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(next)
    expect(onPageChange).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Previous' }).hasAttribute('aria-disabled')).toBe(false)
  })

  it('has no automatically detectable violations', async () => {
    const { container } = render(<Pagination slice={middle} noun="patients" onPageChange={vi.fn()} />)
    const results = await axe(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})
