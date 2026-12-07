import type { ReactNode } from 'react'
import { AppointmentStatusBadge } from '../components/domain/StatusBadges'
import { ApiOverview } from '../components/dashboard/ApiOverview'
import { AboutFigures } from '../components/dashboard/AboutFigures'
import { DashboardToolbar } from '../components/dashboard/DashboardToolbar'
import { SystemStatusCard } from '../components/dashboard/SystemStatusCard'
import {
  AppointmentActivityCard,
  DemographicsCard,
  Hl7ActivityCard,
  RegistrationTrendCard,
} from '../components/dashboard/TrendCards'
import { AsyncContent } from '../components/ui/AsyncContent'
import { Badge } from '../components/ui/Badge'
import { Card } from '../components/ui/Card'
import { Icon, type IconName } from '../components/ui/Icon'
import { DemoBadge } from '../components/ui/Misc'
import { StatCard, StatGrid } from '../components/ui/StatCard'
import { EmptyState } from '../components/ui/States'
import { DATA_SOURCE } from '../config/api'
import { useAsync } from '../hooks/useAsync'
import { DEMO_NOW } from '../lib/clock'
import { cx, focusRing } from '../lib/cx'
import {
  durationMinutes,
  formatNumber,
  formatRelative,
  formatTime,
} from '../lib/format'
import { routeHref } from '../routes'
import { getDashboardOverview } from '../services/dashboard'
import { getSystemStatus } from '../services/systemStatus'
import type {
  ActivityCategory,
  ActivityEvent,
  AppointmentDetails,
  AppointmentStatus,
  DashboardOverview,
} from '../types/domain'

export function OverviewPage() {
  return DATA_SOURCE === 'api' ? <ApiOverview /> : <DemoOverview />
}

const fetchDemoStatus = (signal: AbortSignal) => getSystemStatus({ source: 'demo', signal })

function DemoOverview() {
  const overview = useAsync(getDashboardOverview)
  const status = useAsync(fetchDemoStatus)
  const refreshing = overview.refreshing || status.refreshing

  function refreshAll() {
    overview.refresh()
    status.refresh()
  }

  const systemStatus = <SystemStatusCard state={status.state} checkedAt={status.lastSuccessAt} />

  return (
    <div className="space-y-6">
      <DashboardToolbar
        lastRefreshedAt={overview.lastSuccessAt}
        refreshing={refreshing}
        disabled={overview.state.status === 'loading' || refreshing}
        onRefresh={refreshAll}
        badge={<DemoBadge />}
      />

      <AsyncContent
        state={overview.state}
        onRetry={overview.reload}
        loadingLabel="Loading dashboard"
        errorTitle="Unable to load dashboard"
      >
        {(data) => <OverviewContent data={data} systemStatus={systemStatus} />}
      </AsyncContent>

      {/* Placed beside the activity feed once the dashboard has loaded; on its own until then. */}
      {overview.state.status !== 'success' && systemStatus}
    </div>
  )
}

/** Specialties with their provider counts, as a compact two-column list (the counts are small and similar). */
function SpecialtyList({ rows }: { rows: DashboardOverview['providersBySpecialty'] }) {
  return (
    <ul aria-label="Providers by specialty" className="grid gap-x-6 sm:grid-cols-2">
      {rows.map((row) => (
        <li key={row.label} className="flex items-baseline justify-between gap-3 border-b border-line-subtle py-2 text-sm">
          <span data-label className="min-w-0 text-ink">
            {row.label}
          </span>
          <span data-count className="font-semibold text-ink tabular-nums">
            {row.count}
          </span>
        </li>
      ))}
    </ul>
  )
}

