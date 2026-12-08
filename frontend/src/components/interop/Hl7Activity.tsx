/**
 * HL7 message-processing activity (API mode, admin only): `GET /hl7/messages`, newest first.
 *
 * It shows metadata only (when a message arrived, its type and status, who sent it). The endpoint
 * returns no message content and no patient data, and this page never submits a message.
 * The backend sends no total, so the page states only the range on screen. "Next" is a hint: a
 * full page can be followed by an empty one, which is reported without leaving the current page.
 */
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { listHl7Messages, type Hl7MessageActivity, type Hl7MessageQuery } from '../../api/activity'
import { fail } from '../../api/validate'
import { cx } from '../../lib/cx'
import { isApiError } from '../../services/http'
import type { AuthUser } from '../../services/auth'
import { AccessDeniedState } from '../auth/AccessDeniedState'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { DataTable, type Column } from '../ui/DataTable'
import { SelectField, TextField } from '../ui/FormFields'
import { Icon } from '../ui/Icon'
import { PageStepper } from '../ui/PageStepper'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { useGuardedLoad } from './useGuardedLoad'

export const HL7_PAGE_SIZE = 25

type Filters = Omit<Hl7MessageQuery, 'page'>

interface Draft {
  messageType: '' | 'ADT^A04' | 'ADT^A08'
  sendingApplication: string
  sendingFacility: string
  /** `datetime-local` values (local time, no zone). */
  receivedFrom: string
  receivedTo: string
}

const NO_DRAFT: Draft = { messageType: '', sendingApplication: '', sendingFacility: '', receivedFrom: '', receivedTo: '' }

const TYPE_OPTIONS = [
  { value: '', label: 'All types' },
  { value: 'ADT^A04', label: 'ADT^A04 · Register patient' },
  { value: 'ADT^A08', label: 'ADT^A08 · Update patient' },
] as const

const TYPE_LABELS: Record<string, string> = {
  'ADT^A04': 'ADT^A04 · Register patient',
  'ADT^A08': 'ADT^A08 · Update patient',
}

interface Loaded {
  filters: Filters
  offset: number
  items: Hl7MessageActivity[]
  /** The page after this one was requested and was empty. */
  endReached: boolean
}

/** A local `datetime-local` value as an ISO instant, or undefined when empty or not a date. */
function toInstant(value: string): string | undefined {
  if (!value) return undefined
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString()
}

function toFilters(draft: Draft): Filters {
  return {
    messageType: draft.messageType || undefined,
    sendingApplication: draft.sendingApplication.trim() || undefined,
    sendingFacility: draft.sendingFacility.trim() || undefined,
    receivedFrom: toInstant(draft.receivedFrom),
    receivedTo: toInstant(draft.receivedTo),
  }
}

const hasFilters = (filters: Filters) => Object.values(filters).some((value) => value !== undefined)

async function fetchPage(filters: Filters, offset: number, signal: AbortSignal): Promise<Hl7MessageActivity[]> {
  const result = await listHl7Messages({ ...filters, page: { limit: HL7_PAGE_SIZE, offset } }, { signal })
  if (result.kind !== 'page') fail('items')
  return result.items
}

const timeFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'medium' })
const zoneName = Intl.DateTimeFormat().resolvedOptions().timeZone

const COLUMNS: Column<Hl7MessageActivity>[] = [
  {
    key: 'received',
    header: 'Received',
    cell: (row) => <time dateTime={row.receivedAt}>{timeFormat.format(new Date(row.receivedAt))}</time>,
  },
  { key: 'type', header: 'Message type', cell: (row) => TYPE_LABELS[row.messageType] ?? row.messageType },
  {
    key: 'status',
    header: 'Status',
    // Only the one status the backend documents gets a tone; any other value is shown as sent.
    cell: (row) => (
      <Badge tone={row.status === 'processed' ? 'success' : 'neutral'} icon>
        {row.status}
      </Badge>
    ),
  },
  { key: 'application', header: 'Sending application', cell: (row) => row.sendingApplication },
  { key: 'facility', header: 'Sending facility', cell: (row) => row.sendingFacility },
  { key: 'id', header: 'ID', cell: (row) => row.id, className: 'text-right' },
]

