import { useCallback, useDeferredValue, useMemo, useState } from 'react'
import { hasPermission } from '../auth/permissions'
import { AccessDeniedState } from '../components/auth/AccessDeniedState'
import { ProviderCard } from '../components/providers/ProviderCard'
import { ProviderDetailDialog } from '../components/providers/ProviderDetailDialog'
import { ProviderDirectory as ApiProviderDirectory } from '../components/providers/ProviderDirectory'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { CheckboxField, SearchField, SelectField, type SelectOption } from '../components/ui/FormFields'
import { Icon } from '../components/ui/Icon'
import { DemoBadge, ResultCount } from '../components/ui/Misc'
import { EmptyState, ErrorState, LoadingState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { useAsync } from '../hooks/useAsync'
import { useAuthSession } from '../hooks/useAuthSession'
import { cx } from '../lib/cx'
import { formatClock } from '../lib/format'
import {
  filterProviders,
  hasAcceptingStatus,
  hasActiveProviderFilters,
  providerSpecialties,
} from '../lib/providerFilters'
import type { AuthUser } from '../services/auth'
import { listProviders } from '../services/providers'
import type { Provider } from '../types/domain'

export function ProvidersPage() {
  return DATA_SOURCE === 'api' ? <ApiProvidersView /> : <DemoProvidersView />
}

/* ------------------------------------------------------------------ */
/* API mode                                                            */
/* ------------------------------------------------------------------ */

function ApiProvidersView() {
  const { session } = useAuthSession()
  // The route guard shows sign-in while signed out; this only guards a render race.
  if (!session) return null
  // Keyed by session, so a new sign-in (even with an identical token) starts afresh.
  return <ApiProviders key={session.id} user={session.user} />
}

function ApiProviders({ user }: { user: AuthUser | null }) {
  // Set when the server refuses the role (e.g. it changed after sign-in).
  const [refused, setRefused] = useState(false)
  const onForbidden = useCallback(() => setRefused(true), [])
  // No request is made without providers:read; the backend still enforces it.
  if (refused || !hasPermission(user?.role, 'providers:read')) return <ForbiddenState user={user} />
  return <ApiProviderDirectory onForbidden={onForbidden} />
}

function ForbiddenState({ user }: { user: AuthUser | null }) {
  return (
    <AccessDeniedState
      title="You don’t have access to the provider directory"
      user={user}
      explanation="Your account does not have permission to view providers. Ask an administrator for access, or sign in with a different account."
    />
  )
}

/* ------------------------------------------------------------------ */
/* Demo mode (synthetic records, filtered in the browser)              */
/* ------------------------------------------------------------------ */

const fetchDemoProviders = (signal: AbortSignal) => listProviders({ source: 'demo', signal })

function DemoProvidersView() {
  const { state, reload, refresh, refreshing, lastSuccessAt } = useAsync(fetchDemoProviders)
  if (state.status === 'loading') return <LoadingState label="Loading providers" />
  if (state.status === 'error') {
    return <ErrorState title="Unable to load providers" message={state.error.message} onRetry={reload} />
  }
  return (
    <DemoProviderDirectory
      providers={state.data}
      refreshing={refreshing}
      lastRefreshedAt={lastSuccessAt}
      onRefresh={refresh}
    />
  )
}

interface DemoProviderDirectoryProps {
  providers: Provider[]
  refreshing: boolean
  lastRefreshedAt: number | null
  onRefresh: () => void
}

function DemoProviderDirectory({ providers, refreshing, lastRefreshedAt, onRefresh }: DemoProviderDirectoryProps) {
  const [query, setQuery] = useState('')
  const [selectedSpecialty, setSelectedSpecialty] = useState('all')
  const [acceptingOnly, setAcceptingOnly] = useState(false)
  const [openProvider, setOpenProvider] = useState<Provider | null>(null)
  const deferredQuery = useDeferredValue(query)

  const specialties = useMemo(() => providerSpecialties(providers), [providers])
  const specialtyOptions = useMemo<SelectOption<string>[]>(
    () => [{ value: 'all', label: 'All specialties' }, ...specialties.map((value) => ({ value, label: value }))],
    [specialties],
  )
  // A refresh can remove the selected specialty; fall back to showing everything.
  const specialty = specialties.includes(selectedSpecialty) ? selectedSpecialty : 'all'
  const showAcceptingFilter = useMemo(() => hasAcceptingStatus(providers), [providers])

  const filtered = useMemo(
    () =>
      filterProviders(providers, {
        query: deferredQuery,
        specialty,
        acceptingOnly: showAcceptingFilter && acceptingOnly,
      }),
    [providers, deferredQuery, specialty, acceptingOnly, showAcceptingFilter],
  )

  const hasFilters = hasActiveProviderFilters({ query, specialty, acceptingOnly: showAcceptingFilter && acceptingOnly })
  const clearFilters = () => {
    setQuery('')
    setSelectedSpecialty('all')
    setAcceptingOnly(false)
  }

  return (
    <div className="space-y-5">
      {/* One toolbar row: filters on the left, the result count and data source on the right. */}
      <div className="flex flex-col gap-3 rounded-panel border border-line bg-surface px-5 py-4 shadow-panel lg:flex-row lg:flex-wrap lg:items-end">
        <SearchField
          label="Search providers"
          placeholder="Search by name, specialty, department or location"
          value={query}
          onChange={setQuery}
          className="lg:max-w-md lg:flex-1"
        />
        <SelectField
          label="Specialty"
          value={specialty}
          options={specialtyOptions}
          onChange={setSelectedSpecialty}
          className="lg:w-56"
        />
        {showAcceptingFilter && (
          <div className="lg:pb-2">
            <CheckboxField label="Accepting new patients" checked={acceptingOnly} onChange={setAcceptingOnly} />
          </div>
        )}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 lg:ml-auto">
          <ResultCount shown={filtered.length} total={providers.length} noun="providers" />
          <p className="text-sm text-ink-muted" aria-live="polite">
            {lastRefreshedAt === null ? '' : `Last refreshed ${formatClock(lastRefreshedAt)}`}
          </p>
          <DemoBadge />
          <Button onClick={onRefresh} disabled={refreshing}>
            <Icon name="refresh" className={cx('size-4', refreshing && 'animate-spin')} />
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </Button>
        </div>
      </div>

      {filtered.length === 0 ? (
        <Card>
          <EmptyState
            icon="search"
            title={hasFilters ? 'No providers match your filters' : 'No providers found'}
            description={
              hasFilters
                ? 'Try a different search or specialty.'
                : 'Providers will appear here once added.'
            }
            action={hasFilters ? <Button onClick={clearFilters}>Clear filters</Button> : undefined}
          />
        </Card>
      ) : (
        <ul
          className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 min-[112rem]:grid-cols-4"
          aria-label="Providers (synthetic demo data)"
        >
          {filtered.map((provider) => (
            <li key={provider.id}>
              <ProviderCard provider={provider} onOpen={() => setOpenProvider(provider)} />
            </li>
          ))}
        </ul>
      )}

      {openProvider && (
        <ProviderDetailDialog
          key={openProvider.id}
          provider={openProvider}
          source="demo"
          onClose={() => setOpenProvider(null)}
          onRefreshDirectory={onRefresh}
        />
      )}
    </div>
  )
}