function OverviewContent({ data, systemStatus }: { data: DashboardOverview; systemStatus: ReactNode }) {
  const { summary, trends, demographics, todaysAppointments, recentActivity, providersBySpecialty } = data

  return (
    <div className="space-y-6">
      <StatGrid>
        <StatCard
          label="Total patients"
          value={formatNumber(summary.patients.total)}
          detail={`${summary.patients.active} active · ${summary.patients.pending} pending intake`}
          href={routeHref('/patients')}
          linkLabel="View patients"
        />
        <StatCard
          label="Providers"
          value={formatNumber(summary.providers.total)}
          detail={`${summary.providers.acceptingNewPatients} accepting new patients · ${providersBySpecialty.length} specialties`}
          href={routeHref('/providers')}
          linkLabel="View directory"
        />
        <StatCard
          label="Upcoming appointments"
          value={formatNumber(summary.appointments.upcomingWeek)}
          detail={`Scheduled in the next 7 days · ${summary.appointments.today} on today’s schedule`}
          href={routeHref('/appointments')}
          linkLabel="Open calendar"
        />
        <StatCard
          label="HL7 messages (24h)"
          value={formatNumber(summary.integration.hl7Messages24h)}
          detail={`${summary.integration.hl7Failures24h} rejected · ${formatNumber(summary.integration.fhirRequests24h)} FHIR requests`}
          href={routeHref('/hl7')}
          linkLabel="Integration details"
        />
      </StatGrid>

      {/* Primary: today's work, with the care team and population beside it. */}
      <div className="grid gap-6 xl:grid-cols-3">
        <Card
          title="Today’s schedule"
          description={`${todaysAppointments.length} appointments across all providers`}
          className="xl:col-span-2"
          bodyClassName="p-0"
          actions={<TextLink href={routeHref('/appointments')}>Open calendar</TextLink>}
        >
          <TodaySummary appointments={todaysAppointments} />
          <TodaySchedule appointments={todaysAppointments} />
        </Card>

        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-1 xl:content-start">
          <Card
            title="Providers by specialty"
            description={`${summary.providers.total} providers in ${providersBySpecialty.length} specialties`}
            actions={<TextLink href={routeHref('/providers')}>Directory</TextLink>}
          >
            <SpecialtyList rows={providersBySpecialty} />
          </Card>
          <DemographicsCard demographics={demographics} />
        </div>
      </div>

      {/* Scheduling: activity over time beside the overall status mix. */}
      <div className="grid gap-6 lg:grid-cols-3">
        <AppointmentActivityCard days={trends.appointmentsByDay} className="lg:col-span-2" />
        <Card
          title="Appointments by status"
          description={`All ${summary.appointments.total} appointments in the demo schedule`}
        >
          <StatusBreakdown counts={summary.appointments.byStatus} total={summary.appointments.total} />
        </Card>
      </div>

      {/* Population growth and interoperability throughput. */}
      <div className="grid gap-6 lg:grid-cols-2">
        <RegistrationTrendCard
          months={trends.registrationsByMonth}
          beforeWindow={trends.registrationsBeforeWindow}
        />
        <Hl7ActivityCard hours={trends.hl7ByHour} />
      </div>

      {/* Events beside the platform's state: what the backend offers and whether its services respond. */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Recent activity" description="Platform and integration events (synthetic)" bodyClassName="p-0">
          <ActivityFeed events={recentActivity} />
        </Card>
        <div className="grid content-start gap-6">
          <Card
            title="Integration readiness"
            description="Backend capabilities and whether this dashboard uses them"
            bodyClassName="p-0"
          >
            <IntegrationReadiness />
          </Card>
          {systemStatus}
        </div>
      </div>

      <AboutFigures
        items={[
          ['Data', 'A synthetic demo dataset generated in the browser; dates are relative to when the page loaded. No real patient information.'],
          ['Time', 'Days and times are in your local time zone.'],
          ['Upcoming appointments', 'Scheduled (not cancelled) visits starting from now through the end of the seventh day.'],
          ['HL7 messages (24h)', 'HL7 v2 messages received in the last 24 hours; rejected messages failed validation and were not applied.'],
          ['Providers by specialty', 'Each provider counted once, by their primary specialty.'],
        ]}
      />
    </div>
  )
}

/** Today's status mix, visit types and the next visit, above the day's list. */
function TodaySummary({ appointments }: { appointments: AppointmentDetails[] }) {
  if (appointments.length === 0) return null
  const count = (status: AppointmentStatus) => appointments.filter((item) => item.status === status).length
  const telehealth = appointments.filter((item) => item.mode === 'telehealth').length
  const next = appointments.find((item) => item.status === 'scheduled' && new Date(item.startsAt) >= DEMO_NOW)
  const cells: Array<[string, string]> = [
    ['Scheduled', String(count('scheduled'))],
    ['Completed', String(count('completed'))],
    ['Cancelled', String(count('cancelled'))],
    ['Telehealth', String(telehealth)],
  ]
  return (
    <div className="flex flex-col gap-3 border-b border-line-subtle bg-surface-sunken px-5 py-3 sm:flex-row sm:items-center">
      <dl className="grid flex-1 grid-cols-4 gap-2">
        {cells.map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-ink-muted">{label}</dt>
            <dd className="text-lg font-semibold text-ink tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-ink-secondary sm:max-w-64 sm:border-l sm:border-line sm:pl-4">
        {next ? (
          <>
            <span className="block text-xs text-ink-muted">Next visit</span>
            <span className="font-medium text-ink">{formatTime(next.startsAt)}</span> · {next.patientName}
          </>
        ) : (
          'No more scheduled visits today.'
        )}
      </p>
    </div>
  )
}

function TextLink({ href, children }: { href: string; children: string }) {
  return (
    <a
      href={href}
      className={cx(
        'inline-flex items-center gap-1 rounded text-sm font-medium text-accent-ink hover:text-accent-ink',
        focusRing,
      )}
    >
      {children}
      <Icon name="chevronRight" className="size-4" />
    </a>
  )
}

function TodaySchedule({ appointments }: { appointments: AppointmentDetails[] }) {
  if (appointments.length === 0) {
    return (
      <EmptyState
        icon="calendar"
        title="No appointments today"
        description="There are no visits on today’s schedule."
      />
    )
  }

  return (
    <ul className="divide-y divide-line-subtle">
      {appointments.map((appointment) => (
        <li key={appointment.id} className="flex items-center gap-4 px-5 py-3.5">
          <div className="w-[4.5rem] shrink-0">
            <p className="text-sm font-semibold text-ink tabular-nums">{formatTime(appointment.startsAt)}</p>
            <p className="text-xs text-ink-muted">{durationMinutes(appointment.startsAt, appointment.endsAt)} min</p>
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-ink">
              {appointment.patientName}
              <span className="ml-2 text-xs font-normal text-ink-muted">{appointment.patientMrn}</span>
            </p>
            <p className="truncate text-sm text-ink-muted">
              {appointment.reason ?? 'Visit'} · {appointment.providerName}
            </p>
          </div>
          <p className="hidden shrink-0 items-center gap-1.5 text-xs text-ink-muted md:flex">
            <Icon name={appointment.mode === 'telehealth' ? 'video' : 'pin'} className="size-3.5" />
            {appointment.location}
          </p>
          <AppointmentStatusBadge status={appointment.status} />
        </li>
      ))}
    </ul>
  )
}

const ACTIVITY_ICONS: Record<ActivityCategory, IconName> = {
  hl7: 'arrows',
  fhir: 'braces',
  appointment: 'calendar',
  patient: 'users',
  security: 'shield',
}

function ActivityFeed({ events }: { events: ActivityEvent[] }) {
  if (events.length === 0) {
    return <EmptyState icon="activity" title="No recent activity" description="New events will appear here." />
  }

  return (
    <ol className="divide-y divide-line-subtle">
      {events.map((event) => {
        const failed = event.outcome === 'failure'
        return (
          <li key={event.id} className="flex gap-3 px-5 py-3.5">
            <span
              className={cx(
                'mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-control',
                failed ? 'bg-danger-bg text-danger-fg' : 'bg-surface-sunken text-ink-secondary',
              )}
            >
              <Icon name={ACTIVITY_ICONS[event.category]} className="size-4" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <p className="text-sm font-medium text-ink">{event.title}</p>
                {failed && <Badge tone="danger">Failed</Badge>}
              </div>
              <p className="mt-0.5 text-sm text-ink-muted">{event.description}</p>
              <p className="mt-1 text-xs text-ink-muted">
                <time dateTime={event.occurredAt}>{formatRelative(event.occurredAt)}</time>
              </p>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

const STATUS_ROWS: Array<{ status: AppointmentStatus; label: string }> = [
  { status: 'scheduled', label: 'Scheduled' },
  { status: 'completed', label: 'Completed' },
  { status: 'cancelled', label: 'Cancelled' },
]

/** Single-series magnitude bars; every value is printed, so bars are decorative. */
function StatusBreakdown({ counts, total }: { counts: Record<AppointmentStatus, number>; total: number }) {
  return (
    <dl className="space-y-4">
      {STATUS_ROWS.map(({ status, label }) => {
        const count = counts[status]
        const percent = total === 0 ? 0 : Math.round((count / total) * 100)
        return (
          <div key={status} className="grid grid-cols-[1fr_auto] items-baseline gap-x-3 text-sm">
            <dt className="font-medium text-ink">{label}</dt>
            <dd className="text-ink-muted tabular-nums">
              <span className="font-semibold text-ink">{count}</span> · {percent}%
            </dd>
            <dd aria-hidden="true" className="col-span-2 mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-sunken">
              <div className="h-full rounded-full bg-accent" style={{ width: `${percent}%` }} />
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

const READINESS: Array<{ icon: IconName; name: string; detail: string; ready: boolean; href?: string }> = [
  {
    icon: 'braces',
    name: 'FHIR R4 API',
    detail: 'CapabilityStatement, Patient, Practitioner and PractitionerRole endpoints.',
    ready: true,
    href: '/fhir',
  },
  {
    icon: 'arrows',
    name: 'HL7 v2 ADT intake',
    detail: 'ADT^A04 registrations and ADT^A08 updates via POST /hl7/adt.',
    ready: true,
    href: '/hl7',
  },
  {
    icon: 'shield',
    name: 'Audit logging',
    detail: 'GET /audit-logs, restricted to the audit:read permission.',
    ready: true,
    href: '/audit-logs',
  },
  {
    icon: 'lock',
    name: 'Dashboard sign-in & live patient data',
    detail: 'Available in API mode. This session is running on synthetic demo data.',
    ready: false,
  },
]

function IntegrationReadiness() {
  return (
    <ul className="divide-y divide-line-subtle">
      {READINESS.map((item) => (
        <li key={item.name} className="flex items-center gap-4 px-5 py-3.5">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-control bg-surface-sunken text-ink-secondary">
            <Icon name={item.icon} className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            {item.href ? (
              <a
                href={routeHref(item.href)}
                className={cx('rounded text-sm font-medium text-ink hover:text-accent-ink', focusRing)}
              >
                {item.name}
              </a>
            ) : (
              <p className="text-sm font-medium text-ink">{item.name}</p>
            )}
            <p className="text-sm text-ink-muted">{item.detail}</p>
          </div>
          {item.ready ? (
            <Badge tone="brand" icon>
              Backend ready
            </Badge>
          ) : (
            <Badge tone="warning" icon>
              Off in demo mode
            </Badge>
          )}
        </li>
      ))}
    </ul>
  )
}
