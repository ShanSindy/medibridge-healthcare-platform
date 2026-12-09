import { decideAccess } from '../../auth/access'
import { DATA_SOURCE } from '../../config/api'
import { useAuthSession } from '../../hooks/useAuthSession'
import { cx, focusRing } from '../../lib/cx'
import { NAV_SECTIONS, ROUTES, routeHref } from '../../routes'
import { Icon } from '../ui/Icon'
import { BrandLockup, BrandMark } from './Brand'

interface SidebarNavProps {
  currentPath: string
  /** Called after a link is activated (used to close the mobile drawer). */
  onNavigate?: () => void
  /**
   * `responsive` (the persistent sidebar): an icon rail from md to lg, where each label stays the
   * link's accessible name and appears as a tooltip on hover and keyboard focus; the full sidebar
   * from lg. `full` (the drawer): always labelled.
   */
  variant?: 'responsive' | 'full'
}

export function SidebarNav({ currentPath, onNavigate, variant = 'full' }: SidebarNavProps) {
  const { session } = useAuthSession()
  // Links the current user may not open are hidden; the route guard still refuses a direct visit.
  const visible = ROUTES.filter((route) => decideAccess(route.access, DATA_SOURCE, session) !== 'forbidden')
  const sections = NAV_SECTIONS.filter((section) => visible.some((route) => route.section === section))
  // Class names are written out in full (not built at runtime) so Tailwind generates them.
  const rail = variant === 'responsive'

  return (
    <div className="flex h-full flex-col">
      <div className={cx('flex h-header shrink-0 items-center', rail ? 'justify-center lg:justify-start lg:px-5' : 'px-5')}>
        <a href={routeHref('/')} onClick={onNavigate} className={cx('rounded-control', focusRing)}>
          {rail && (
            <span className="lg:hidden">
              <BrandMark />
            </span>
          )}
          <span className={rail ? 'hidden lg:inline' : undefined}>
            <BrandLockup />
          </span>
          <span className="sr-only">MediBridge — go to dashboard</span>
        </a>
      </div>

      {/*
        The rail does not scroll: a scroll container would clip its tooltips. The drawer's copy has its
        own name, because at tablet widths the rail and the open drawer are both on the page.
      */}
      <nav
        aria-label={rail ? 'Primary' : 'Menu'}
        className={cx('flex-1 pt-3 pb-4', rail ? 'px-2 lg:overflow-y-auto lg:px-3' : 'overflow-y-auto px-3')}
      >
        {sections.map((section, index) => (
          <div key={section} className={rail ? 'mt-2 first:mt-0 lg:mt-6' : 'mt-6 first:mt-0'}>
            {/* Sentence case at 13 px reads more easily than small capitals; muted so the links lead. */}
            <h2
              className={cx(
                rail ? 'sr-only lg:not-sr-only lg:block lg:px-3 lg:pb-2' : 'px-3 pb-2',
                'text-xs font-semibold text-ink-muted',
              )}
            >
              {section}
            </h2>
            {rail && index > 0 && <div aria-hidden="true" className="mx-3 mb-2 border-t border-line lg:hidden" />}
            <ul className="space-y-0.5">
              {visible
                .filter((route) => route.section === section)
                .map((route) => {
                  const active = route.path === currentPath
                  return (
                    <li key={route.id}>
                      <a
                        href={routeHref(route.path)}
                        onClick={onNavigate}
                        aria-current={active ? 'page' : undefined}
                        className={cx(
                          'group relative flex items-center rounded-control text-sm transition-colors duration-150 ease-standard',
                          rail
                            ? 'mx-auto size-11 justify-center lg:mx-0 lg:h-10 lg:w-auto lg:justify-start lg:gap-3 lg:px-3'
                            : 'h-10 gap-3 px-3',
                          focusRing,
                          active
                            ? 'bg-accent-subtle font-semibold text-accent-ink'
                            : 'font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink',
                        )}
                      >
                        {active && (
                          <span
                            aria-hidden="true"
                            className="absolute inset-y-2 left-0 w-[3px] rounded-full bg-accent"
                          />
                        )}
                        <Icon
                          name={route.icon}
                          className={cx(
                            'size-[18px] shrink-0',
                            active ? 'text-accent-ink' : 'text-ink-muted group-hover:text-ink',
                          )}
                        />
                        <span className={rail ? 'sr-only lg:not-sr-only' : undefined}>{route.label}</span>
                        {rail && (
                          <span
                            aria-hidden="true"
                            className="pointer-events-none invisible absolute left-full z-50 ml-3 rounded-control bg-ink px-2 py-1 text-xs font-medium whitespace-nowrap text-ink-inverse opacity-0 shadow-raised transition-opacity duration-150 group-hover:visible group-hover:opacity-100 group-focus-visible:visible group-focus-visible:opacity-100 lg:hidden"
                          >
                            {route.label}
                          </span>
                        )}
                      </a>
                    </li>
                  )
                })}
            </ul>
          </div>
        ))}
      </nav>

      <div className={rail ? 'hidden lg:block' : undefined}>
        <EnvironmentNote />
      </div>
    </div>
  )
}

function EnvironmentNote() {
  return DATA_SOURCE === 'api' ? (
    <div className="m-3 rounded-control border border-accent-line bg-accent-subtle p-3 text-xs">
      <p className="font-semibold text-accent-ink">API mode</p>
      <p className="mt-0.5 text-ink-secondary">
        The Dashboard, Patients, Providers, Appointments, FHIR Explorer, HL7 Integration and Audit Logs pages show live
        data from the MediBridge API. What each page offers depends on your role.
      </p>
    </div>
  ) : (
    <div className="m-3 rounded-control border border-warning-line bg-warning-bg p-3 text-xs">
      <p className="font-semibold text-warning-fg">Demo environment</p>
      <p className="mt-0.5 text-ink-secondary">
        All records are synthetic. No real patient information is shown or stored.
      </p>
    </div>
  )
}
