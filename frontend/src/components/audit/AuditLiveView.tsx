/**
 * API-mode audit view: server-side filtering and paging of `GET /audit-logs` (administrators).
 *
 * - The backend sends no total, so paging is Previous / Next with the visible range only. Next is a
 *   hint: when the following page is empty the current page stays and the view says so.
 * - Filters apply on Search or Enter, never while typing. Invalid input is explained inline and
 *   nothing is sent. A new filter set starts at the first page.
 * - `useAsync` aborts a superseded request and ignores its late answer. The page keys this view by
 *   session, so a new sign-in starts with empty filters and page one.
 * - Only the listed event fields are read or shown; `details` is never returned by the endpoint.
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { listAuditEvents } from '../../api/activity'
import { useAsync } from '../../hooks/useAsync'
import {
  AUDIT_PAGE_SIZE,
  EMPTY_AUDIT_FORM,
  buildAuditFilters,
  zoneLabel,
  type AuditFilters as Filters,
  type AuditForm,
  type AuditFormErrors,
} from '../../lib/auditDisplay'
import { isApiError } from '../../services/http'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Icon } from '../ui/Icon'
import { Callout } from '../ui/Misc'
import { PageStepper } from '../ui/PageStepper'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { AuditFilters } from './AuditFilters'
import { AuditTable } from './AuditTable'

const NO_FILTERS: Filters = {}

interface Props {
  /** Called when the server refuses the role (403). */
  onForbidden: () => void
}

export function AuditLiveView({ onForbidden }: Props) {
  const [draft, setDraft] = useState<AuditForm>(EMPTY_AUDIT_FORM)
  const [errors, setErrors] = useState<AuditFormErrors>({})
  const [applied, setApplied] = useState<Filters>(NO_FILTERS)
  const [offset, setOffset] = useState(0)

  const key = JSON.stringify([applied, offset])
  const fetchPage = useCallback(
    async (signal: AbortSignal) => {
      const at = (start: number) => listAuditEvents({ ...applied, page: { limit: AUDIT_PAGE_SIZE, offset: start } }, { signal })
      let result = await at(offset)
      let noFurther = false
      // The next page was a guess: when it is empty, keep showing the previous one.
      if (offset > 0 && result.items.length === 0) {
        result = await at(offset - AUDIT_PAGE_SIZE)
        noFurther = true
      }
      return { key, result, noFurther }
    },
    // `key` captures applied and offset.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  )
  const list = useAsync(fetchPage)
  const loaded = list.state.status === 'success' ? list.state.data : null
  const page = loaded?.result.kind === 'page' ? loaded.result : null
  const updating = (loaded !== null && loaded.key !== key) || list.refreshing
  const forbidden = list.state.status === 'error' && isApiError(list.state.error, 'forbidden')

  useEffect(() => {
    if (forbidden) onForbidden()
  }, [forbidden, onForbidden])

  const zone = useMemo(() => zoneLabel(), [])
  const hasDraft = JSON.stringify(draft) !== JSON.stringify(EMPTY_AUDIT_FORM)
  const filtered = Object.keys(applied).length > 0

  function change<K extends keyof AuditForm>(name: K, value: AuditForm[K]) {
    setDraft((current) => ({ ...current, [name]: value }))
    setErrors((current) => (current[name] ? { ...current, [name]: undefined } : current))
  }

  function apply() {
    const built = buildAuditFilters(draft)
    if (!built.ok) {
      setErrors(built.errors)
      return
    }
    setErrors({})
    setApplied(built.filters)
    setOffset(0)
  }

  function clear() {
    setDraft(EMPTY_AUDIT_FORM)
    setErrors({})
    setApplied(NO_FILTERS)
    setOffset(0)
  }

  return (
    <div className="space-y-5">
      <Callout title="Live data from the MediBridge API">
        Events are recorded by the backend. This view does not verify their integrity or retention. Times are shown in
        your time zone ({zone}).
      </Callout>

      <AuditFilters
        draft={draft}
        errors={errors}
        canClear={hasDraft || filtered}
        onChange={change}
        onSubmit={apply}
        onClear={clear}
      />

      <div className="flex items-center justify-end gap-2">
        <Badge tone="brand" icon>
          Live API data
        </Badge>
        <Button onClick={list.refresh} aria-label="Refresh audit events" disabled={updating}>
          <Icon name="refresh" className={updating ? 'size-4 animate-spin motion-reduce:animate-none' : 'size-4'} />
          <span className="max-sm:sr-only">Refresh</span>
        </Button>
      </div>

      <Body
        state={list.state}
        page={page}
        noFurther={loaded?.noFurther ?? false}
        updating={updating}
        filtered={filtered}
        onRetry={list.reload}
        onPrevious={() => page && setOffset(Math.max(0, page.offset - AUDIT_PAGE_SIZE))}
        onNext={() => page && setOffset(page.offset + AUDIT_PAGE_SIZE)}
      />
    </div>
  )
}

interface BodyProps {
  state: ReturnType<typeof useAsync<{ key: string; result: Awaited<ReturnType<typeof listAuditEvents>>; noFurther: boolean }>>['state']
  page: Extract<Awaited<ReturnType<typeof listAuditEvents>>, { kind: 'page' }> | null
  noFurther: boolean
  updating: boolean
  filtered: boolean
  onRetry: () => void
  onPrevious: () => void
  onNext: () => void
}

function Body({ state, page, noFurther, updating, filtered, onRetry, onPrevious, onNext }: BodyProps) {
  if (state.status === 'loading') return <LoadingState label="Loading audit events from the MediBridge API" />
  if (state.status === 'error') {
    // The page replaces this view with the access-denied state.
    if (isApiError(state.error, 'forbidden')) return null
    return <ErrorState title="Unable to load audit events" message={state.error.message} onRetry={onRetry} />
  }
  if (!page) return null

  const { items, offset, mayHaveMore } = page
  const first = items.length ? offset + 1 : 0
  const last = offset + items.length
  const empty = items.length === 0
  const message = empty
    ? filtered
      ? 'No audit events match these filters'
      : 'No audit events have been recorded'
    : `Showing ${first}–${last} events${noFurther ? '. No further events' : ''}`

  return (
    <div aria-busy={updating || undefined} className={updating ? 'opacity-60 transition-opacity' : undefined}>
      {/* The one status message for the result (the stepper's range is not announced). */}
      <p
        role="status"
        className={empty || !noFurther ? 'sr-only' : 'mb-3 text-sm text-ink-secondary'}
      >
        {message}.
      </p>
      <Card bodyClassName="p-0">
        {empty ? (
          <EmptyState
            icon="search"
            title={message}
            description={
              filtered
                ? 'Filters match exactly. Check the spelling, widen the date range, or clear the filters.'
                : 'Events appear here once the backend records activity.'
            }
          />
        ) : (
          <AuditTable events={items} />
        )}
        <PageStepper
          noun="events"
          first={first}
          last={last}
          hasPrevious={offset > 0}
          hasNext={mayHaveMore && !noFurther}
          onPrevious={onPrevious}
          onNext={onNext}
          announce={false}
        />
      </Card>
    </div>
  )
}
