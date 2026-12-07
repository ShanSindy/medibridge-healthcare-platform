import { useDeferredValue, useMemo, useState } from 'react'
import { AppointmentStatusBadge } from '../components/domain/StatusBadges'
import { AsyncContent } from '../components/ui/AsyncContent'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { DataTable, type Column } from '../components/ui/DataTable'
import { SearchField, SelectField, type SelectOption } from '../components/ui/FormFields'
import { Icon } from '../components/ui/Icon'
import { Callout, DemoBadge, ResultCount } from '../components/ui/Misc'
import { Pagination } from '../components/ui/Pagination'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { useAsync } from '../hooks/useAsync'
import { DEMO_NOW, isSameLocalDay } from '../lib/clock'
import { formatTimeRange, formatWeekdayDate, matchesSearch } from '../lib/format'
import { paginate } from '../lib/pagination'
import { listDemoAppointments } from '../services/appointments'
import type { AppointmentDetails, AppointmentStatus } from '../types/domain'

/** Rows per page in the table (client-side; the API does not page yet). */
const PAGE_SIZE = 20

type StatusFilter = 'all' | AppointmentStatus
type RangeFilter = 'all' | 'today' | 'upcoming' | 'past'

const STATUS_OPTIONS: SelectOption<StatusFilter>[] = [
  { value: 'all', label: 'All statuses' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'completed', label: 'Completed' },
  { value: 'cancelled', label: 'Cancelled' },
]

const RANGE_OPTIONS: SelectOption<RangeFilter>[] = [
  { value: 'all', label: 'All dates' },
  { value: 'today', label: 'Today' },
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'past', label: 'Past' },
]

function inRange(appointment: AppointmentDetails, range: RangeFilter): boolean {
  const start = new Date(appointment.startsAt)
  switch (range) {
    case 'today':
      return isSameLocalDay(start, DEMO_NOW)
    case 'upcoming':
      return start >= DEMO_NOW
    case 'past':
      return start < DEMO_NOW
    default:
      return true
  }
}

const COLUMNS: Column<AppointmentDetails>[] = [
  {
    key: 'when',
    header: 'Date & time',
    cell: (appointment) => (
      <div>
        <p className="font-medium whitespace-nowrap text-ink">
          <time dateTime={appointment.startsAt}>{formatWeekdayDate(appointment.startsAt)}</time>
        </p>
        <p className="text-xs whitespace-nowrap text-ink-muted tabular-nums">
          {formatTimeRange(appointment.startsAt, appointment.endsAt)}
        </p>
      </div>
    ),
  },
  {
    key: 'patient',
    header: 'Patient',
    cell: (appointment) => (
      <div>
        <p className="font-medium text-ink">{appointment.patientName}</p>
        <p className="text-xs text-ink-muted">{appointment.patientMrn}</p>
      </div>
    ),
  },
  {
    key: 'provider',
    header: 'Provider',
    cell: (appointment) => (
      <div>
        <p>{appointment.providerName}</p>
        <p className="text-xs text-ink-muted">{appointment.providerSpecialty}</p>
      </div>
    ),
  },
  {
    key: 'reason',
    header: 'Reason',
    cell: (appointment) => appointment.reason ?? <span className="text-ink-muted">Not specified</span>,
  },
  {
    key: 'visit',
    header: 'Visit type',
    cell: (appointment) => (
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-ink-secondary">
        <Icon name={appointment.mode === 'telehealth' ? 'video' : 'pin'} className="size-4 text-ink-muted" />
        {appointment.location}
      </span>
    ),
  },
  {
    key: 'status',
    header: 'Status',
    cell: (appointment) => <AppointmentStatusBadge status={appointment.status} />,
  },
]

export function AppointmentsPage() {
  return DATA_SOURCE === 'api' ? <ApiAppointmentsUnavailable /> : <DemoAppointments />
}

