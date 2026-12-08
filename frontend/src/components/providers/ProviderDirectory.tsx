/**
 * API-mode provider directory: server-side search and paging of `GET /providers`, and a read-only
 * detail dialog (`GET /providers/{id}`). Both need `providers:read`; the backend enforces it.
 *
 * - Search uses what the backend supports: `name` matches the beginning of the first or last name,
 *   `specialty` the beginning of the specialty (both case-insensitive). Nothing is filtered locally.
 * - Every request is one page; the total is the backend's `X-Total-Count`. See `useServerDirectory`
 *   for debouncing, superseded requests and the last-page fallback.
 * - Only stored fields are shown: name, specialty, email, phone, provider ID and creation time.
 */
import { useEffect, useState, type FormEvent } from 'react'
import { searchProviders } from '../../api/directory'
import type { ListResult } from '../../api/pagination'
import type { useAsync } from '../../hooks/useAsync'
import { useServerDirectory, type DirectoryPage, type DirectorySearch } from '../../hooks/useServerDirectory'
import { isApiError } from '../../services/http'
import type { Provider } from '../../types/domain'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { TextField } from '../ui/FormFields'
import { Icon } from '../ui/Icon'
import { Callout } from '../ui/Misc'
import { Pagination } from '../ui/Pagination'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { ProviderCard } from './ProviderCard'
import { ProviderDetailDialog } from './ProviderDetailDialog'

/** Divisible by the grid's 2, 3 and 4 columns, so full pages fill every row. */
export const PAGE_SIZE = 24

interface Filters {
  name: string
  specialty: string
}

const NO_FILTERS: Filters = { name: '', specialty: '' }

const searchPage: DirectorySearch<Filters, Provider> = (filters, page, signal) =>
  searchProviders({ ...filters, page }, { signal })

interface Props {
  /** Called when the server refuses the role (403), e.g. after a role change. */
  onForbidden: () => void
}

export function ProviderDirectory({ onForbidden }: Props) {
  const directory = useServerDirectory(NO_FILTERS, PAGE_SIZE, searchPage)
  const { draft, setField, list, result, updating, forbidden } = directory
  const [open, setOpen] = useState<Provider | null>(null)

  useEffect(() => {
    if (forbidden) onForbidden()
  }, [forbidden, onForbidden])

  function searchNow(event: FormEvent) {
    event.preventDefault()
    directory.searchNow()
  }

  return (
    <div className="space-y-5">
      <Callout title="Live data from the MediBridge API">
        The provider endpoint returns name, specialty, email and phone. Credentials, department, location and
        new-patient availability are not stored by the backend, so they are not shown.
      </Callout>

      {/* One toolbar row: search on the left, data source and refresh on the right. */}
      <form
        role="search"
        aria-label="Search providers"
        onSubmit={searchNow}
        className="grid gap-3 rounded-panel border border-line bg-surface px-5 py-4 shadow-panel sm:grid-cols-2 lg:grid-cols-[minmax(0,20rem)_minmax(0,16rem)_auto_1fr] lg:items-end"
      >
        <TextField
          label="Name"
          hint="Beginning of the first or last name"
          value={draft.name}
          maxLength={100}
          autoComplete="off"
          onChange={(value) => setField('name', value)}
        />
        <TextField
          label="Specialty"
          hint="Beginning of the specialty, e.g. Cardio"
          value={draft.specialty}
          maxLength={150}
          autoComplete="off"
          onChange={(value) => setField('specialty', value)}
        />
        <div className="flex gap-2 lg:mb-[1.375rem]">
          <Button type="submit" variant="primary">
            <Icon name="search" className="size-4" />
            Search
          </Button>
          <Button onClick={directory.clear} disabled={!directory.canClear}>
            Clear search
          </Button>
        </div>
        <div className="flex items-center gap-2 sm:justify-end lg:mb-[1.375rem]">
          <Badge tone="brand" icon>
            Live API data
          </Badge>
          <Button onClick={list.refresh} aria-label="Refresh providers" disabled={updating}>
            <Icon name="refresh" className={updating ? 'size-4 animate-spin motion-reduce:animate-none' : 'size-4'} />
            <span className="max-sm:sr-only">Refresh</span>
          </Button>
        </div>
      </form>

      <DirectoryBody
        state={list.state}
        result={result}
        updating={updating}
        searched={directory.searched}
        onRetry={list.reload}
        onOpen={setOpen}
        onPageChange={directory.setPage}
      />

      {open && (
        <ProviderDetailDialog
          key={open.id}
          provider={open}
          source="api"
          onClose={() => setOpen(null)}
          onRefreshDirectory={list.refresh}
        />
      )}
    </div>
  )
}

interface BodyProps {
  state: ReturnType<typeof useAsync<DirectoryPage<Provider>>>['state']
  result: Extract<ListResult<Provider>, { kind: 'page' }> | null
  updating: boolean
  searched: boolean
  onRetry: () => void
  onOpen: (provider: Provider) => void
  onPageChange: (page: number) => void
}

function DirectoryBody({ state, result, updating, searched, onRetry, onOpen, onPageChange }: BodyProps) {
  if (state.status === 'loading') return <LoadingState label="Loading providers from the MediBridge API" />
  if (state.status === 'error') {
    // The page replaces the directory with the access-denied state.
    if (isApiError(state.error, 'forbidden')) return null
    return <ErrorState title="Unable to load providers" message={state.error.message} onRetry={onRetry} />
  }
  if (!result) return null

  const { items, offset, total, mayHaveMore } = result
  const first = items.length ? offset + 1 : 0
  const last = offset + items.length
  const shownTotal = total ?? last
  const page = Math.floor(offset / PAGE_SIZE) + 1
  const pageCount = total !== null ? Math.max(1, Math.ceil(total / PAGE_SIZE)) : mayHaveMore ? page + 1 : page
  const message =
    items.length === 0
      ? searched
        ? 'No providers match this search'
        : 'No providers are in the directory yet'
      : `Showing ${first}–${last}${total !== null ? ` of ${total}` : ''} ${shownTotal === 1 ? 'provider' : 'providers'}`

  return (
    <div aria-busy={updating || undefined} className={updating ? 'space-y-4 opacity-60 transition-opacity' : 'space-y-4'}>
      {/* One status message for the result; when empty, the empty state below shows it visibly. */}
      <p
        role="status"
        data-testid="provider-result-status"
        className={items.length === 0 ? 'sr-only' : 'text-sm text-ink-secondary tabular-nums'}
      >
        {items.length === 0 ? `${message}.` : message}
      </p>

      {items.length === 0 ? (
        <Card>
          <EmptyState
            icon="search"
            title={message}
            description={
              searched
                ? 'Searches match the beginning of the first or last name, or of the specialty. Try fewer letters, or clear the search.'
                : 'Providers appear here once an administrator adds them.'
            }
          />
        </Card>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 min-[112rem]:grid-cols-4" aria-label="Providers">
          {items.map((provider) => (
            <li key={provider.id}>
              <ProviderCard provider={provider} onOpen={() => onOpen(provider)} />
            </li>
          ))}
        </ul>
      )}

      {pageCount > 1 && (
        <div className="rounded-panel border border-line bg-surface shadow-panel [&>nav]:border-t-0">
          <Pagination
            slice={{ page, pageCount, first, last, total: shownTotal }}
            noun="providers"
            onPageChange={onPageChange}
            announce={false}
          />
        </div>
      )}
    </div>
  )
}
