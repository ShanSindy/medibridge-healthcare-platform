import { useCallback, useDeferredValue, useMemo, useState } from 'react'
import { PatientStatusBadge } from '../components/domain/StatusBadges'
import { AsyncContent } from '../components/ui/AsyncContent'
import { AccessDeniedState } from '../components/auth/AccessDeniedState'
import { PatientDirectory } from '../components/patients/PatientDirectory'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { DataTable, type Column } from '../components/ui/DataTable'
import { SearchField, SelectField, type SelectOption } from '../components/ui/FormFields'
import { Avatar, DemoBadge, ResultCount } from '../components/ui/Misc'
import { Pagination } from '../components/ui/Pagination'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { useAsync } from '../hooks/useAsync'
import { useAuthSession } from '../hooks/useAuthSession'
import { paginate } from '../lib/pagination'
import {
  ageInYears,
  formatDate,
  formatDateOnly,
  formatGender,
  initials,
  matchesSearch,
  patientName,
  providerName,
} from '../lib/format'
import { hasPermission } from '../auth/permissions'
import type { AuthUser } from '../services/auth'
import { listPatients } from '../services/patients'
import { listProviders } from '../services/providers'
import type { Gender, Patient, PatientStatus, Provider, RecordSource } from '../types/domain'

/** Rows per page in the table (client-side; the API does not page yet). */
const PAGE_SIZE = 20

type StatusFilter = 'all' | PatientStatus
type GenderFilter = 'all' | Gender

const STATUS_OPTIONS: SelectOption<StatusFilter>[] = [
  { value: 'all', label: 'All statuses' },
  { value: 'active', label: 'Active' },
  { value: 'pending', label: 'Pending intake' },
  { value: 'inactive', label: 'Inactive' },
]

const GENDER_OPTIONS: SelectOption<GenderFilter>[] = [
  { value: 'all', label: 'All genders' },
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'other', label: 'Other' },
  { value: 'unknown', label: 'Unknown' },
]

export function PatientsPage() {
  return DATA_SOURCE === 'api' ? <ApiPatientsView /> : <DemoPatientsView />
}

/* ------------------------------------------------------------------ */
/* Demo mode                                                           */
/* ------------------------------------------------------------------ */

const fetchDemoDirectory = (signal: AbortSignal) =>
  Promise.all([listPatients({ source: 'demo', signal }), listProviders({ source: 'demo', signal })])

function DemoPatientsView() {
  const { state, reload } = useAsync(fetchDemoDirectory)
  return (
    <AsyncContent state={state} onRetry={reload} loadingLabel="Loading patients" errorTitle="Unable to load patients">
      {([patients, providers]) => <PatientRegistry patients={patients} providers={providers} source="demo" />}
    </AsyncContent>
  )
}

/* ------------------------------------------------------------------ */
/* API mode                                                            */
/* ------------------------------------------------------------------ */

function ApiPatientsView() {
  const { session } = useAuthSession()
  // The route guard shows sign-in while signed out; this only guards a render race.
  if (!session) return null
  // Keyed by session, so a new sign-in (even with an identical token) starts afresh.
  return <ApiPatients key={session.id} user={session.user} />
}

function ApiPatients({ user }: { user: AuthUser | null }) {
  // Set when the server refuses the role (e.g. it changed after sign-in).
  const [refused, setRefused] = useState(false)
  const onForbidden = useCallback(() => setRefused(true), [])
  // No request is made without patients:read; the backend still enforces it.
  if (refused || !hasPermission(user?.role, 'patients:read')) return <ForbiddenState user={user} />
  return <PatientDirectory canWrite={hasPermission(user?.role, 'patients:write')} onForbidden={onForbidden} />
}

function ForbiddenState({ user }: { user: AuthUser | null }) {
  return (
    <AccessDeniedState
      title="You don’t have access to patient records"
      user={user}
      explanation="Viewing patients requires the admin, clinician or scheduler role. Ask an administrator for access, or sign in with a different account."
    />
  )
}

/* ------------------------------------------------------------------ */
/* Shared registry table                                               */
/* ------------------------------------------------------------------ */

function NotAvailable() {
  return (
    <span className="text-ink-muted">
      <span aria-hidden="true">—</span>
      <span className="sr-only">Not available</span>
    </span>
  )
}

function patientIdentifier(patient: Patient): string {
  return patient.mrn ?? `ID ${patient.id}`
}

interface PatientRegistryProps {
  patients: Patient[]
  providers: Provider[]
  source: RecordSource
}

