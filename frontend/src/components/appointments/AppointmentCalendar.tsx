import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import {
  addDays,
  compactTime,
  addMonths,
  dayKey,
  isSameDay,
  monthGrid,
  shiftCursor,
  startOfWeek,
  viewRange,
  viewTitle,
  type CalendarView,
} from '../../lib/calendar'
import { cx, focusRing } from '../../lib/cx'
import { durationMinutes, formatTime, formatTimeRange } from '../../lib/format'
import type { AppointmentDetails, AppointmentStatus } from '../../types/domain'

/**
 * What the calendar needs to show an appointment. The demo's `AppointmentDetails` fits; live
 * appointments have no visit mode, location or record number (the API does not store them), so
 * those are optional and shown only when present.
 */
export type CalendarAppointment = Pick<
  AppointmentDetails,
  'id' | 'startsAt' | 'endsAt' | 'reason' | 'status' | 'patientName' | 'providerName' | 'providerSpecialty'
> &
  Partial<Pick<AppointmentDetails, 'patientMrn' | 'mode' | 'location'>>
import { AppointmentStatusBadge } from '../domain/StatusBadges'
import { Button } from '../ui/Button'
import { Dialog, useDialogClose } from '../ui/Dialog'
import { Icon, type IconName } from '../ui/Icon'
import { SegmentedControl } from '../ui/SegmentedControl'

const STATUS_LABEL: Record<AppointmentStatus, string> = {
  scheduled: 'Scheduled',
  completed: 'Completed',
  cancelled: 'Cancelled',
}

/** Shape and colour per status; the label is always also in the accessible name and the details. */
const STATUS_MARK: Record<AppointmentStatus, { icon: IconName; classes: string }> = {
  scheduled: { icon: 'clock', classes: 'border-info-line bg-info-bg text-info-fg' },
  completed: { icon: 'check', classes: 'border-success-line bg-success-bg text-success-fg' },
  cancelled: { icon: 'xCircle', classes: 'border-neutral-line bg-neutral-bg text-neutral-fg' },
}

const VIEW_OPTIONS: Array<{ value: CalendarView; label: string }> = [
  { value: 'month', label: 'Month' },
  { value: 'week', label: 'Week' },
  { value: 'day', label: 'Day' },
]

