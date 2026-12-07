import { useDeferredValue, useMemo, useState } from 'react'
import { AppointmentCalendar } from '../components/appointments/AppointmentCalendar'
import { AppointmentStatusBadge } from '../components/domain/StatusBadges'
import { AsyncContent } from '../components/ui/AsyncContent'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { DataTable, type Column } from '../components/ui/DataTable'
import { SearchField, SelectField, type SelectOption } from '../components/ui/FormFields'
import { Icon } from '../components/ui/Icon'
import { Callout, DemoBadge, ResultCount } from '../components/ui/Misc'
import { Pagination } from '../components/ui/Pagination'
import { SegmentedControl } from '../components/ui/SegmentedControl'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { useAsync } from '../hooks/useAsync'
import { DEMO_NOW, isSameLocalDay } from '../lib/clock'
import { formatTime, formatTimeRange, formatWeekdayDate, matchesSearch } from '../lib/format'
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
      {(appointments) => <AppointmentWorkspace appointments={appointments} />}
    </AsyncContent>
  )
}

type Layout = 'calendar' | 'list'

const LAYOUT_OPTIONS: Array<{ value: Layout; label: string }> = [
  { value: 'calendar', label: 'Calendar' },
  { value: 'list', label: 'List' },
]

const UPCOMING_LIMIT = 5

/**
 * The demo schedule: provider and status filters shared by a read-only calendar (month, week, day)
 * and the searchable list, beside a summary of the next scheduled visits. Scheduling changes are
 * out of scope (M7); nothing here writes.
 */
function AppointmentWorkspace({ appointments }: { appointments: AppointmentDetails[] }) {
  const [layout, setLayout] = useState<Layout>('calendar')
  const [providerName, setProviderName] = useState('all')
  const [status, setStatus] = useState<StatusFilter>('all')

  const providers = useMemo(
    () => [...new Set(appointments.map((appointment) => appointment.providerName))],
    [appointments],
  )
  const providerOptions: SelectOption<string>[] = [
    { value: 'all', label: 'All providers' },
    ...providers.map((name) => ({ value: name, label: name })),
  ]
  const filtered = appointments.filter(
    (appointment) =>
      (providerName === 'all' || appointment.providerName === providerName) &&
      (status === 'all' || appointment.status === status),
  )

  return (
    <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0 space-y-4">
        <div className="flex flex-col gap-3 rounded-panel border border-line bg-surface px-5 py-4 shadow-panel md:flex-row md:flex-wrap md:items-end">
          <div>
            <p className="mb-1.5 text-sm font-medium text-ink">Layout</p>
            <SegmentedControl label="Layout" options={LAYOUT_OPTIONS} value={layout} onChange={setLayout} />
          </div>
          <div className="grid grid-cols-2 gap-3 md:flex">
            <SelectField
              label="Provider"
              value={providerName}
              options={providerOptions}
              onChange={setProviderName}
              className="md:w-56"
            />
            <SelectField label="Status" value={status} options={STATUS_OPTIONS} onChange={setStatus} className="md:w-44" />
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 md:ml-auto md:pb-1.5">
            <ResultCount shown={filtered.length} total={appointments.length} noun="appointments" />
            <DemoBadge />
          </div>
        </div>

        {layout === 'calendar' ? (
          <Card className="overflow-hidden" bodyClassName="p-0">
            <AppointmentCalendar appointments={filtered} today={DEMO_NOW} />
          </Card>
        ) : (
          <AppointmentSchedule appointments={filtered} />
        )}
      </div>

      <UpcomingAppointments appointments={filtered} />
    </div>
  )
}

