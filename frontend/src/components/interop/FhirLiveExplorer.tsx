/**
 * Live FHIR explorer (API mode): read-only searches and reads against `/fhir`.
 *
 * - Only the search parameters the server supports are offered, per resource type, with a fixed page
 *   size of 10. A role is offered only the resource types it may read; nothing is requested for others.
 * - Paging follows the `next` / `previous` links of the Bundle. `api/fhir.ts` accepts a link only if
 *   it is the same search on the configured API, so the token is never sent anywhere else.
 * - A new search, page or refresh replaces the request in flight (see useGuardedLoad).
 */
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  followFhirLink,
  searchFhir,
  type FhirPageLink,
  type FhirSearchPage,
  type FhirSearchParams,
  type FhirSearchType,
} from '../../api/fhir'
import { hasPermission, type Permission } from '../../auth/permissions'
import { cx } from '../../lib/cx'
import { isApiError } from '../../services/http'
import type { AuthUser } from '../../services/auth'
import { AccessDeniedState } from '../auth/AccessDeniedState'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { SelectField, TextField } from '../ui/FormFields'
import { Icon } from '../ui/Icon'
import { Callout } from '../ui/Misc'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { CapabilitySummary } from './CapabilitySummary'
import { FhirResourceCard } from './FhirResourceCard'
import { FhirResourceDialog } from './FhirResourceDialog'
import { useGuardedLoad } from './useGuardedLoad'

export const FHIR_PAGE_SIZE = 10

const TYPES: ReadonlyArray<{ type: FhirSearchType; permission: Permission }> = [
  { type: 'Patient', permission: 'patients:read' },
  { type: 'Practitioner', permission: 'providers:read' },
  { type: 'PractitionerRole', permission: 'providers:read' },
]

type ParamName = Exclude<keyof FhirSearchParams, 'count'>
interface ParamField {
  name: ParamName
  label: string
  hint?: string
}
/** Exactly the parameters the backend supports for each type. */
const PARAM_FIELDS: Record<FhirSearchType, ParamField[]> = {
  Patient: [
    { name: 'family', label: 'Family name', hint: 'Beginning of the family name' },
    { name: 'given', label: 'Given name', hint: 'Beginning of a given name' },
    { name: 'identifier', label: 'Identifier', hint: 'An identifier value, or system|value' },
  ],
  Practitioner: [
    { name: 'family', label: 'Family name', hint: 'Beginning of the family name' },
    { name: 'given', label: 'Given name', hint: 'Beginning of a given name' },
  ],
  PractitionerRole: [{ name: 'specialty', label: 'Specialty', hint: 'Beginning of the specialty, e.g. Cardio' }],
}

type Draft = Partial<Record<ParamName, string>>

interface Result {
  type: FhirSearchType
  /** The search this result belongs to (the terms as submitted). */
  params: Draft
  page: FhirSearchPage
}

const hasTerms = (draft: Draft) => Object.values(draft).some((value) => (value ?? '').trim() !== '')

