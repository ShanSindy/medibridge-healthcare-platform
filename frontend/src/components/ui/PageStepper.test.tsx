// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { PageStepper } from './PageStepper'

afterEach(cleanup)

const base = { noun: 'events', first: 51, last: 100, hasPrevious: true, hasNext: true, onPrevious: vi.fn(), onNext: vi.fn() }

describe('PageStepper', () => {
  it('states the visible range without claiming a total', () => {
    render(<PageStepper {...base} />)
    expect(screen.getByText(/51–100/).textContent).toBe('51–100')
    expect(screen.getByRole('navigation', { name: 'events pages' }).textContent).not.toMatch(/\bof\b/)
  })

  it('moves in both directions', async () => {
    const onPrevious = vi.fn()
    const onNext = vi.fn()
    render(<PageStepper {...base} onPrevious={onPrevious} onNext={onNext} />)
    await userEvent.click(screen.getByRole('button', { name: /Previous/ }))
    await userEvent.click(screen.getByRole('button', { name: /Next/ }))
    expect(onPrevious).toHaveBeenCalledTimes(1)
    expect(onNext).toHaveBeenCalledTimes(1)
  })

  it('keeps an unavailable direction focusable but inert, and an available one enabled', async () => {
    const onPrevious = vi.fn()
    render(<PageStepper {...base} first={1} hasPrevious={false} onPrevious={onPrevious} />)
    const previous = screen.getByRole('button', { name: /Previous/ })
    expect(previous.getAttribute('aria-disabled')).toBe('true')
    await userEvent.click(previous)
    expect(onPrevious).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /Next/ }).getAttribute('aria-disabled')).toBeNull()
  })

  it('renders nothing when there is a single page', () => {
    const { container } = render(<PageStepper {...base} first={1} last={7} hasPrevious={false} hasNext={false} />)
    expect(container.innerHTML).toBe('')
  })

  it('can leave announcements to a separate status line', () => {
    render(<PageStepper {...base} announce={false} />)
    expect(screen.getByText(/51–100/).closest('p')?.getAttribute('aria-live')).toBeNull()
  })

  it('has no accessibility violations', async () => {
    const { container } = render(<PageStepper {...base} />)
    const results = await axe(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations).toEqual([])
  })
})
