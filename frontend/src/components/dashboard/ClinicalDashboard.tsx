/**
 * The API-mode clinical dashboard: `GET /dashboard/summary` and `GET /dashboard/trends` only.
 *
 * - Only what the backend returns is shown. A section the server leaves out for the caller's role is
 *   not rendered and is listed as not included; it is never shown as zero. A section the role lacks
 *   the permission for is dropped even if a response contains it. No other resource is requested to
 *   fill a gap.
 * - Every date is a UTC calendar date and is labelled so (see api/dashboard.ts for the semantics).
 * - The summary and the trends load independently: a failed trends request keeps the summary, and
 *   changing the trend range requests trends only. The trends view is keyed by its window, so a
 *   superseded request is aborted and its response can never replace the current range.
 */
import { useCallback, useEffect, useId, useState, type FormEvent } from 'react'
import { hasPermission, type Permission } from '../../auth/permissions'
import {
  DEFAULT_TREND_DAYS,
  getDashboardSummary,
  getDashboardTrends,
  MAX_TREND_DAYS,
  trendWindowEnding,
  trendWindowProblem,
  utcDate,
  type DashboardSummary,
  type DashboardTrends,
  type TrendWindow,
} from '../../api/dashboard'
import { useAsync, type AsyncState } from '../../hooks/useAsync'
import { CHART_COLORS } from '../../lib/chartColors'
import { formatNumber, formatUtcDate, formatUtcDateTime, formatUtcDay } from '../../lib/format'
import { routeHref } from '../../routes'
import { getSystemStatus } from '../../services/systemStatus'
import { BarChart, type BarDatum, type BarSeries } from '../charts/BarChart'
import { BarList } from '../charts/BarList'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { TextField } from '../ui/FormFields'
import { Callout } from '../ui/Misc'
import { SegmentedControl } from '../ui/SegmentedControl'
import { StatCard, StatGrid } from '../ui/StatCard'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'
import { AboutFigures } from './AboutFigures'
import { DashboardToolbar } from './DashboardToolbar'
import { SystemStatusCard } from './SystemStatusCard'
import { DemographicsCard } from './TrendCards'

const fetchApiStatus = (signal: AbortSignal) => getSystemStatus({ source: 'api', signal })

const SECTION_PERMISSIONS = {
  patients: 'patients:read',
  providers: 'providers:read',
  appointments: 'appointments:read',
  hl7: 'integration:read',
} as const satisfies Record<string, Permission>

/**
 * Drops any section the role does not hold the permission for, even if a response contains it. The
 * backend remains the security boundary; this only keeps the interface from showing such data.
 */
function permittedSections<T extends DashboardSummary | DashboardTrends>(data: T, role: unknown): T {
  const copy: Record<string, unknown> = { ...data }
  for (const [key, permission] of Object.entries(SECTION_PERMISSIONS)) {
    if (!hasPermission(role, permission)) delete copy[key]
  }
  return copy as T
}

