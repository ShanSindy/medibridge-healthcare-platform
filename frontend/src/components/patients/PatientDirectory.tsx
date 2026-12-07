/**
 * API-mode patient directory: server-side search and paging of `GET /patients`, a profile drawer,
 * and registration and editing for roles with `patients:write`.
 *
 * - Every list request is paged (`limit`/`offset`), so the complete directory is never downloaded.
 *   The total is the backend's `X-Total-Count`.
 * - Typing is debounced; Enter searches at once. Each search or page change replaces the request,
 *   and `useAsync` aborts the superseded one and ignores its response.
 * - The write controls (and the form) are mounted only for a role with `patients:write`; the
 *   backend still enforces every permission.
 * - Only the fields the backend stores are shown: name, date of birth, gender and the patient ID.
 */
import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { searchPatients } from '../../api/directory'
import type { ListResult } from '../../api/pagination'
import { useAsync } from '../../hooks/useAsync'
import { ageInYears, formatDateOnly, formatGender, initials } from '../../lib/format'
import { isApiError } from '../../services/http'
import type { Patient } from '../../types/domain'
import { PageActions } from '../layout/PageHeader'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { DataTable, type Column } from '../ui/DataTable'
import { TextField } from '../ui/FormFields'
import { Icon } from '../ui/Icon'
import { Avatar, Callout } from '../ui/Misc'
import { Pagination } from '../ui/Pagination'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { PatientFormDialog, type PatientFormMode } from './PatientFormDialog'
import { PatientProfileDrawer } from './PatientProfileDrawer'

export const PAGE_SIZE = 25
const SEARCH_DELAY_MS = 300

interface Filters {
  family: string
  given: string
  identifier: string
}

const NO_FILTERS: Filters = { family: '', given: '', identifier: '' }

const hasAny = (filters: Filters) => Object.values(filters).some((value) => value.trim() !== '')
const sameFilters = (a: Filters, b: Filters) =>
  a.family.trim() === b.family.trim() && a.given.trim() === b.given.trim() && a.identifier.trim() === b.identifier.trim()

interface Loaded {
  /** The search and page this result belongs to, to tell a current result from a superseded one. */
  key: string
  result: ListResult<Patient>
}

interface Props {
  /** The role holds `patients:write`. */
  canWrite: boolean
  /** Called when the server refuses the role (403), e.g. after a role change. */
  onForbidden: () => void
}