export function Hl7Activity({ user }: { user: AuthUser | null }) {
  const [draft, setDraft] = useState<Draft>(NO_DRAFT)
  const [rangeError, setRangeError] = useState<string | null>(null)
  const { state, busy, run } = useGuardedLoad<Loaded>()
  // What "Try again" repeats: the last action the user started.
  const retry = useRef<() => void>(() => {})

  const load = useCallback(
    (filters: Filters, offset: number, keep: boolean) => {
      const task = async (signal: AbortSignal): Promise<Loaded> => ({
        filters,
        offset,
        items: await fetchPage(filters, offset, signal),
        endReached: false,
      })
      retry.current = () => run(task, false)
      run(task, keep)
    },
    [run],
  )

  useEffect(() => {
    // Mount: the newest page, unfiltered. (Under StrictMode the effect runs twice; the second request
    // supersedes the first.)
    load({}, 0, false)
  }, [load])

  const current = state.status === 'success' ? state.data : null

  function apply(event: FormEvent) {
    event.preventDefault()
    const filters = toFilters(draft)
    if (filters.receivedFrom && filters.receivedTo && filters.receivedTo <= filters.receivedFrom) {
      setRangeError('The end must be later than the start.')
      return
    }
    setRangeError(null)
    load(filters, 0, true)
  }
  function clear() {
    setDraft(NO_DRAFT)
    setRangeError(null)
    load({}, 0, true)
  }
  function move(loaded: Loaded, offset: number) {
    const task = async (signal: AbortSignal): Promise<Loaded> => {
      const items = await fetchPage(loaded.filters, offset, signal)
      // A page after the last one comes back empty: keep showing the current page and say so.
      if (items.length === 0 && offset > loaded.offset) return { ...loaded, endReached: true }
      return { ...loaded, offset, items, endReached: false }
    }
    retry.current = () => run(task, false)
    run(task, true)
  }

  const set = <K extends keyof Draft>(name: K, value: Draft[K]) => setDraft((value0) => ({ ...value0, [name]: value }))
  const canClear = current !== null && (hasFilters(current.filters) || JSON.stringify(draft) !== JSON.stringify(NO_DRAFT))

  return (
    <Card
      title="Message-processing activity"
      description="Metadata about HL7 messages the backend has processed, newest first. No message content or patient data is shown."
    >
      <form role="search" aria-label="Filter HL7 messages" onSubmit={apply} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <SelectField
            label="Message type"
            value={draft.messageType}
            options={TYPE_OPTIONS}
            onChange={(value) => set('messageType', value)}
          />
          <TextField
            label="Sending application"
            hint="Exact text"
            value={draft.sendingApplication}
            maxLength={100}
            autoComplete="off"
            onChange={(value) => set('sendingApplication', value)}
          />
          <TextField
            label="Sending facility"
            hint="Exact text"
            value={draft.sendingFacility}
            maxLength={100}
            autoComplete="off"
            onChange={(value) => set('sendingFacility', value)}
          />
          <DateTimeField label="Received from" value={draft.receivedFrom} onChange={(value) => set('receivedFrom', value)} />
          <DateTimeField
            label="Received to"
            value={draft.receivedTo}
            error={rangeError ?? undefined}
            onChange={(value) => set('receivedTo', value)}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary">
            <Icon name="search" className="size-4" />
            Apply filters
          </Button>
          <Button onClick={clear} disabled={!canClear}>
            Clear filters
          </Button>
          <Badge tone="brand" icon>
            Live API data
          </Badge>
          <Button
            className="sm:ml-auto"
            disabled={current === null || busy}
            onClick={() => current && load(current.filters, current.offset, true)}
          >
            <Icon name="refresh" className={cx('size-4', busy && 'animate-spin motion-reduce:animate-none')} />
            Refresh
          </Button>
        </div>
      </form>

      <div className="mt-5">
        {state.status === 'loading' && <LoadingState label="Loading HL7 message activity" rows={5} />}
        {state.status === 'error' &&
          (isApiError(state.error, 'forbidden') ? (
            <AccessDeniedState
              title="You don’t have access to HL7 message activity"
              user={user}
              explanation="Only administrators can view HL7 message activity. Ask an administrator for access, or sign in with a different account."
            />
          ) : (
            <ErrorState
              title="Unable to load HL7 message activity"
              message={state.error.message}
              onRetry={() => retry.current()}
            />
          ))}
        {current && <Activity loaded={current} busy={busy} onMove={(offset) => move(current, offset)} />}
      </div>
    </Card>
  )
}

function Activity({ loaded, busy, onMove }: { loaded: Loaded; busy: boolean; onMove: (offset: number) => void }) {
  const { items, offset, filters, endReached } = loaded
  const first = items.length ? offset + 1 : 0
  const last = offset + items.length
  const filtered = hasFilters(filters)
  const message =
    items.length === 0
      ? filtered
        ? 'No messages match these filters.'
        : offset > 0
          ? 'No messages on this page.'
          : 'No messages recorded yet.'
      : `Showing ${first}–${last}, newest first${endReached ? '. No further messages.' : ''}`
  return (
    <div aria-busy={busy || undefined} className={cx('space-y-3', busy && 'opacity-60 transition-opacity')}>
      <p role="status" data-testid="hl7-result-status" className="text-sm text-ink-secondary tabular-nums">
        {message}
      </p>
      {items.length > 0 && (
        <p className="text-xs text-ink-muted">Times are shown in {zoneName}.</p>
      )}
      <div className="overflow-hidden rounded-panel border border-line">
        <DataTable
          caption="HL7 message activity"
          columns={COLUMNS}
          rows={items}
          getRowKey={(row) => row.id}
          minWidth="760px"
          emptyState={
            <EmptyState
              icon="inbox"
              title={filtered ? 'No messages match these filters' : 'No HL7 messages have been recorded yet'}
              description={filtered ? 'Try different filters, or clear them.' : 'Messages appear here once the backend has processed one.'}
            />
          }
        />
        <PageStepper
          noun="messages"
          first={first}
          last={last}
          hasPrevious={offset > 0}
          hasNext={items.length === HL7_PAGE_SIZE && !endReached}
          onPrevious={() => onMove(Math.max(0, offset - HL7_PAGE_SIZE))}
          onNext={() => onMove(offset + HL7_PAGE_SIZE)}
          announce={false}
        />
      </div>
    </div>
  )
}

interface DateTimeFieldProps {
  label: string
  value: string
  onChange: (value: string) => void
  error?: string
}

/** A date-and-time input in the user's local time (the filter is sent as an ISO instant). */
function DateTimeField({ label, value, onChange, error }: DateTimeFieldProps) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">
        {label}
      </label>
      <input
        id={id}
        type="datetime-local"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(event) => onChange(event.target.value)}
        className={cx(
          'block w-full rounded-control border-0 bg-surface px-3 py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden',
          error && 'ring-2 ring-danger-fg focus:ring-danger-fg',
        )}
      />
      {error && (
        <p id={`${id}-error`} className="mt-1.5 flex items-start gap-1 text-xs font-medium text-danger-fg">
          <Icon name="xCircle" className="mt-px size-3.5 shrink-0" />
          {error}
        </p>
      )}
    </div>
  )
}