/**
 * The schedule is not connected to the API yet. An API-mode build has no synthetic appointments,
 * so this says so rather than showing an empty or invented schedule.
 */
function ApiAppointmentsUnavailable() {
  return (
    <div className="space-y-6">
      <Callout title="Planned feature — schedule not connected" tone="info">
        The MediBridge backend stores appointments, but this page does not read them from the API yet. No
        appointment data is shown here.
      </Callout>
      <Card title="Schedule">
        <EmptyState
          icon="calendar"
          title="Appointment schedule not available"
          description="Appointments will be listed here once the schedule is connected to the MediBridge API."
        />
      </Card>
    </div>
  )
}

function DemoAppointments() {
  const { state, reload } = useAsync(listDemoAppointments)
  return (
    <AsyncContent
      state={state}
      onRetry={reload}
      loadingLabel="Loading appointments"
      errorTitle="Unable to load appointments"
    >
      {(appointments) => <AppointmentSchedule appointments={appointments} />}
    </AsyncContent>
  )
}

function AppointmentSchedule({ appointments }: { appointments: AppointmentDetails[] }) {
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [range, setRange] = useState<RangeFilter>('all')
  const [page, setPage] = useState(1)
  const deferredQuery = useDeferredValue(query)

  const filtered = useMemo(
    () =>
      appointments.filter(
        (appointment) =>
          (status === 'all' || appointment.status === status) &&
          inRange(appointment, range) &&
          matchesSearch(
            deferredQuery,
            appointment.patientName,
            appointment.patientMrn,
            appointment.providerName,
            appointment.providerSpecialty,
            appointment.reason,
          ),
      ),
    [appointments, status, range, deferredQuery],
  )

  const slice = paginate(filtered, page, PAGE_SIZE)
  const hasFilters = query !== '' || status !== 'all' || range !== 'all'
  const clearFilters = () => {
    setQuery('')
    setStatus('all')
    setRange('all')
    setPage(1)
  }

  return (
    <Card
      title="Appointment schedule"
      description="Synthetic visits generated relative to today’s date."
      actions={<DemoBadge />}
      bodyClassName="p-0"
    >
      <div className="flex flex-col gap-3 border-b border-line-subtle px-5 py-4 lg:flex-row lg:items-center">
        <SearchField
          label="Search appointments"
          placeholder="Search patient, provider or reason"
          value={query}
          onChange={(value) => {
            setQuery(value)
            setPage(1)
          }}
          className="lg:max-w-sm lg:flex-1"
        />
        <div className="grid grid-cols-2 gap-3 lg:flex">
          <SelectField
            label="Filter by date range"
            hideLabel
            value={range}
            options={RANGE_OPTIONS}
            onChange={(value) => {
              setRange(value)
              setPage(1)
            }}
            className="lg:w-40"
          />
          <SelectField
            label="Filter by status"
            hideLabel
            value={status}
            options={STATUS_OPTIONS}
            onChange={(value) => {
              setStatus(value)
              setPage(1)
            }}
            className="lg:w-44"
          />
        </div>
        <div className="lg:ml-auto">
          <ResultCount shown={filtered.length} total={appointments.length} noun="appointments" paginated />
        </div>
      </div>

      <DataTable
        caption="Appointments (synthetic demo data)"
        columns={COLUMNS}
        rows={slice.rows}
        getRowKey={(appointment) => appointment.id}
        minWidth="980px"
        emptyState={
          <EmptyState
            icon="calendar"
            title={hasFilters ? 'No appointments match your filters' : 'No appointments scheduled'}
            description={
              hasFilters ? 'Adjust the date range, status or search terms.' : 'Booked appointments will appear here.'
            }
            action={hasFilters ? <Button onClick={clearFilters}>Clear filters</Button> : undefined}
          />
        }
      />
      <Pagination slice={slice} noun="appointments" onPageChange={setPage} />
    </Card>
  )
}