export function PatientDirectory({ canWrite, onForbidden }: Props) {
  const [draft, setDraft] = useState<Filters>(NO_FILTERS)
  const [applied, setApplied] = useState<Filters>(NO_FILTERS)
  const [page, setPage] = useState(1)
  const [profile, setProfile] = useState<{ id: number; name: string; version: number } | null>(null)
  const [form, setForm] = useState<PatientFormMode | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Debounce typing; an unchanged search (e.g. only spaces added) sends nothing new.
  useEffect(() => {
    if (sameFilters(draft, applied)) return
    const timer = setTimeout(() => {
      setApplied(draft)
      setPage(1)
    }, SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [draft, applied])

  const key = JSON.stringify([applied.family.trim(), applied.given.trim(), applied.identifier.trim(), page])
  const fetchPage = useCallback(
    async (signal: AbortSignal): Promise<Loaded> => {
      const search = (offset: number) => searchPatients({ ...applied, page: { limit: PAGE_SIZE, offset } }, { signal })
      let result = await search((page - 1) * PAGE_SIZE)
      // A page past the end (the total shrank, e.g. records removed elsewhere): show the last page.
      if (result.kind === 'page' && result.items.length === 0 && result.offset > 0 && result.total) {
        result = await search((Math.ceil(result.total / PAGE_SIZE) - 1) * PAGE_SIZE)
      }
      return { key, result }
    },
    // `key` captures applied and page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  )
  const list = useAsync(fetchPage)
  const loaded = list.state.status === 'success' ? list.state.data : null
  const result = loaded?.result.kind === 'page' ? loaded.result : null
  const updating = (loaded !== null && loaded.key !== key) || list.refreshing

  const forbidden = list.state.status === 'error' && isApiError(list.state.error, 'forbidden')
  useEffect(() => {
    if (forbidden) onForbidden()
  }, [forbidden, onForbidden])

  function searchNow(event: FormEvent) {
    event.preventDefault()
    setApplied(draft)
    setPage(1)
  }

  function clearSearch() {
    setDraft(NO_FILTERS)
    setApplied(NO_FILTERS)
    setPage(1)
  }

  function saved(patient: Patient, mode: PatientFormMode) {
    setForm(null)
    const name = `${patient.firstName} ${patient.lastName}`
    setNotice(mode.kind === 'create' ? `Registered ${name} (patient ID ${patient.id}).` : `Saved changes to ${name}.`)
    list.refresh()
    if (mode.kind === 'edit' && profile?.id === patient.id) {
      setProfile({ id: patient.id, name, version: profile.version + 1 })
    }
  }

  return (
    <div className="space-y-4">
      {canWrite && (
        <PageActions>
          <Button variant="primary" onClick={() => setForm({ kind: 'create' })}>
            <Icon name="users" className="size-4" />
            Register patient
          </Button>
        </PageActions>
      )}

      <div role="status" aria-live="polite">
        {notice && (
          <Callout tone="success" title={notice}>
            The directory has been refreshed.
          </Callout>
        )}
      </div>

      <Card
        title="Patient directory"
        description="Search the records stored in MediBridge. Name searches match the beginning of the name."
        actions={
          <div className="flex items-center gap-2">
            <Badge tone="brand" icon>
              Live API data
            </Badge>
            <Button size="sm" variant="ghost" onClick={list.refresh} aria-label="Refresh patients" disabled={updating}>
              <Icon name="refresh" className="size-4" />
              <span className="max-sm:sr-only">Refresh</span>
            </Button>
          </div>
        }
        bodyClassName="p-0"
      >
        <form
          role="search"
          aria-label="Search patients"
          onSubmit={searchNow}
          className="grid gap-3 border-b border-line-subtle px-5 py-4 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_auto] lg:items-end"
        >
          <TextField
            label="Last name"
            value={draft.family}
            maxLength={100}
            autoComplete="off"
            onChange={(family) => setDraft((current) => ({ ...current, family }))}
          />
          <TextField
            label="First name"
            value={draft.given}
            maxLength={100}
            autoComplete="off"
            onChange={(given) => setDraft((current) => ({ ...current, given }))}
          />
          <TextField
            label="Identifier"
            hint="Exact match, e.g. system|value"
            value={draft.identifier}
            maxLength={356}
            autoComplete="off"
            onChange={(identifier) => setDraft((current) => ({ ...current, identifier }))}
          />
          <div className="flex gap-2 sm:col-span-2 lg:col-span-1 lg:mb-[1.375rem]">
            <Button type="submit" variant="primary">
              <Icon name="search" className="size-4" />
              Search
            </Button>
            <Button onClick={clearSearch} disabled={!hasAny(draft) && !hasAny(applied)}>
              Clear search
            </Button>
          </div>
        </form>

        <DirectoryBody
          state={list.state}
          result={result}
          updating={updating}
          searched={hasAny(applied)}
          canWrite={canWrite}
          onRetry={list.reload}
          onOpen={(patient) => setProfile({ id: patient.id, name: `${patient.firstName} ${patient.lastName}`, version: 0 })}
          onEdit={(patient) => setForm({ kind: 'edit', id: patient.id })}
          onPageChange={setPage}
        />
      </Card>

      {profile && (
        <PatientProfileDrawer
          key={`${profile.id}:${profile.version}`}
          patientId={profile.id}
          fallbackName={profile.name}
          canWrite={canWrite}
          onEdit={() => setForm({ kind: 'edit', id: profile.id })}
          onClose={() => setProfile(null)}
        />
      )}
      {canWrite && form && <PatientFormDialog mode={form} onSaved={saved} onClose={() => setForm(null)} />}
    </div>
  )
}

interface BodyProps {
  state: ReturnType<typeof useAsync<Loaded>>['state']
  result: Extract<ListResult<Patient>, { kind: 'page' }> | null
  updating: boolean
  searched: boolean
  canWrite: boolean
  onRetry: () => void
  onOpen: (patient: Patient) => void
  onEdit: (patient: Patient) => void
  onPageChange: (page: number) => void
}

function DirectoryBody({ state, result, updating, searched, canWrite, onRetry, onOpen, onEdit, onPageChange }: BodyProps) {
  if (state.status === 'loading') return <LoadingState label="Loading patients from the MediBridge API" />
  if (state.status === 'error') {
    if (isApiError(state.error, 'forbidden')) return null
    return (
      <div className="p-5">
        <ErrorState title="Unable to load patients" message={state.error.message} onRetry={onRetry} />
      </div>
    )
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
        ? 'No patients match this search'
        : 'No patients are registered yet'
      : `Showing ${first}–${last}${total !== null ? ` of ${total}` : ''} ${shownTotal === 1 ? 'patient' : 'patients'}`

  const today = new Date()
  const columns: Column<Patient>[] = [
    {
      key: 'patient',
      header: 'Patient',
      cell: (patient) => (
        <div className="flex items-center gap-3">
          <Avatar initials={initials(patient.firstName, patient.lastName)} />
          <button
            type="button"
            aria-haspopup="dialog"
            onClick={() => onOpen(patient)}
            className="min-w-0 rounded-control text-left font-medium text-accent-ink underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
          >
            {patient.lastName}, {patient.firstName}
          </button>
        </div>
      ),
    },
    { key: 'id', header: 'Patient ID', cell: (patient) => <span className="font-mono text-xs text-ink-secondary">{patient.id}</span> },
    {
      key: 'dob',
      header: 'Date of birth',
      cell: (patient) => (
        <span className="whitespace-nowrap">
          {formatDateOnly(patient.dateOfBirth)}
          <span className="text-ink-muted"> · {ageInYears(patient.dateOfBirth, today)} yrs</span>
        </span>
      ),
    },
    { key: 'gender', header: 'Gender', cell: (patient) => formatGender(patient.gender) },
  ]
  if (canWrite) {
    columns.push({
      key: 'actions',
      header: 'Actions',
      hideHeader: true,
      className: 'text-right',
      cell: (patient) => (
        <Button size="sm" variant="ghost" onClick={() => onEdit(patient)} aria-label={`Edit ${patient.firstName} ${patient.lastName}`}>
          Edit
        </Button>
      ),
    })
  }

  return (
    <div aria-busy={updating || undefined} className={updating ? 'opacity-60 transition-opacity' : undefined}>
      {/* One status message for the result; when empty, the empty state below shows it visibly. */}
      <p
        role="status"
        data-testid="patient-result-status"
        className={
          items.length === 0 ? 'sr-only' : 'border-b border-line-subtle px-5 py-2.5 text-sm text-ink-secondary tabular-nums'
        }
      >
        {items.length === 0 ? `${message}.` : message}
      </p>
      <DataTable
        caption="Patients (MediBridge API)"
        columns={columns}
        rows={items}
        getRowKey={(patient) => patient.id}
        minWidth="640px"
        emptyState={
          <EmptyState
            icon="search"
            title={message}
            description={
              searched
                ? 'Name searches match the beginning of the last or first name. An identifier must match exactly, including its system if you give one.'
                : canWrite
                  ? 'Register a patient to add the first record.'
                  : 'Records appear here once they are registered.'
            }
          />
        }
      />
      <Pagination
        slice={{ page, pageCount, first, last, total: shownTotal }}
        noun="patients"
        onPageChange={onPageChange}
        announce={false}
      />
    </div>
  )
}
