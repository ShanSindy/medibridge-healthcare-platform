// @vitest-environment jsdom
/**
 * The application shell in demo mode: page header and action region, the navigation drawer's
 * focus management and dismissal. CSS breakpoints are not applied in jsdom, so which navigation
 * is visible at which width is verified in a real browser instead.
 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { AppShell } from './AppShell'
import { PageActions } from './PageHeader'

vi.mock(import('../../config/api'), async (importOriginal) => ({
  ...(await importOriginal()),
  DATA_SOURCE: 'demo' as const,
}))

let mediaListener: ((event: MediaQueryListEvent) => void) | undefined
beforeEach(() => {
  mediaListener = undefined
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({
      matches: false,
      addEventListener: (_: string, listener: (event: MediaQueryListEvent) => void) => {
        mediaListener = listener
      },
      removeEventListener: vi.fn(),
    })),
  )
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
})
afterEach(() => {
  cleanup()
  document.body.style.overflow = ''
})

function renderShell() {
  render(
    <AppShell currentPath="/patients" section="Clinical" pageLabel="Patients" title="Patients" description="Synthetic list.">
      <PageActions>
        <button>Export</button>
      </PageActions>
      <p>Page body</p>
    </AppShell>,
  )
  return screen.getByRole('button', { name: 'Open navigation menu' })
}

async function openDrawer() {
  const menuButton = renderShell()
  await userEvent.click(menuButton)
  return { menuButton, drawer: screen.getByRole('dialog', { name: 'Navigation menu' }) }
}

describe('AppShell — page header', () => {
  it('labels main with the page title and renders page actions in the header region', () => {
    renderShell()
    const main = screen.getByRole('main', { name: 'Patients' })
    const heading = within(main).getByRole('heading', { level: 1, name: 'Patients' })
    const action = within(main).getByRole('button', { name: 'Export' })
    // The action sits in the header row beside the title, before the page body.
    expect(heading.closest('.mb-6')?.contains(action)).toBe(true)
    expect(action.compareDocumentPosition(screen.getByText('Page body')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('marks the current page in the primary navigation', () => {
    renderShell()
    const nav = screen.getByRole('navigation', { name: 'Primary' })
    const current = within(nav).getAllByRole('link').filter((link) => link.getAttribute('aria-current') === 'page')
    expect(current).toHaveLength(1)
    expect(current[0].textContent).toContain('Patients')
  })

  it('shows demo mode without a fabricated signed-in user', () => {
    renderShell()
    const banner = screen.getByRole('banner')
    expect(banner.textContent).toContain('Demo data')
    expect(within(banner).queryByRole('button', { name: /Sign out/ })).toBeNull()
  })

  it('has no automatically detectable violations', async () => {
    renderShell()
    const results = await axe(document.body, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})

describe('AppShell — navigation drawer', () => {
  it('opens as a modal dialog with focus on its close button and the page scroll locked', async () => {
    const { menuButton, drawer } = await openDrawer()
    expect(drawer.getAttribute('aria-modal')).toBe('true')
    expect(menuButton.getAttribute('aria-expanded')).toBe('true')
    expect(document.activeElement).toBe(within(drawer).getByRole('button', { name: 'Close navigation menu' }))
    expect(document.body.style.overflow).toBe('hidden')
  })

  it('keeps Tab and Shift+Tab inside the drawer', async () => {
    const { drawer } = await openDrawer()
    const close = within(drawer).getByRole('button', { name: 'Close navigation menu' })
    const links = within(drawer).getAllByRole('link')
    const last = links[links.length - 1]

    last.focus()
    await userEvent.tab()
    expect(document.activeElement).toBe(close)
    await userEvent.tab({ shift: true })
    expect(document.activeElement).toBe(last)
  })

  it.each([
    ['Escape', async () => userEvent.keyboard('{Escape}')],
    ['the close button', async () => userEvent.click(screen.getByRole('button', { name: 'Close navigation menu' }))],
    ['the backdrop', async () => fireEvent.click(screen.getByRole('dialog').firstElementChild!)],
  ])('closes with %s, restores page scroll and returns focus to the menu button', async (_, dismiss) => {
    const { menuButton } = await openDrawer()
    await dismiss()
    expect(screen.queryByRole('dialog', { name: 'Navigation menu' })).toBeNull()
    expect(menuButton.getAttribute('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(menuButton)
    expect(document.body.style.overflow).toBe('')
  })

  it('closes when a destination is chosen, leaving focus to the page change', async () => {
    const { menuButton, drawer } = await openDrawer()
    await userEvent.click(within(drawer).getByRole('link', { name: /Providers/ }))
    expect(screen.queryByRole('dialog', { name: 'Navigation menu' })).toBeNull()
    expect(document.activeElement).not.toBe(menuButton)
  })

  it('closes when the viewport grows to the desktop layout', async () => {
    await openDrawer()
    act(() => mediaListener?.({ matches: true } as MediaQueryListEvent))
    expect(screen.queryByRole('dialog', { name: 'Navigation menu' })).toBeNull()
  })
})