export function FhirLiveExplorer({ user }: { user: AuthUser | null }) {
  const allowed = TYPES.filter(({ permission }) => hasPermission(user?.role, permission)).map(({ type }) => type)
  const [type, setType] = useState<FhirSearchType>(allowed[0])
  const [draft, setDraft] = useState<Draft>({})
  const [open, setOpen] = useState<{ type: FhirSearchType; id: string; title: string } | null>(null)
  const [showCapabilities, setShowCapabilities] = useState(false)
  const { state, busy, run } = useGuardedLoad<Result>()
  // What "Try again" repeats: the last action the user started.
  const retry = useRef<() => void>(() => {})

  const start = useCallback(
    (task: (signal: AbortSignal) => Promise<Result>, keep: boolean) => {
      retry.current = () => run(task, false)
      run(task, keep)
    },
    [run],
  )
  const search = useCallback(
    (searchType: FhirSearchType, params: Draft, keep: boolean) =>
      start(
        async (signal) => ({
          type: searchType,
          params,
          page: await searchFhir(searchType, { ...params, count: FHIR_PAGE_SIZE }, { signal }),
        }),
        keep,
      ),
    [start],
  )
  const move = (current: Result, link: FhirPageLink) =>
    start(async (signal) => ({ ...current, page: await followFhirLink(link, current.type, { signal }) }), true)

  useEffect(() => {
    // Mount: list the first page of the first resource type this role may read. (Under StrictMode the
    // effect runs twice; the second request supersedes the first.)
    if (allowed.length > 0) search(allowed[0], {}, false)
    // The role does not change within a mounted explorer (the page is keyed by session).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (allowed.length === 0) return null

  const current = state.status === 'success' ? state.data : null
  const canClear = hasTerms(draft) || (current !== null && hasTerms(current.params))
  const fields = PARAM_FIELDS[type]

  function submit(event: FormEvent) {
    event.preventDefault()
    search(type, draft, true)
  }
  function changeType(next: FhirSearchType) {
    setType(next)
    setDraft({})
    search(next, {}, false)
  }
  function clear() {
    setDraft({})
    search(type, {}, true)
  }

  return (
    <div className="space-y-5">
      <Callout title="Live data from the MediBridge FHIR API">
        This explorer only reads: it sends searches and reads resources, and never creates or changes anything. Searches
        match the beginning of the value, as the server does.
      </Callout>

      <Card title="Live FHIR search" description="Results returned by the MediBridge API for your account">
        <form role="search" aria-label="Search FHIR resources" onSubmit={submit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <SelectField
              label="Resource type"
              value={type}
              options={allowed.map((value) => ({ value, label: value }))}
              onChange={changeType}
            />
            {fields.map((field) => (
              <TextField
                key={`${type}-${field.name}`}
                label={field.label}
                hint={field.hint}
                value={draft[field.name] ?? ''}
                maxLength={100}
                autoComplete="off"
                onChange={(value) => setDraft((currentDraft) => ({ ...currentDraft, [field.name]: value }))}
              />
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" variant="primary">
              <Icon name="search" className="size-4" />
              Search
            </Button>
            <Button onClick={clear} disabled={!canClear}>
              Clear search
            </Button>
            <Badge tone="brand" icon>
              Live API data
            </Badge>
            <Button
              className="sm:ml-auto"
              aria-label="Refresh results"
              disabled={current === null || busy}
              onClick={() => current && search(current.type, current.params, true)}
            >
              <Icon name="refresh" className={cx('size-4', busy && 'animate-spin motion-reduce:animate-none')} />
              Refresh
            </Button>
          </div>
        </form>

        <div className="mt-5">
          {state.status === 'loading' && <LoadingState label={`Loading ${type} resources`} rows={4} />}
          {state.status === 'error' &&
            (isApiError(state.error, 'forbidden') ? (
              <AccessDeniedState
                title={`You don’t have access to ${type} resources`}
                user={user}
                explanation="Your account may not read this resource type. Choose another type, or ask an administrator for access."
              />
            ) : (
              <ErrorState title="Unable to load FHIR resources" message={state.error.message} onRetry={() => retry.current()} />
            ))}
          {current && (
            <Results
              result={current}
              busy={busy}
              onOpen={(resource, title) => setOpen({ type: current.type, id: resource, title })}
              onMove={(link) => move(current, link)}
            />
          )}
        </div>
      </Card>

      <div className="rounded-panel border border-line bg-surface p-4 shadow-panel">
        <Button
          aria-expanded={showCapabilities}
          aria-controls="fhir-capabilities"
          onClick={() => setShowCapabilities((value) => !value)}
        >
          <Icon name="chevronDown" className={cx('size-4 transition-transform motion-reduce:transition-none', showCapabilities && 'rotate-180')} />
          Server capabilities
        </Button>
        {showCapabilities && <CapabilitySummary id="fhir-capabilities" />}
      </div>

      {open && <FhirResourceDialog key={`${open.type}/${open.id}`} {...open} onClose={() => setOpen(null)} />}
    </div>
  )
}

interface ResultsProps {
  result: Result
  busy: boolean
  onOpen: (id: string, title: string) => void
  onMove: (link: FhirPageLink) => void
}

function Results({ result, busy, onOpen, onMove }: ResultsProps) {
  const { page } = result
  const { total, resources } = page
  const message = `${total} ${total === 1 ? 'match' : 'matches'}${
    resources.length > 0 && resources.length < total ? `, ${resources.length} on this page` : ''
  }`
  return (
    <div aria-busy={busy || undefined} className={cx('space-y-4', busy && 'opacity-60 transition-opacity')}>
      <p role="status" data-testid="fhir-result-status" className="text-sm text-ink-secondary tabular-nums">
        {message}
      </p>
      {resources.length === 0 ? (
        <EmptyState
          icon="search"
          title={hasTerms(result.params) ? 'No resources match this search' : `No ${result.type} resources found`}
          description={hasTerms(result.params) ? 'Try fewer letters, or clear the search.' : undefined}
        />
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label="FHIR search results">
          {resources.map((resource) => (
            <li key={resource.id}>
              <FhirResourceCard resource={resource} onOpen={(title) => onOpen(resource.id, title)} />
            </li>
          ))}
        </ul>
      )}
      {(page.next || page.previous) && (
        <nav aria-label="Search result pages" className="flex items-center justify-end gap-2 border-t border-line-subtle pt-3">
          <PageButton direction="previous" link={page.previous} onMove={onMove} />
          <PageButton direction="next" link={page.next} onMove={onMove} />
        </nav>
      )}
    </div>
  )
}

/** Unavailable stays in the tab order (aria-disabled), like `Pagination`, so focus is not stranded. */
function PageButton({ direction, link, onMove }: { direction: 'previous' | 'next'; link: FhirPageLink | null; onMove: (link: FhirPageLink) => void }) {
  return (
    <Button
      size="sm"
      aria-disabled={link === null || undefined}
      className={link === null ? 'cursor-not-allowed text-ink-disabled ring-line-strong hover:bg-surface' : undefined}
      onClick={() => link && onMove(link)}
    >
      {direction === 'previous' && <Icon name="chevronLeft" className="size-4" />}
      {direction === 'previous' ? 'Previous' : 'Next'}
      {direction === 'next' && <Icon name="chevronRight" className="size-4" />}
    </Button>
  )
}
