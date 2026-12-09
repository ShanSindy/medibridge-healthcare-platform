/**
 * API-mode appointment management: the live schedule as a server-paged list and a calendar over one
 * set of filters, with booking, rescheduling and cancelling for roles that hold `appointments:write`.
 *
 * - Every request is a page (25 for the list, 100 for the calendar's visible range); the unpaged list
 *   is never requested. Totals come from `X-Total-Count`.
 * - The schedule records appointments, not availability: empty space is never shown as free.
 * - Times are shown in the browser's zone, which is named; instants are sent with an offset.
 * - The backend states no rules about status changes, so the only changes offered are rescheduling a
 *   scheduled appointment and cancelling it.
 */
import { useCallback, useEffect, useState } from 'react'
import type { ApiAppointment } from '../../api/appointments'
import { hasPermission } from '../../auth/permissions'
import type { CalendarView } from '../../lib/calendar'
import { cx } from '../../lib/cx'
import { zoneName } from '../../lib/appointmentTime'
import type { AuthUser } from '../../services/auth'
import { AccessDeniedState } from '../auth/AccessDeniedState'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Icon } from '../ui/Icon'
import { Pagination } from '../ui/Pagination'
import { SegmentedControl } from '../ui/SegmentedControl'
import { ErrorState, LoadingState } from '../ui/States'
import { AppointmentCalendar, type CalendarAppointment } from './AppointmentCalendar'
import { AppointmentFilters } from './AppointmentFilters'
import { AppointmentFormDialog, type AppointmentFormMode } from './AppointmentFormDialog'
import { AppointmentTable } from './AppointmentTable'
import { CancelAppointmentDialog } from './CancelAppointmentDialog'
import { patientOf, providerOf } from './names'
import { NO_FILTERS, PAGE_SIZE, useScheduleList, useScheduleRange, type ScheduleFilters } from './useSchedule'

type Layout = 'list' | 'calendar'
const LAYOUT_OPTIONS: Array<{ value: Layout; label: string }> = [
  { value: 'list', label: 'List' },
  { value: 'calendar', label: 'Calendar' },
]

type Dialog = { kind: 'book' } | { kind: 'reschedule'; appointment: ApiAppointment } | { kind: 'cancel'; appointment: ApiAppointment }

export function ApiAppointments({ user }: { user: AuthUser | null }) {
  // Set when the server refuses the role (e.g. it changed after sign-in).
  const [refused, setRefused] = useState(false)
  const onForbidden = useCallback(() => setRefused(true), [])
  // No request is made without appointments:read; the backend still enforces it.
  if (refused || !hasPermission(user?.role, 'appointments:read')) {
    return (
      <AccessDeniedState
        title="You don’t have access to appointments"
        user={user}
        explanation="Your account does not have permission to view the appointment schedule. Ask an administrator for access, or sign in with a different account."
      />
    )
  }
  return <Schedule canWrite={hasPermission(user?.role, 'appointments:write')} onForbidden={onForbidden} />
}

