import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { IconButton } from '../ui/Button'
import { PageHeader } from './PageHeader'
import { SidebarNav } from './SidebarNav'
import { Topbar } from './Topbar'
import { cx } from '../../lib/cx'
import type { PageLayout } from '../../routes'

interface AppShellProps {
  currentPath: string
  section: string
  pageLabel: string
  title: string
  description?: string
  /** The main column's cap: narrow 64 rem (forms), standard 96 rem, wide 120 rem (dense pages). */
  layout?: PageLayout
  children: ReactNode
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
const MAIN_WIDTH: Record<PageLayout, string> = {
  narrow: 'max-w-[64rem]',
  standard: 'max-w-[96rem]',
  wide: 'max-w-[120rem]',
}

/** Width from which the full sidebar is shown (Tailwind lg). */
const DESKTOP_QUERY = '(min-width: 64rem)'

/**
 * Layout: below md a menu button opens the navigation drawer; from md an icon rail is always
 * visible (the drawer stays available for labels); from lg the full sidebar replaces both.
 */
export function AppShell({ currentPath, section, pageLabel, title, description, layout = 'standard', children }: AppShellProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  const menuButtonRef = useRef<HTMLButtonElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const mainRef = useRef<HTMLElement>(null)
  const previousPath = useRef(currentPath)

  // Move focus to the main region after client-side navigation so keyboard
  // and screen-reader users land on the new page content. Comparing paths
  // (rather than a "first render" flag) stays correct under StrictMode.
  useEffect(() => {
    if (previousPath.current === currentPath) return
    previousPath.current = currentPath
    mainRef.current?.focus()
    window.scrollTo({ top: 0 })
  }, [currentPath])

  const closeMenu = useCallback((restoreFocus: boolean) => {
    setMenuOpen(false)
    if (restoreFocus) menuButtonRef.current?.focus()
  }, [])

  // While the drawer is open: focus it, lock page scroll, close on Escape.
  useEffect(() => {
    if (!menuOpen) return
    closeButtonRef.current?.focus()
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') closeMenu(true)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [menuOpen, closeMenu])

  // Close the drawer if the viewport grows to the desktop layout.
  useEffect(() => {
    const query = window.matchMedia(DESKTOP_QUERY)
    const onChange = (event: MediaQueryListEvent) => {
      if (event.matches) setMenuOpen(false)
    }
    query.addEventListener('change', onChange)
    return () => query.removeEventListener('change', onChange)
  }, [])

  // Keep Tab focus inside the open drawer.
  const trapFocus = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Tab') return
    const focusable = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE))
    if (focusable.length === 0) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  return (
    <div className="min-h-screen">
      {/* A button (not an anchor) so the skip link does not change the hash route. */}
      <button
        type="button"
        onClick={() => mainRef.current?.focus()}
        className="sr-only z-50 rounded-control bg-surface px-4 py-2 text-sm font-medium text-ink shadow-raised focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to main content
      </button>

      {/* Persistent navigation: an icon rail from md, the full sidebar from lg (one nav element). */}
      <aside className="fixed inset-y-0 left-0 z-20 hidden w-rail border-r border-line bg-surface md:block lg:w-sidebar">
        <SidebarNav currentPath={currentPath} variant="responsive" />
      </aside>

      {/* Navigation drawer (below lg). */}
      {menuOpen && (
        <div
          id="mobile-navigation"
          role="dialog"
          aria-modal="true"
          aria-label="Navigation menu"
          className="fixed inset-0 z-40 lg:hidden"
          onKeyDown={trapFocus}
        >
          <div aria-hidden="true" className="absolute inset-0 bg-overlay" onClick={() => closeMenu(true)} />
          <div className="relative flex h-full w-72 max-w-[85vw] flex-col bg-surface shadow-overlay">
            <IconButton
              ref={closeButtonRef}
              icon="close"
              label="Close navigation menu"
              onClick={() => closeMenu(true)}
              className="absolute top-3 right-3 z-10"
            />
            <SidebarNav currentPath={currentPath} onNavigate={() => closeMenu(false)} />
          </div>
        </div>
      )}

      <div className="md:pl-rail lg:pl-sidebar">
        <Topbar
          section={section}
          pageLabel={pageLabel}
          menuOpen={menuOpen}
          onOpenMenu={() => setMenuOpen(true)}
          menuButtonRef={menuButtonRef}
        />
        <main
          ref={mainRef}
          id="main-content"
          tabIndex={-1}
          aria-labelledby="page-title"
          data-layout={layout}
          // Left-aligned, not centred, so every page title starts at the same place as the breadcrumb.
          className={cx('w-full px-4 py-6 focus:outline-hidden sm:px-6 sm:py-8 lg:px-8', MAIN_WIDTH[layout])}
        >
          <PageHeader title={title} description={description}>
            {children}
          </PageHeader>
        </main>
      </div>
    </div>
  )
}