export function ClinicalDashboard({ role }: { role: unknown }) {
  const fetchSummary = useCallback(
    async (signal: AbortSignal) => permittedSections(await getDashboardSummary({ signal }), role),
    [role],
  )
  const summary = useAsync(fetchSummary)
  const status = useAsync(fetchApiStatus)
  const [trendsRefresh, setTrendsRefresh] = useState(0)
  const data = summary.state.status === 'success' ? summary.state.data : null
  const refreshing = summary.refreshing || status.refreshing

  function refreshAll() {
    summary.refresh()
    status.refresh()
    setTrendsRefresh((count) => count + 1)
  }

  return (
    <div className="space-y-8">
      <DashboardToolbar
        dateLabel={data ? `Figures as of ${formatUtcDateTime(data.asOf)}` : 'All dates in UTC'}
        lastRefreshedAt={summary.lastSuccessAt}
        refreshing={refreshing}
        disabled={summary.state.status === 'loading' || refreshing}
        onRefresh={refreshAll}
        badge={
          <Badge tone="brand" icon>
            Live API data
          </Badge>
        }
      />

      <SummarySection state={summary.state} onRetry={summary.reload} />

      {/* Trends load whether or not the summary does; ranges are computed from the server's date only. */}
      <TrendsSection summaryToday={data ? utcDate(data.asOf) : null} role={role} refreshKey={trendsRefresh} />

      <SystemStatusCard state={status.state} checkedAt={status.lastSuccessAt} />

      <AboutFigures
        items={[
          ['Source', 'Aggregate counts from the MediBridge API (GET /dashboard/summary and /dashboard/trends). No patient identifiers are returned.'],
          ['Time', 'One “as of” instant per response, in UTC. “Today” is the UTC calendar date of that instant.'],
          ['Upcoming count', 'Scheduled appointments starting within the 168 hours after the “as of” time.'],
          ['Trends', 'Daily counts by UTC date, up to 90 days, never beyond today. Appointments are counted on their start date with their current status, not as a history of status changes.'],
          ['Unrecognized values', 'Records whose gender or birth date the server could not classify are counted separately, never folded into another group.'],
          ['Sections not shown', 'Sections your role may not see are omitted by the server and left out here, never shown as zero.'],
        ]}
      />
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Summary                                                             */
/* ------------------------------------------------------------------ */

const SECTIONS = [
  { key: 'patients', label: 'patient totals and demographics' },
  { key: 'providers', label: 'provider totals' },
  { key: 'appointments', label: 'appointment counts' },
  { key: 'hl7', label: 'HL7 message processing' },
] as const

function SummarySection({ state, onRetry }: { state: AsyncState<DashboardSummary>; onRetry: () => void }) {
  if (state.status === 'loading') return <LoadingState label="Loading the dashboard summary" rows={3} />
  if (state.status === 'error') {
    return <ErrorState title="Unable to load the dashboard summary" message={state.error.message} onRetry={onRetry} />
  }
  return <SummaryContent summary={state.data} />
}

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0)

function SummaryContent({ summary }: { summary: DashboardSummary }) {
  const headingId = useId()
  const { patients, providers, appointments, hl7 } = summary
  const today = utcDate(summary.asOf)
  const omitted = SECTIONS.filter(({ key }) => summary[key] === undefined)
  const hasStats = Boolean(patients || providers || appointments || hl7)

  return (
    <section aria-labelledby={headingId} className="space-y-6">
      <h2 id={headingId} className="sr-only">
        Summary
      </h2>

      {hasStats && (
        <StatGrid>
          {patients && (
            <StatCard
              label="Total patients"
              value={formatNumber(patients.total)}
              detail="All patient records"
              href={routeHref('/patients')}
              linkLabel="View patients"
            />
          )}
          {providers && (
            <StatCard
              label="Providers"
              value={formatNumber(providers.total)}
              detail="All provider records"
              href={routeHref('/providers')}
              linkLabel="View directory"
            />
          )}
          {appointments && (
            <>
              <StatCard
                label="Appointments today"
                value={formatNumber(sum(Object.values(appointments.today)))}
                detail={`Starting on ${formatUtcDate(today)} (UTC): ${appointments.today.scheduled} scheduled · ${appointments.today.completed} completed · ${appointments.today.cancelled} cancelled`}
              />
              <StatCard
                label="Scheduled in the next 7 days"
                value={formatNumber(appointments.upcomingScheduled7Days)}
                detail="Scheduled appointments starting within 168 hours of the time above"
              />
            </>
          )}
          {hl7 && (
            <StatCard
              label="HL7 messages processed today"
              value={formatNumber(hl7.processedToday)}
              detail={`Received on ${formatUtcDate(today)} (UTC) · ${formatNumber(hl7.processedTotal)} processed in total`}
            />
          )}
        </StatGrid>
      )}

      {omitted.length > 0 && (
        <Callout title="Not included for your account">
          {capitalize(listOf(omitted.map((section) => section.label)))} {omitted.length === 1 ? 'is' : 'are'} not
          available to your role. These sections are left out, not shown as zero.
        </Callout>
      )}

      {(patients || appointments || hl7) && (
        <div className="grid gap-6 lg:grid-cols-3">
          {patients && (
            <DemographicsCard
              demographics={{
                gender: [
                  { label: 'Female', count: patients.byGender.female },
                  { label: 'Male', count: patients.byGender.male },
                  { label: 'Other', count: patients.byGender.other },
                  { label: 'Unknown', count: patients.byGender.unknown },
                  { label: 'Unrecognized value', count: patients.byGender.unrecognized },
                ],
                ageGroups: [
                  { label: '0–17 years', count: patients.ageBands['0-17'] },
                  { label: '18–39 years', count: patients.ageBands['18-39'] },
                  { label: '40–64 years', count: patients.ageBands['40-64'] },
                  { label: '65 years and over', count: patients.ageBands['65+'] },
                  { label: 'Birth date in the future', count: patients.ageBands.invalidDob },
                ],
              }}
            />
          )}
          {appointments && (
            <Card
              title="Appointments by status"
              description={`All ${formatNumber(sum(Object.values(appointments.byStatus)))} appointments, by current status`}
            >
              <BarList
                color={CHART_COLORS.blue}
                rows={[
                  { label: 'Scheduled', count: appointments.byStatus.scheduled },
                  { label: 'Completed', count: appointments.byStatus.completed },
                  { label: 'Cancelled', count: appointments.byStatus.cancelled },
                ]}
              />
            </Card>
          )}
          {hl7 && (
            <Card
              title="Processed HL7 messages by type"
              description={`All ${formatNumber(hl7.processedTotal)} processed messages`}
            >
              <BarList
                color={CHART_COLORS.teal}
                rows={[
                  { label: 'ADT^A04 registrations', count: hl7.byMessageType['ADT^A04'] },
                  { label: 'ADT^A08 updates', count: hl7.byMessageType['ADT^A08'] },
                  { label: 'Other message types', count: hl7.byMessageType.unrecognized },
                ]}
              />
            </Card>
          )}
        </div>
      )}
    </section>
  )
}

function listOf(items: string[]): string {
  return items.length <= 1 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/* ------------------------------------------------------------------ */
/* Trends                                                              */
/* ------------------------------------------------------------------ */

type RangeChoice = '7' | '30' | '90' | 'custom'

const RANGE_OPTIONS: Array<{ value: RangeChoice; label: string }> = [
  { value: '7', label: '7 days' },
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: 'custom', label: 'Custom' },
]

/** `summaryToday` is the UTC date of the summary's `as_of`, or null while it is unavailable. */
function TrendsSection({ summaryToday, role, refreshKey }: { summaryToday: string | null; role: unknown; refreshKey: number }) {
  const headingId = useId()
  const problemId = useId()
  const [choice, setChoice] = useState<RangeChoice>('30')
  // null: the backend's default window (the last 30 days up to its own today).
  const [applied, setApplied] = useState<TrendWindow | null>(null)
  const [draft, setDraft] = useState<TrendWindow>({ from: '', to: '' })
  const [problem, setProblem] = useState<string | null>(null)
  // The server's date from the latest trends response, for when the summary is unavailable.
  const [trendsToday, setTrendsToday] = useState<string | null>(null)
  // Ranges other than the backend default need the server's date; the client clock is never used.
  const today = summaryToday ?? trendsToday
  const options = RANGE_OPTIONS.map((option) => ({ ...option, disabled: today === null && option.value !== '30' }))

  function choose(next: RangeChoice) {
    if (next !== '30' && today === null) return
    setChoice(next)
    setProblem(null)
    if (next === '30') setApplied(null)
    else if (today === null) return
    else if (next === 'custom') setDraft(applied ?? trendWindowEnding(today, DEFAULT_TREND_DAYS))
    else setApplied(trendWindowEnding(today, Number(next)))
  }

  function apply(event: FormEvent) {
    event.preventDefault()
    if (today === null) return
    const issue = trendWindowProblem(draft, today)
    setProblem(issue)
    if (issue === null) setApplied(draft)
  }

  return (
    <section aria-labelledby={headingId} className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id={headingId} className="text-base font-semibold text-ink">
            Trends
          </h2>
          <p className="text-sm text-ink-muted">
            {today === null
              ? `Daily counts by UTC calendar date, for up to ${MAX_TREND_DAYS} days ending no later than the server’s today. Other ranges become available once the server’s date has loaded.`
              : `Daily counts by UTC calendar date, for up to ${MAX_TREND_DAYS} days ending no later than today (${formatUtcDate(today)}).`}
          </p>
        </div>
        <SegmentedControl label="Trend range" options={options} value={choice} onChange={choose} />
      </div>

      {choice === 'custom' && today !== null && (
        <form
          onSubmit={apply}
          noValidate
          aria-label="Custom trend range"
          className="flex flex-wrap items-end gap-3 rounded-panel border border-line bg-surface p-4 shadow-panel"
        >
          <TextField
            type="date"
            label="From (UTC)"
            value={draft.from}
            max={today}
            onChange={(from) => setDraft((current) => ({ ...current, from }))}
          />
          <TextField
            type="date"
            label="To (UTC)"
            value={draft.to}
            max={today}
            onChange={(to) => setDraft((current) => ({ ...current, to }))}
          />
          <Button type="submit" aria-describedby={problem ? problemId : undefined}>
            Apply range
          </Button>
          {problem && (
            <p id={problemId} role="alert" className="basis-full text-sm font-medium text-danger-fg">
              {problem}
            </p>
          )}
        </form>
      )}

      <TrendsPanel
        key={`${applied?.from ?? 'default'}:${applied?.to ?? ''}:${refreshKey}`}
        window={applied}
        role={role}
        onServerDate={setTrendsToday}
      />
    </section>
  )
}

function TrendsPanel({
  window,
  role,
  onServerDate,
}: {
  window: TrendWindow | null
  role: unknown
  onServerDate: (date: string) => void
}) {
  const fetchTrends = useCallback(
    async (signal: AbortSignal) => permittedSections(await getDashboardTrends(window ?? undefined, { signal }), role),
    [window, role],
  )
  const trends = useAsync(fetchTrends)
  const loadedAsOf = trends.state.status === 'success' ? trends.state.data.asOf : null

  useEffect(() => {
    if (loadedAsOf !== null) onServerDate(utcDate(loadedAsOf))
  }, [loadedAsOf, onServerDate])

  if (trends.state.status === 'loading') return <LoadingState label="Loading trends" rows={4} />
  if (trends.state.status === 'error') {
    return <ErrorState title="Unable to load trends" message={trends.state.error.message} onRetry={trends.reload} />
  }
  // "Today" in the charts is the date of this response's own as_of.
  return <TrendCharts trends={trends.state.data} today={utcDate(trends.state.data.asOf)} />
}

const APPOINTMENT_SERIES: BarSeries[] = [
  { key: 'completed', label: 'Completed', color: CHART_COLORS.teal },
  { key: 'scheduled', label: 'Scheduled', color: CHART_COLORS.blue },
  { key: 'cancelled', label: 'Cancelled', color: CHART_COLORS.amber },
]

function bars<T extends { date: string }>(items: T[], today: string, values: (item: T) => Record<string, number>): BarDatum[] {
  return items.map((item) => ({
    id: item.date,
    axisLabel: item.date === today ? 'Today' : formatUtcDay(item.date),
    title: `${formatUtcDate(item.date)} (UTC)${item.date === today ? ', today' : ''}`,
    highlighted: item.date === today,
    values: values(item),
  }))
}

function TrendCharts({ trends, today }: { trends: DashboardTrends; today: string }) {
  const { window, appointments, hl7, providers } = trends
  const range = `${formatUtcDate(window.from)} – ${formatUtcDate(window.to)}`
  const labelEvery = Math.max(1, Math.ceil(window.days / 7))

  if (!appointments && !hl7 && !providers) {
    return (
      <Card>
        <EmptyState icon="activity" title="No trends for your account" description="The server returned no trend series for your role." />
      </Card>
    )
  }

  const appointmentTotal = appointments ? sum(appointments.map((day) => day.scheduled + day.completed + day.cancelled)) : 0
  const hl7Total = hl7 ? sum(hl7.map((day) => day.processed)) : 0
  const providerTotal = providers ? sum(providers.map((day) => day.created)) : 0

  return (
    <div className="space-y-6">
      <p className="text-sm text-ink-secondary" aria-live="polite">
        Showing {range} (UTC), {window.days} {window.days === 1 ? 'day' : 'days'}.
      </p>

      {appointments && (
        <Card
          title="Appointments by start date"
          description={`${formatNumber(appointmentTotal)} appointments starting ${range} (UTC)`}
        >
          <p className="mb-4 text-xs text-ink-muted">
            Each appointment is counted on the UTC date it starts and shown with its current status. This is not a
            history of status changes.
          </p>
          {appointmentTotal === 0 ? (
            <p className="text-sm text-ink-muted">No appointments start in this range.</p>
          ) : (
            <BarChart
              label={`Appointments per UTC start date by current status, ${range}`}
              categoryLabel="Start date (UTC)"
              series={APPOINTMENT_SERIES}
              labelEvery={labelEvery}
              data={bars(appointments, today, (day) => ({
                completed: day.completed,
                scheduled: day.scheduled,
                cancelled: day.cancelled,
              }))}
            />
          )}
        </Card>
      )}

      {(hl7 || providers) && (
        <div className="grid gap-6 lg:grid-cols-2">
          {hl7 && (
            <Card
              // Grid items default to min-width: auto; without this a long series widens the column.
              className="min-w-0"
              title="Processed HL7 messages per day"
              description={`${formatNumber(hl7Total)} processed messages received ${range} (UTC)`}
            >
              {hl7Total === 0 ? (
                <p className="text-sm text-ink-muted">No processed messages were received in this range.</p>
              ) : (
                <BarChart
                  label={`Processed HL7 messages per UTC receipt date, ${range}`}
                  categoryLabel="Received (UTC)"
                  series={[{ key: 'processed', label: 'Processed messages', color: CHART_COLORS.teal }]}
                  labelEvery={labelEvery}
                  data={bars(hl7, today, (day) => ({ processed: day.processed }))}
                />
              )}
            </Card>
          )}
          {providers && (
            <Card
              className="min-w-0"
              title="Provider records added per day"
              description={`${formatNumber(providerTotal)} provider records created ${range} (UTC)`}
            >
              {providerTotal === 0 ? (
                <p className="text-sm text-ink-muted">No provider records were created in this range.</p>
              ) : (
                <BarChart
                  label={`Provider records created per UTC date, ${range}`}
                  categoryLabel="Created (UTC)"
                  series={[{ key: 'created', label: 'Provider records created', color: CHART_COLORS.blue }]}
                  labelEvery={labelEvery}
                  data={bars(providers, today, (day) => ({ created: day.created }))}
                />
              )}
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