const UNIT: Record<CalendarView, string> = { month: 'month', week: 'week', day: 'day' }
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const FULL_DATE = new Intl.DateTimeFormat('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
const SHORT_DAY = new Intl.DateTimeFormat('en-US', { weekday: 'short', day: 'numeric' })

function appointmentLabel(appointment: CalendarAppointment): string {
  return [
    formatTime(appointment.startsAt),
    appointment.patientName,
    appointment.reason ?? 'No reason recorded',
    STATUS_LABEL[appointment.status],
  ].join(', ')
}

function countLabel(count: number): string {
  if (count === 0) return 'no appointments'
  return count === 1 ? '1 appointment' : `${count} appointments`
}

interface AppointmentCalendarProps {
  /** Already filtered; the calendar only arranges them by date. */
  appointments: CalendarAppointment[]
  /** The date treated as today. */
  today: Date
  /** Called with the visible view and cursor on mount and whenever either changes (live data loads the visible range). */
  onViewportChange?: (view: CalendarView, cursor: Date) => void
  /** Names the zone times are shown in, replacing "your local time zone" (e.g. "America/New_York (UTC-04:00)"). */
  zoneLabel?: string
  /** Shown under the toolbar in every view, e.g. a note about what the calendar does not know. */
  notice?: ReactNode
  /** A refresh is running; the previous appointments stay on screen. */
  busy?: boolean
  /** Buttons for the details dialog; `closeDetails` closes it first (so focus returns to the appointment). */
  detailActions?: (appointment: CalendarAppointment, closeDetails: () => void) => ReactNode
  /** Replaces the "Read-only" line of the details dialog. */
  detailsNote?: string
}

/**
 * Read-only appointment calendar with month, week and day views.
 *
 * Month view is a grid of day buttons with a roving tab stop: one day is in the Tab order, and the
 * arrow keys (day / week), Home and End (week start / end) and Page Up / Page Down (month) move it.
 * The chosen day's appointments are listed beside the grid; each appointment opens its details.
 */
export function AppointmentCalendar({
  appointments,
  today,
  onViewportChange,
  zoneLabel,
  notice,
  busy = false,
  detailActions,
  detailsNote,
}: AppointmentCalendarProps) {
  const [view, setView] = useState<CalendarView>('month')
  const [cursor, setCursor] = useState(() => today)
  const [selected, setSelected] = useState<CalendarAppointment | null>(null)

  useEffect(() => {
    onViewportChange?.(view, cursor)
    // The callback is read when the viewport changes, not on every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, cursor])

  const byDay = useMemo(() => {
    const groups = new Map<string, CalendarAppointment[]>()
    for (const appointment of [...appointments].sort((a, b) => a.startsAt.localeCompare(b.startsAt))) {
      const key = dayKey(new Date(appointment.startsAt))
      groups.set(key, [...(groups.get(key) ?? []), appointment])
    }
    return groups
  }, [appointments])
  const onDay = (date: Date) => byDay.get(dayKey(date)) ?? []

  const title = viewTitle(view, cursor)
  const { start, end } = viewRange(view, cursor)
  const inView = appointments.filter((item) => {
    const startsAt = new Date(item.startsAt)
    return startsAt >= start && startsAt < end
  }).length

  return (
    <div aria-busy={busy || undefined}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-line-subtle px-5 py-4">
        <div className="flex items-center gap-1">
          <Button size="sm" onClick={() => setCursor(today)}>
            Today
          </Button>
          <NavButton label={`Previous ${UNIT[view]}`} icon="chevronLeft" onClick={() => setCursor(shiftCursor(view, cursor, -1))} />
          <NavButton label={`Next ${UNIT[view]}`} icon="chevronRight" onClick={() => setCursor(shiftCursor(view, cursor, 1))} />
        </div>
        <div className="min-w-0 flex-1">
          <h2 aria-live="polite" className="text-lg font-semibold text-ink">
            {title}
          </h2>
          <p className="text-xs text-ink-secondary">
            {countLabel(inView).replace(/^no/, 'No')} in this {UNIT[view]} · times in {zoneLabel ?? 'your local time zone'}
          </p>
        </div>
        <SegmentedControl label="Calendar view" options={VIEW_OPTIONS} value={view} onChange={setView} />
      </div>

      {notice}

      {view === 'month' && (
        <MonthView cursor={cursor} today={today} onDay={onDay} onMove={setCursor} onOpen={setSelected} />
      )}
      {view === 'week' && <WeekView cursor={cursor} today={today} onDay={onDay} onOpen={setSelected} />}
      {view === 'day' && <DayView date={cursor} appointments={onDay(cursor)} onOpen={setSelected} />}

      {selected && (
        <AppointmentDetailsDialog
          appointment={selected}
          onClose={() => setSelected(null)}
          actions={detailActions}
          note={detailsNote}
        />
      )}
    </div>
  )
}

function NavButton({ label, icon, onClick }: { label: string; icon: IconName; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className={cx(
        'inline-flex size-9 items-center justify-center rounded-control text-ink-secondary hover:bg-surface-hover hover:text-ink',
        focusRing,
      )}
    >
      <Icon name={icon} className="size-5" />
    </button>
  )
}

/* ------------------------------------------------------------------ */
/* Month                                                               */
/* ------------------------------------------------------------------ */

interface MonthViewProps {
  cursor: Date
  today: Date
  onDay: (date: Date) => CalendarAppointment[]
  onMove: (date: Date) => void
  onOpen: (appointment: CalendarAppointment) => void
}

function MonthView({ cursor, today, onDay, onMove, onOpen }: MonthViewProps) {
  const gridRef = useRef<HTMLTableElement>(null)
  const moveFocus = useRef(false)
  const weeks = monthGrid(cursor)
  const cursorKey = dayKey(cursor)

  useEffect(() => {
    if (!moveFocus.current) return
    moveFocus.current = false
    gridRef.current?.querySelector<HTMLButtonElement>(`[data-calendar-day="${cursorKey}"]`)?.focus()
  }, [cursorKey])

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const moves: Record<string, () => Date> = {
      ArrowLeft: () => addDays(cursor, -1),
      ArrowRight: () => addDays(cursor, 1),
      ArrowUp: () => addDays(cursor, -7),
      ArrowDown: () => addDays(cursor, 7),
      Home: () => startOfWeek(cursor),
      End: () => addDays(startOfWeek(cursor), 6),
      PageUp: () => addMonths(cursor, -1),
      PageDown: () => addMonths(cursor, 1),
    }
    const move = moves[event.key]
    if (!move) return
    event.preventDefault()
    moveFocus.current = true
    onMove(move())
  }

  const selectedDay = onDay(cursor)
  const selectedLabel = FULL_DATE.format(cursor)

  return (
    <div className="grid 2xl:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="p-3 sm:p-4">
        <table ref={gridRef} className="w-full table-fixed border-collapse">
          <caption className="sr-only">{viewTitle('month', cursor)}: choose a day to list its appointments</caption>
          <thead>
            <tr>
              {WEEKDAYS.map((weekday) => (
                <th key={weekday} scope="col" className="pb-2 text-xs font-semibold text-ink-muted">
                  <abbr title={weekday} className="no-underline">
                    {weekday.slice(0, 3)}
                  </abbr>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {weeks.map((week) => (
              <tr key={dayKey(week[0])}>
                {week.map((date) => {
                  const key = dayKey(date)
                  const items = onDay(date)
                  const isToday = isSameDay(date, today)
                  const isSelected = key === cursorKey
                  const outside = date.getMonth() !== cursor.getMonth()
                  return (
                    <td key={key} className="border border-line-subtle p-0 align-top">
                      <button
                        type="button"
                        data-calendar-day={key}
                        tabIndex={isSelected ? 0 : -1}
                        aria-pressed={isSelected}
                        aria-current={isToday ? 'date' : undefined}
                        onClick={() => onMove(date)}
                        onKeyDown={onKeyDown}
                        className={cx(
                          'flex h-16 w-full flex-col items-stretch gap-1 overflow-hidden p-0.5 text-left transition-colors sm:p-1.5 lg:h-28 lg:p-2',
                          'focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
                          isSelected ? 'bg-accent-subtle' : 'hover:bg-surface-hover',
                          outside && !isSelected && 'bg-surface-sunken',
                        )}
                      >
                        <span className="sr-only">{`${FULL_DATE.format(date)}${isToday ? ', today' : ''}, ${countLabel(items.length)}`}</span>
                        {/* Narrow columns cannot hold the day and its count side by side, so they stack until `sm`. */}
                        <span aria-hidden="true" className="flex flex-col items-center gap-0.5 sm:flex-row sm:justify-between sm:gap-1">
                          <span
                            className={cx(
                              'inline-flex size-7 shrink-0 items-center justify-center rounded-full text-sm tabular-nums',
                              isToday ? 'bg-accent font-semibold text-ink-inverse' : outside ? 'text-ink-muted' : 'text-ink',
                            )}
                          >
                            {date.getDate()}
                          </span>
                          {items.length > 0 && (
                            <span aria-hidden="true" className="rounded-full px-1 text-xs font-medium sm:px-1.5 text-ink-secondary tabular-nums ring-1 ring-line lg:hidden">
                              {items.length}
                            </span>
                          )}
                        </span>
                        <span aria-hidden="true" className="hidden min-w-0 flex-col gap-0.5 lg:flex">
                          {items.slice(0, 2).map((item) => (
                            <AppointmentChip key={item.id} appointment={item} />
                          ))}
                          {items.length > 2 && (
                            <span className="truncate px-1 text-xs font-medium whitespace-nowrap text-ink-secondary">+{items.length - 2} more</span>
                          )}
                        </span>
                      </button>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Below 2xl the day's appointments sit under the month in columns. Beside it (2xl+), the list scrolls
          on its own, so a busy day never makes the month taller. */}
      <section aria-label={selectedLabel} className="border-t border-line-subtle 2xl:relative 2xl:border-t-0 2xl:border-l">
        <div className="2xl:absolute 2xl:inset-0 2xl:flex 2xl:flex-col">
          <div className="px-4 pt-4 pb-2">
            <h3 className="text-sm font-semibold text-ink">{selectedLabel}</h3>
            <p className="text-xs text-ink-secondary">{countLabel(selectedDay.length).replace(/^no/, 'No')}</p>
          </div>
          {selectedDay.length > 0 ? (
            <ul
              data-day-schedule
              className="grid content-start gap-2 px-4 pt-1 pb-4 sm:grid-cols-2 lg:grid-cols-3 2xl:min-h-0 2xl:flex-1 2xl:grid-cols-1 2xl:overflow-y-auto 2xl:overscroll-contain"
            >
              {selectedDay.map((item) => (
                <li key={item.id}>
                  <AppointmentItem appointment={item} onOpen={onOpen} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-4 pt-1 pb-4 text-sm text-ink-secondary">Nothing booked for this day.</p>
          )}
        </div>
      </section>
    </div>
  )
}

/** Visual summary inside a month cell; the day button's name and the day list carry the details. */
function AppointmentChip({ appointment }: { appointment: CalendarAppointment }) {
  const mark = STATUS_MARK[appointment.status]
  return (
    <span aria-hidden="true" className={cx('flex min-w-0 items-center gap-1 overflow-hidden rounded border px-1 py-0.5 text-xs whitespace-nowrap', mark.classes)}>
      <Icon name={mark.icon} className="size-3 shrink-0" />
      <span className="min-w-0 shrink-0 tabular-nums">{compactTime(new Date(appointment.startsAt))}</span>
      <span className={cx('truncate', appointment.status === 'cancelled' && 'line-through')}>
        {appointment.patientName.split(' ')[0]}
      </span>
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* Week and day                                                        */
/* ------------------------------------------------------------------ */

function WeekView({
  cursor,
  today,
  onDay,
  onOpen,
}: {
  cursor: Date
  today: Date
  onDay: (date: Date) => CalendarAppointment[]
  onOpen: (appointment: CalendarAppointment) => void
}) {
  const days = Array.from({ length: 7 }, (_, index) => addDays(startOfWeek(cursor), index))
  return (
    <div className="grid divide-y divide-line-subtle lg:grid-cols-7 lg:divide-x lg:divide-y-0">
      {days.map((date) => {
        const items = onDay(date)
        const isToday = isSameDay(date, today)
        return (
          <section key={dayKey(date)} aria-label={FULL_DATE.format(date)} className="min-w-0 p-3 lg:min-h-72">
            <h3
              className={cx(
                'mb-2 flex items-baseline gap-2 text-sm font-semibold',
                isToday ? 'text-accent-ink' : 'text-ink',
              )}
            >
              {SHORT_DAY.format(date)}
              {isToday && <span className="text-xs font-medium">Today</span>}
            </h3>
            {items.length > 0 ? (
              <ul className="space-y-2">
                {items.map((item) => (
                  <li key={item.id}>
                    <AppointmentItem appointment={item} onOpen={onOpen} compact />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-ink-muted">No appointments</p>
            )}
          </section>
        )
      })}
    </div>
  )
}

function DayView({
  date,
  appointments,
  onOpen,
}: {
  date: Date
  appointments: CalendarAppointment[]
  onOpen: (appointment: CalendarAppointment) => void
}) {
  if (appointments.length === 0) {
    return (
      <div className="flex flex-col items-center px-6 py-14 text-center">
        <Icon name="calendar" className="size-6 text-ink-muted" />
        <p className="mt-3 text-sm text-ink-muted">No appointments on this day.</p>
      </div>
    )
  }
  return (
    <section aria-label={FULL_DATE.format(date)}>
      <ol className="divide-y divide-line-subtle">
        {appointments.map((item) => (
          <li key={item.id} className="grid gap-x-4 gap-y-1 px-5 py-3 sm:grid-cols-[7rem_minmax(0,1fr)]">
            <p className="text-sm font-semibold text-ink tabular-nums">
              {formatTime(item.startsAt)}
              <span className="block text-xs font-normal text-ink-secondary">
                {durationMinutes(item.startsAt, item.endsAt)} min
              </span>
            </p>
            <AppointmentItem appointment={item} onOpen={onOpen} showTime={false} />
          </li>
        ))}
      </ol>
    </section>
  )
}

/** One appointment as a button that opens its details. */
function AppointmentItem({
  appointment,
  onOpen,
  compact = false,
  showTime = true,
}: {
  appointment: CalendarAppointment
  onOpen: (appointment: CalendarAppointment) => void
  compact?: boolean
  /** The day view shows the time beside the item, so the item omits it (the button's name keeps it). */
  showTime?: boolean
}) {
  const mark = STATUS_MARK[appointment.status]
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      onClick={() => onOpen(appointment)}
      className={cx(
        'w-full rounded-control border border-line bg-surface px-3 py-2 text-left transition-colors hover:border-line-strong hover:bg-surface-hover',
        focusRing,
      )}
    >
      <span className="sr-only">{appointmentLabel(appointment)}</span>
      {/* The visible summary; the hidden text above is the button's name. */}
      <span aria-hidden="true" className="block">
        {/* Wraps in narrow week columns: the status moves below the time instead of overflowing. */}
        <span className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          {showTime && (
            <span className="text-xs font-semibold whitespace-nowrap text-ink-secondary tabular-nums">
              {formatTime(appointment.startsAt)}
            </span>
          )}
          <span
            className={cx(
              'ml-auto inline-flex items-center gap-1 rounded-full border px-1.5 text-xs font-medium whitespace-nowrap',
              mark.classes,
            )}
          >
            <Icon name={mark.icon} className="size-3" />
            {STATUS_LABEL[appointment.status]}
          </span>
        </span>
        <span className="mt-1 block truncate text-sm font-medium text-ink">{appointment.patientName}</span>
        {!compact && <span className="block truncate text-xs text-ink-secondary">{appointment.reason ?? 'No reason recorded'}</span>}
        <span className="block truncate text-xs text-ink-secondary">
          {appointment.providerName}
          {!compact && appointment.location && ` · ${appointment.location}`}
        </span>
      </span>
    </button>
  )
}

/* ------------------------------------------------------------------ */
/* Details                                                             */
/* ------------------------------------------------------------------ */

function AppointmentDetailsDialog({
  appointment,
  onClose,
  actions,
  note = 'Read-only. Booking, rescheduling and cancelling are not available in this release.',
}: {
  appointment: CalendarAppointment
  onClose: () => void
  actions?: AppointmentCalendarProps['detailActions']
  note?: string
}) {
  const start = new Date(appointment.startsAt)
  return (
    <Dialog
      title={appointment.patientName}
      subtitle={`${FULL_DATE.format(start)} · ${formatTimeRange(appointment.startsAt, appointment.endsAt)}`}
      closeLabel="Close appointment details"
      onClose={onClose}
      footer={<DetailsFooter appointment={appointment} actions={actions} />}
    >
      <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm">
        <dt className="text-ink-muted">Status</dt>
        <dd>
          <AppointmentStatusBadge status={appointment.status} />
        </dd>
        <dt className="text-ink-muted">Time</dt>
        <dd className="text-ink tabular-nums">
          {formatTimeRange(appointment.startsAt, appointment.endsAt)} ({durationMinutes(appointment.startsAt, appointment.endsAt)}{' '}
          min)
        </dd>
        <dt className="text-ink-muted">Patient</dt>
        <dd className="text-ink">
          {appointment.patientName}
          {appointment.patientMrn && <span className="block font-mono text-xs text-ink-secondary">{appointment.patientMrn}</span>}
        </dd>
        <dt className="text-ink-muted">Provider</dt>
        <dd className="text-ink">
          {appointment.providerName}
          <span className="block text-xs text-ink-secondary">{appointment.providerSpecialty}</span>
        </dd>
        <dt className="text-ink-muted">Reason</dt>
        <dd className="text-ink">{appointment.reason ?? 'Not recorded'}</dd>
        {appointment.mode && (
          <>
            <dt className="text-ink-muted">Visit</dt>
            <dd className="inline-flex items-center gap-1.5 text-ink">
              <Icon name={appointment.mode === 'telehealth' ? 'video' : 'pin'} className="size-4 text-ink-muted" />
              {appointment.mode === 'telehealth' ? 'Telehealth' : `In person · ${appointment.location}`}
            </dd>
          </>
        )}
      </dl>
      <p className="mt-4 border-t border-line-subtle pt-3 text-xs text-ink-muted">{note}</p>
    </Dialog>
  )
}

function DetailsFooter({
  appointment,
  actions,
}: {
  appointment: CalendarAppointment
  actions: AppointmentCalendarProps['detailActions']
}) {
  const close = useDialogClose()
  return (
    <>
      {actions?.(appointment, close)}
      <Button onClick={close}>Close</Button>
    </>
  )
}
