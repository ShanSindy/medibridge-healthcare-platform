import { cx, focusRing } from '../../lib/cx'
import { initials, providerName } from '../../lib/format'
import type { Provider } from '../../types/domain'
import { Badge } from '../ui/Badge'
import { Icon } from '../ui/Icon'
import { Avatar } from '../ui/Misc'

/**
 * One provider in the directory grid (demo and API mode). Fields the record does not have are
 * left out (department, location, availability) or shown as "not on file" (phone, email); nothing
 * is invented.
 */
export function ProviderCard({ provider, onOpen }: { provider: Provider; onOpen: () => void }) {
  const name = providerName(provider)
  const linkClasses = cx('flex items-center gap-2 rounded text-ink-secondary hover:text-accent-ink', focusRing)
  const place = [provider.department, provider.location].filter((value) => value !== null).join(' · ')

  return (
    <article
      aria-label={name}
      className="flex h-full flex-col rounded-panel border border-line bg-surface p-5 shadow-panel transition-shadow hover:shadow-raised"
    >
      <div className="flex items-start gap-3">
        <Avatar initials={initials(provider.firstName, provider.lastName)} size="lg" />
        <div className="min-w-0 flex-1">
          <h2 className="truncate font-semibold text-ink">{name}</h2>
          <p className="text-sm text-ink-muted">{provider.credentials ?? `Provider ID ${provider.id}`}</p>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <Badge tone="brand">{provider.specialty}</Badge>
        {provider.acceptingNewPatients === true && (
          <Badge tone="success" icon>
            Accepting new patients
          </Badge>
        )}
        {provider.acceptingNewPatients === false && (
          <Badge tone="neutral" icon>
            Panel full
          </Badge>
        )}
      </div>

      <dl className="mt-4 space-y-2 border-t border-line-subtle pt-4 text-sm">
        {place && (
          <div>
            <dt className="sr-only">Department and location</dt>
            <dd className="flex items-center gap-2 text-ink-secondary">
              <Icon name="pin" className="size-4 shrink-0 text-ink-muted" />
              <span className="truncate">{place}</span>
            </dd>
          </div>
        )}
        <div>
          <dt className="sr-only">Phone</dt>
          <dd>
            {provider.phone ? (
              <a href={`tel:${provider.phone.replace(/[^\d+]/g, '')}`} className={linkClasses}>
                <Icon name="phone" className="size-4 shrink-0 text-ink-muted" />
                <span className="tabular-nums">{provider.phone}</span>
              </a>
            ) : (
              <span className="flex items-center gap-2 text-ink-muted">
                <Icon name="phone" className="size-4 shrink-0" />
                No phone on file
              </span>
            )}
          </dd>
        </div>
        <div>
          <dt className="sr-only">Email</dt>
          <dd>
            {provider.email ? (
              <a href={`mailto:${provider.email}`} className={linkClasses}>
                <Icon name="mail" className="size-4 shrink-0 text-ink-muted" />
                <span className="truncate">{provider.email}</span>
              </a>
            ) : (
              <span className="flex items-center gap-2 text-ink-muted">
                <Icon name="mail" className="size-4 shrink-0" />
                No email on file
              </span>
            )}
          </dd>
        </div>
      </dl>

      <div className="mt-auto pt-4">
        <button
          type="button"
          onClick={onOpen}
          className={cx(
            'inline-flex items-center gap-1 rounded text-sm font-medium text-accent-ink hover:text-accent-ink',
            focusRing,
          )}
        >
          View details{' '}
          <span className="sr-only">for {name}</span>
          <Icon name="chevronRight" className="size-4" />
        </button>
      </div>
    </article>
  )
}
