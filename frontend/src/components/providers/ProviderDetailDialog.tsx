import { useCallback, type ReactNode } from 'react'
import type { DataSource } from '../../config/api'
import { useAsync } from '../../hooks/useAsync'
import { cx, focusRing } from '../../lib/cx'
import { formatDate, formatTime, initials, providerName } from '../../lib/format'
import { isApiError } from '../../services/http'
import { getProvider } from '../../services/providers'
import type { Provider } from '../../types/domain'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Dialog, useDialogClose } from '../ui/Dialog'
import { Icon } from '../ui/Icon'
import { Avatar, DemoBadge } from '../ui/Misc'
import { Skeleton, StatePanel } from '../ui/States'

interface ProviderDetailDialogProps {
  /** The directory entry that was opened; shown immediately while details load. */
  provider: Provider
  source: DataSource
  onClose: () => void
  /** Reloads the directory, e.g. after discovering the provider was removed. */
  onRefreshDirectory: () => void
}

/**
 * Modal provider record. In API mode it re-reads the provider with
 * `GET /providers/{id}` so the details are current, not a copy of the list.
 */
export function ProviderDetailDialog({ provider, source, onClose, onRefreshDirectory }: ProviderDetailDialogProps) {
  const fetchProvider = useCallback(
    (signal: AbortSignal) => getProvider(provider.id, { source, signal }),
    [provider.id, source],
  )
  const { state, reload } = useAsync(fetchProvider)

  // Prefer the freshly loaded record; fall back to the directory entry for the header.
  const current = state.status === 'success' ? state.data : provider

  return (
    <Dialog
      title={providerName(current)}
      subtitle={current.credentials ?? `Provider ID ${current.id}`}
      leading={<Avatar initials={initials(current.firstName, current.lastName)} size="lg" />}
      closeLabel="Close provider details"
      onClose={onClose}
      footer={<DetailFooter source={source} />}
    >
      {state.status === 'loading' && (
        <div role="status" aria-live="polite" className="space-y-4 py-1">
          <span className="sr-only">Loading provider details…</span>
          {Array.from({ length: 4 }, (_, index) => (
            <div key={index} aria-hidden="true" className="flex gap-4">
              <Skeleton className="h-3 w-24 bg-line" />
              <Skeleton className="h-3 flex-1" />
            </div>
          ))}
        </div>
      )}

      {state.status === 'error' && (
        <DetailError error={state.error} onRetry={reload} onRefreshDirectory={onRefreshDirectory} />
      )}

      {state.status === 'success' && <ProviderFields provider={state.data} />}
    </Dialog>
  )
}

function DetailFooter({ source }: { source: DataSource }) {
  const close = useDialogClose()
  return (
    <div className="flex w-full items-center justify-between gap-3">
      {source === 'api' ? (
        <Badge tone="brand" icon>
          Live API data
        </Badge>
      ) : (
        <DemoBadge />
      )}
      <Button onClick={close}>Close</Button>
    </div>
  )
}

function DetailError({ error, onRetry, onRefreshDirectory }: { error: Error; onRetry: () => void; onRefreshDirectory: () => void }) {
  const close = useDialogClose()
  return (
    <div role="alert">
      <StatePanel
        icon="alert"
        tone="danger"
        title="Unable to load provider details"
        description={<p className="max-w-sm text-ink-secondary">{error.message}</p>}
        action={
          isApiError(error, 'not_found') ? (
            <Button
              onClick={() => {
                onRefreshDirectory()
                close()
              }}
            >
              <Icon name="refresh" className="size-4" />
              Refresh directory
            </Button>
          ) : (
            <Button onClick={onRetry}>
              <Icon name="refresh" className="size-4" />
              Try again
            </Button>
          )
        }
      />
    </div>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-3 gap-3 py-2.5">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="col-span-2 min-w-0 text-sm break-words text-ink">{children}</dd>
    </div>
  )
}

function NotProvided() {
  return <span className="text-ink-muted">Not provided</span>
}

function ProviderFields({ provider }: { provider: Provider }) {
  const linkClasses = cx('rounded text-accent-ink hover:text-accent-ink hover:underline', focusRing)
  const fromApi = provider.recordSource === 'api'

  return (
    <>
      <dl className="divide-y divide-line-subtle">
        <Field label="Specialty">{provider.specialty}</Field>
        <Field label="Email">
          {provider.email ? (
            <a href={`mailto:${provider.email}`} className={linkClasses}>
              {provider.email}
            </a>
          ) : (
            <NotProvided />
          )}
        </Field>
        <Field label="Phone">
          {provider.phone ? (
            <a href={`tel:${provider.phone.replace(/[^\d+]/g, '')}`} className={cx(linkClasses, 'tabular-nums')}>
              {provider.phone}
            </a>
          ) : (
            <NotProvided />
          )}
        </Field>
        {provider.department !== null && <Field label="Department">{provider.department}</Field>}
        {provider.location !== null && <Field label="Location">{provider.location}</Field>}
        {provider.acceptingNewPatients !== null && (
          <Field label="New patients">
            {provider.acceptingNewPatients ? (
              <Badge tone="success" icon>
                Accepting new patients
              </Badge>
            ) : (
              <Badge tone="neutral" icon>
                Panel full
              </Badge>
            )}
          </Field>
        )}
        <Field label="Provider ID">
          <span className="tabular-nums">{provider.id}</span>
        </Field>
        {provider.createdAt !== null && (
          <Field label="Record created">
            <time dateTime={provider.createdAt}>
              {formatDate(provider.createdAt)} at {formatTime(provider.createdAt)}
            </time>
          </Field>
        )}
      </dl>
      {fromApi && (
        <p className="mt-3 text-xs text-ink-muted">
          Credentials, department, location and new-patient availability are not stored by the MediBridge API.
        </p>
      )}
    </>
  )
}