function PatientRegistry({ patients, providers, source }: PatientRegistryProps) {
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [gender, setGender] = useState<GenderFilter>('all')
  const [page, setPage] = useState(1)
  const deferredQuery = useDeferredValue(query)

  // Only show columns and filters for fields the data source actually provides.
  const available = useMemo(
    () => ({
      status: patients.some((p) => p.status !== null),
      contact: patients.some((p) => p.phone !== null || p.email !== null),
      provider: patients.some((p) => p.primaryProviderId !== null),
      lastVisit: patients.some((p) => p.lastVisit !== null),
      registration: patients.some((p) => p.registrationSource !== null),
    }),
    [patients],
  )

  const providerNames = useMemo(
    () => new Map(providers.map((provider) => [provider.id, providerName(provider)])),
    [providers],
  )

  const filtered = useMemo(
    () =>
      patients.filter(
        (patient) =>
          (status === 'all' || patient.status === status) &&
          (gender === 'all' || patient.gender === gender) &&
          matchesSearch(
            deferredQuery,
            patientName(patient),
            `${patient.lastName}, ${patient.firstName}`,
            patientIdentifier(patient),
            patient.email,
            patient.phone,
          ),
      ),
    [patients, status, gender, deferredQuery],
  )

  const slice = paginate(filtered, page, PAGE_SIZE)
  const hasFilters = query !== '' || status !== 'all' || gender !== 'all'
  const clearFilters = () => {
    setQuery('')
    setStatus('all')
    setGender('all')
    setPage(1)
  }

  const columns: Column<Patient>[] = [
    {
      key: 'patient',
      header: 'Patient',
      cell: (patient) => (
        <div className="flex items-center gap-3">
          <Avatar initials={initials(patient.firstName, patient.lastName)} />
          <div className="min-w-0">
            <p className="font-medium whitespace-nowrap text-ink">
              {patient.lastName}, {patient.firstName}
            </p>
            <p className="text-xs text-ink-muted">{patientIdentifier(patient)}</p>
          </div>
        </div>
      ),
    },
    {
      key: 'dob',
      header: 'Date of birth',
      className: 'whitespace-nowrap',
      cell: (patient) => (
        <div>
          <p className="tabular-nums">{formatDateOnly(patient.dateOfBirth)}</p>
          <p className="text-xs text-ink-muted">
            {ageInYears(patient.dateOfBirth)} yrs · {formatGender(patient.gender)}
          </p>
        </div>
      ),
    },
  ]

  if (available.contact) {
    columns.push({
      key: 'contact',
      header: 'Contact',
      cell: (patient) =>
        patient.phone || patient.email ? (
          <div className="text-sm">
            {patient.phone && <p className="tabular-nums">{patient.phone}</p>}
            {patient.email && <p className="text-xs text-ink-muted">{patient.email}</p>}
          </div>
        ) : (
          <NotAvailable />
        ),
    })
  }

  if (available.provider) {
    columns.push({
      key: 'provider',
      header: 'Primary provider',
      className: 'whitespace-nowrap',
      cell: (patient) =>
        patient.primaryProviderId !== null ? (
          (providerNames.get(patient.primaryProviderId) ?? <NotAvailable />)
        ) : patient.recordSource === 'demo' ? (
          <span className="text-ink-muted">Unassigned</span>
        ) : (
          <NotAvailable />
        ),
    })
  }

  if (available.lastVisit) {
    columns.push({
      key: 'lastVisit',
      header: 'Last visit',
      className: 'whitespace-nowrap',
      cell: (patient) =>
        patient.lastVisit ? (
          <span className="tabular-nums">{formatDate(patient.lastVisit)}</span>
        ) : patient.recordSource === 'demo' ? (
          <span className="text-ink-muted">No visits</span>
        ) : (
          <NotAvailable />
        ),
    })
  }

  if (available.registration) {
    columns.push({
      key: 'source',
      header: 'Source',
      className: 'whitespace-nowrap',
      cell: (patient) =>
        patient.registrationSource === 'hl7' ? (
          <Badge tone="brand">HL7 ADT^A04</Badge>
        ) : patient.registrationSource === 'manual' ? (
          <Badge>Manual entry</Badge>
        ) : (
          <NotAvailable />
        ),
    })
  }

  if (available.status) {
    columns.push({
      key: 'status',
      header: 'Status',
      cell: (patient) => (patient.status ? <PatientStatusBadge status={patient.status} /> : <NotAvailable />),
    })
  }

  const isDemo = source === 'demo'

  return (
    <Card
      title="Patient registry"
      description={
        isDemo ? (
          'Synthetic patients for demonstration — no real health information.'
        ) : (
          <>
            Records returned by the MediBridge API (<code className="font-mono text-xs">GET /patients</code>).
          </>
        )
      }
      actions={
        isDemo ? (
          <DemoBadge />
        ) : (
          <Badge tone="brand" icon>
            Live API data
          </Badge>
        )
      }
      bodyClassName="p-0"
    >
      <div className="flex flex-col gap-3 border-b border-line-subtle px-5 py-4 lg:flex-row lg:items-end">
        <SearchField
          label="Search patients"
          placeholder={isDemo ? 'Search by name, MRN, email or phone' : 'Search by name or patient ID'}
          value={query}
          onChange={(value) => {
            setQuery(value)
            setPage(1)
          }}
          className="lg:max-w-sm lg:flex-1"
        />
        <div className="grid grid-cols-2 gap-3 lg:flex">
          {available.status && (
            <SelectField
              label="Status"
              value={status}
              options={STATUS_OPTIONS}
              onChange={(value) => {
                setStatus(value)
                setPage(1)
              }}
              className="lg:w-44"
            />
          )}
          <SelectField
            label="Gender"
            value={gender}
            options={GENDER_OPTIONS}
            onChange={(value) => {
              setGender(value)
              setPage(1)
            }}
            className="lg:w-40"
          />
        </div>
        <div className="lg:ml-auto lg:pb-2">
          <ResultCount shown={filtered.length} total={patients.length} noun="patients" paginated />
        </div>
      </div>

      <DataTable
        caption={isDemo ? 'Patients (synthetic demo data)' : 'Patients (MediBridge API)'}
        columns={columns}
        rows={slice.rows}
        getRowKey={(patient) => `${patient.recordSource}-${patient.id}`}
        minWidth={columns.length > 3 ? '1040px' : '560px'}
        emptyState={
          <EmptyState
            icon="search"
            title={hasFilters ? 'No patients match your filters' : 'No patients found'}
            description={
              hasFilters
                ? 'Try a different name or identifier, or clear the filters.'
                : isDemo
                  ? 'Patients registered manually or via HL7 ADT^A04 will appear here.'
                  : 'The MediBridge API returned no patient records.'
            }
            action={hasFilters ? <Button onClick={clearFilters}>Clear filters</Button> : undefined}
          />
        }
      />
      <Pagination slice={slice} noun="patients" onPageChange={setPage} />
    </Card>
  )
}
