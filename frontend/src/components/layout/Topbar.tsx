import type { RefObject } from 'react'
import { DATA_SOURCE } from '../../config/api'
import { useAuthSession } from '../../hooks/useAuthSession'
import { signOut } from '../../services/auth'
import { RoleBadge } from '../auth/RoleBadge'
import { Badge } from '../ui/Badge'
import { Button, IconButton } from '../ui/Button'
import { Icon } from '../ui/Icon'
import { Avatar } from '../ui/Misc'
import { BrandMark } from './Brand'

interface TopbarProps {
  section: string
  pageLabel: string
  onOpenMenu: () => void
  menuOpen: boolean
  menuButtonRef: RefObject<HTMLButtonElement | null>
}

export function Topbar({ section, pageLabel, onOpenMenu, menuOpen, menuButtonRef }: TopbarProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-line bg-surface">
      <div className="flex h-header items-center gap-3 px-4 sm:px-6 lg:px-8">
        <IconButton
          ref={menuButtonRef}
          icon="menu"
          label="Open navigation menu"
          onClick={onOpenMenu}
          aria-expanded={menuOpen}
          aria-controls="mobile-navigation"
          className="-ml-2 lg:hidden"
        />

        <BrandMark className="hidden size-7 sm:block md:hidden" />

        <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
          <ol className="flex items-center gap-1.5 text-sm">
            <li className="hidden text-ink-muted sm:block">{section}</li>
            <li aria-hidden="true" className="hidden text-line-strong sm:block">
              /
            </li>
            <li aria-current="page" className="truncate font-medium text-ink">
              {pageLabel}
            </li>
          </ol>
        </nav>

        <div className="flex items-center gap-2 sm:gap-3">
          {DATA_SOURCE === 'api' ? <ApiModeStatus /> : <DemoModeStatus />}
        </div>
      </div>
    </header>
  )
}

function DemoModeStatus() {
  return (
    <>
      <Badge tone="warning" icon>
        <span className="hidden md:inline">Demo data · Not connected to API</span>
        <span className="md:hidden">Demo</span>
      </Badge>
      <p className="hidden border-l border-line pl-3 text-sm text-ink-muted xl:block">Sign-in is not used in demo mode</p>
    </>
  )
}

/** API mode: the Dashboard, Patients and Providers read live data; the other pages are not connected yet. */
function ApiModeStatus() {
  const { session } = useAuthSession()
  const user = session?.user ?? null

  return (
    <>
      <Badge tone="brand" icon className="max-xl:hidden">
        Live API: Dashboard, Patients, Providers · Other pages: not connected yet
      </Badge>
      <Badge tone="brand" icon className="xl:hidden">
        API mode
      </Badge>
      <div className="flex items-center gap-2.5 border-l border-line pl-3">
        {session ? (
          <>
            <Avatar initials={(user?.username.slice(0, 2) ?? 'U').toUpperCase()} size="sm" />
            <div className="hidden min-w-0 leading-tight md:block">
              <p className="max-w-40 truncate text-sm font-medium text-ink">{user?.username ?? 'Signed in'}</p>
              {user && <RoleBadge role={user.role} />}
            </div>
            <Button variant="ghost" size="sm" onClick={signOut}>
              <Icon name="logout" className="size-4" />
              <span className="sr-only sm:not-sr-only">Sign out</span>
            </Button>
          </>
        ) : (
          // Below sm the page's own sign-in form says this; the header keeps room for the page name.
          <p className="hidden text-sm text-ink-muted sm:block">Not signed in</p>
        )}
      </div>
    </>
  )
}