function Schedule({ canWrite, onForbidden }: { canWrite: boolean; onForbidden: () => void }) {
  const [layout, setLayout] = useState<Layout>('list')
  const [filters, setFilters] = useState<ScheduleFilters>(NO_FILTERS)
  const [page, setPage] = useState(1)
  const [version, setVersion] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  const [dialog, setDialog] = useState<Dialog | null>(null)

  const refresh = useCallback(() => setVersion((current) => current + 1), [])
  const changeFilters = (next: ScheduleFilters) => {
    setFilters(next)
    setPage(1)
  }
  const done = (message: string) => {
    setDialog(null)
    setNotice(message)
    refresh()
  }

  return (
    <div className="space-y-5">
      <div className="space-y-3 rounded-panel border border-line bg-surface px-5 py-4 shadow-panel">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <p className="mb-1.5 text-sm font-medium text-ink">Layout</p>
            <SegmentedControl label="Layout" options={LAYOUT_OPTIONS} value={layout} onChange={setLayout} />
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Badge tone="brand" icon>
              Live API data
            </Badge>
            <Button onClick={refresh} aria-label="Refresh appointments">
              <Icon name="refresh" className="size-4" />
              <span className="max-sm:sr-only">Refresh</span>
            </Button>
            {canWrite && (
              <Button variant="primary" onClick={() => { setNotice(null); setDialog({ kind: 'book' }) }}>
                <Icon name="calendar" className="size-4" />
                Book appointment
              </Button>
            )}
          </div>
        </div>
        <form role="search" aria-label="Filter appointments" onSubmit={(event) => event.preventDefault()}>
          <AppointmentFilters filters={filters} onChange={changeFilters} showDates={layout === 'list'} />
        </form>
        {!canWrite && (
          <p className="text-sm text-ink-secondary">
            You can view the schedule. Booking, rescheduling and cancelling need a scheduler or administrator account.
          </p>
        )}
      </div>

      {notice && (
        <p role="status" className="rounded-panel border border-success-line bg-success-bg px-4 py-3 text-sm font-medium text-success-fg">
          {notice}
        </p>
      )}

      {layout === 'list' ? (
        <ScheduleList
          filters={filters}
          page={page}
          version={version}
          canWrite={canWrite}
          onPageChange={setPage}
          onForbidden={onForbidden}
          onAction={setDialog}
        />
      ) : (
        <ScheduleCalendar
          filters={filters}
          version={version}
          canWrite={canWrite}
          onForbidden={onForbidden}
          onAction={setDialog}
        />
      )}

      {(dialog?.kind === 'book' || dialog?.kind === 'reschedule') && (
        <AppointmentFormDialog
          mode={dialog as AppointmentFormMode}
          onDone={done}
          onClose={() => setDialog(null)}
          onRefresh={refresh}
        />
      )}
      {dialog?.kind === 'cancel' && (
        <CancelAppointmentDialog
          appointment={dialog.appointment}
          onDone={done}
          onClose={() => setDialog(null)}
          onRefresh={refresh}
        />
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* List                                                                */
/* ------------------------------------------------------------------ */

interface ListProps {
  filters: ScheduleFilters
  page: number
  version: number
  canWrite: boolean
  onPageChange: (page: number) => void
  onForbidden: () => void
  onAction: (dialog: Dialog) => void
}

function ScheduleList({ filters, page, version, canWrite, onPageChange, onForbidden, onAction }: ListProps) {
  const { state, reload, result, updating, forbidden } = useScheduleList(filters, page, version)
  useEffect(() => {
    if (forbidden) onForbidden()
  }, [forbidden, onForbidden])

  if (state.status === 'loading') return <LoadingState label="Loading appointments from the MediBridge API" />
  if (state.status === 'error') {
    // The page replaces the schedule with the access-denied state.
    if (forbidden) return null
    return <ErrorState title="Unable to load appointments" message={state.error.message} onRetry={reload} />
  }
  if (!result) return null

  const { items, offset, total } = result
  const first = items.length ? offset + 1 : 0
  const last = offset + items.length
  const shownTotal = total ?? last
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1
  const pageCount = Math.max(1, Math.ceil(shownTotal / PAGE_SIZE))
  const filtered =
    filters.status !== 'all' || filters.provider !== null || filters.patient !== null || filters.from !== '' || filters.to !== ''
  const emptyTitle = filtered ? 'No appointments match these filters' : 'No appointments are scheduled yet'
  const message =
    items.length === 0
      ? `${emptyTitle}.`
      : `Showing ${first}–${last} of ${shownTotal} ${shownTotal === 1 ? 'appointment' : 'appointments'}`

  return (
    <div aria-busy={updating || undefined} className={cx('space-y-4', updating && 'opacity-60 transition-opacity motion-reduce:transition-none')}>
      <p
        role="status"
        data-testid="appointment-result-status"
        className={items.length === 0 ? 'sr-only' : 'text-sm text-ink-secondary tabular-nums'}
      >
        {message}
      </p>
      <Card
        title="Appointment schedule"
        description={`Times are shown in ${zoneName()}, using the offset in force on each appointment's date. This is the appointment record; it does not show provider availability.`}
        bodyClassName="p-0"
      >
        <AppointmentTable
          appointments={items}
          canWrite={canWrite}
          onReschedule={(appointment) => onAction({ kind: 'reschedule', appointment })}
          onCancel={(appointment) => onAction({ kind: 'cancel', appointment })}
          empty={{
            title: emptyTitle,
            description: filtered
              ? 'Change or clear the filters above.'
              : 'Appointments appear here once they are booked.',
          }}
        />
        <Pagination
          slice={{ page: currentPage, pageCount, first, last, total: shownTotal }}
          noun="appointments"
          onPageChange={onPageChange}
          announce={false}
        />
      </Card>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Calendar                                                            */
/* ------------------------------------------------------------------ */

interface CalendarProps {
  filters: ScheduleFilters
  version: number
  canWrite: boolean
  onForbidden: () => void
  onAction: (dialog: Dialog) => void
}

const toCalendar = (appointment: ApiAppointment): CalendarAppointment => ({
  id: appointment.id,
  startsAt: appointment.startsAt,
  endsAt: appointment.endsAt,
  reason: appointment.reason,
  status: appointment.status,
  patientName: patientOf(appointment),
  providerName: providerOf(appointment),
  providerSpecialty: appointment.details?.providerSpecialty ?? '',
})

function ScheduleCalendar({ filters, version, canWrite, onForbidden, onAction }: CalendarProps) {
  const [today] = useState(() => new Date())
  const [viewport, setViewport] = useState<{ view: CalendarView; cursor: Date }>({ view: 'month', cursor: today })
  const { state, reload, data, forbidden } = useScheduleRange(filters, viewport.view, viewport.cursor, version)
  useEffect(() => {
    if (forbidden) onForbidden()
  }, [forbidden, onForbidden])
  const onViewportChange = useCallback((view: CalendarView, cursor: Date) => setViewport({ view, cursor }), [])

  if (forbidden) return null
  const loaded = data?.items ?? []
  const truncated = data !== null && data.items.length < data.total
  const loading = data === null && state.status !== 'error'

  return (
    <div className="space-y-4">
      {state.status === 'error' && (
        <ErrorState title="Unable to load appointments" message={state.error.message} onRetry={reload} />
      )}
      <Card className="overflow-hidden" bodyClassName="p-0">
        <AppointmentCalendar
          appointments={loaded.map(toCalendar)}
          today={today}
          onViewportChange={onViewportChange}
          zoneLabel={zoneName()}
          busy={loading}
          notice={
            <div className="space-y-1 border-b border-line-subtle bg-surface-sunken px-5 py-3 text-sm text-ink-secondary">
              <p>Empty space does not mean a provider is available; the schedule does not record availability.</p>
              {truncated && data && <p role="status">{`Showing the first ${data.items.length} of ${data.total} appointments in this period`}</p>}
              {loading && <p role="status">Loading appointments…</p>}
            </div>
          }
          detailsNote={
            canWrite
              ? 'Rescheduling and cancelling change the live schedule.'
              : 'Read-only: your account can view the schedule but not change it.'
          }
          detailActions={(appointment, closeDetails) => {
            const full = data?.items.find((item) => item.id === appointment.id)
            if (!canWrite || !full || full.status !== 'scheduled') return null
            return (
              <>
                <Button
                  onClick={() => {
                    closeDetails()
                    onAction({ kind: 'reschedule', appointment: full })
                  }}
                >
                  Reschedule
                </Button>
                <Button
                  onClick={() => {
                    closeDetails()
                    onAction({ kind: 'cancel', appointment: full })
                  }}
                >
                  Cancel appointment
                </Button>
              </>
            )
          }}
        />
      </Card>
    </div>
  )
}