/** The next scheduled visits from now, in time order (cancelled and past visits excluded). */
function UpcomingAppointments({ appointments }: { appointments: AppointmentDetails[] }) {
  const upcoming = appointments
    .filter((appointment) => appointment.status === 'scheduled' && new Date(appointment.startsAt) >= DEMO_NOW)
    .sort((a, b) => a.startsAt.localeCompare(b.startsAt))
  const today = upcoming.filter((appointment) => isSameLocalDay(new Date(appointment.startsAt), DEMO_NOW)).length
  const telehealth = upcoming.filter((appointment) => appointment.mode === 'telehealth').length

  return (
    <section aria-label="Upcoming appointments" className="self-start rounded-panel border border-line bg-surface shadow-panel">
      <header className="border-b border-line-subtle px-5 py-4">
        <h2 className="text-section font-semibold text-ink">Upcoming</h2>
        <p className="text-sm text-ink-secondary">Scheduled visits from now, matching the filters</p>
      </header>
      <dl className="grid grid-cols-3 divide-x divide-line-subtle border-b border-line-subtle text-center">
        {[
          ['Scheduled', upcoming.length],
          ['Later today', today],
          ['Telehealth', telehealth],
        ].map(([label, value]) => (
          <div key={label} className="px-2 py-3">
            <dt className="text-xs text-ink-secondary">{label}</dt>
            <dd className="text-xl font-semibold text-ink tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {upcoming.length === 0 ? (
        <p className="px-5 py-6 text-sm text-ink-muted">No scheduled visits ahead for these filters.</p>
      ) : (
        <ul className="divide-y divide-line-subtle">
          {upcoming.slice(0, UPCOMING_LIMIT).map((appointment) => (
            <li key={appointment.id} className="px-5 py-3">
              <p className="text-xs font-semibold text-ink-secondary">
                <time dateTime={appointment.startsAt}>
                  {formatWeekdayDate(appointment.startsAt)} · {formatTime(appointment.startsAt)}
                </time>
              </p>
              <p className="text-sm font-medium text-ink">{appointment.patientName}</p>
              <p className="truncate text-xs text-ink-secondary">
                {appointment.reason ?? 'No reason recorded'} · {appointment.providerName}
              </p>
            </li>
          ))}
        </ul>
      )}
      {upcoming.length > UPCOMING_LIMIT && (
        <p className="border-t border-line-subtle px-5 py-3 text-xs text-ink-secondary">
          {upcoming.length - UPCOMING_LIMIT} more in the calendar
        </p>
      )}
    </section>
  )
}

/** Searchable, paginated list layout; provider and status filters come from the workspace. */
function AppointmentSchedule({ appointments }: { appointments: AppointmentDetails[] }) {
  const [query, setQuery] = useState('')
  const [range, setRange] = useState<RangeFilter>('all')
  const [page, setPage] = useState(1)
  const deferredQuery = useDeferredValue(query)

  const filtered = useMemo(
    () =>
      appointments.filter(
        (appointment) =>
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
    [appointments, range, deferredQuery],
  )

  const slice = paginate(filtered, page, PAGE_SIZE)
  const hasFilters = query !== '' || range !== 'all'
  const clearFilters = () => {
    setQuery('')
    setRange('all')
    setPage(1)
  }

  return (
    <Card
      title="Appointment schedule"
      description="Synthetic visits generated relative to today’s date."
      bodyClassName="p-0"
    >
      <div className="flex flex-col gap-3 border-b border-line-subtle px-5 py-4 lg:flex-row lg:items-end">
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
        <div className="lg:flex">
          <SelectField
            label="Date range"
            value={range}
            options={RANGE_OPTIONS}
            onChange={(value) => {
              setRange(value)
              setPage(1)
            }}
            className="lg:w-40"
          />
        </div>
        <div className="lg:ml-auto lg:pb-2">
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
            title={hasFilters ? 'No appointments match your search' : 'No appointments for these filters'}
            description={
              hasFilters ? 'Adjust the date range or search terms.' : 'Change the provider or status filter above.'
            }
            action={hasFilters ? <Button onClick={clearFilters}>Clear search</Button> : undefined}
          />
        }
      />
      <Pagination slice={slice} noun="appointments" onPageChange={setPage} />
    </Card>
  )
}
