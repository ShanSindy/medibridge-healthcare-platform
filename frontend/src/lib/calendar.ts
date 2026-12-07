/**
 * Calendar date arithmetic in local time. Days are added by calendar date (setDate), never by
 * multiples of 24 hours, so daylight-saving changes do not shift midnight. Weeks start on Sunday.
 */
export type CalendarView = 'month' | 'week' | 'day'

export function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}

export function addDays(date: Date, days: number): Date {
  const next = startOfDay(date)
  next.setDate(next.getDate() + days)
  return next
}

/** Same day of the month `months` away, clamped to the last day of a shorter month. */
export function addMonths(date: Date, months: number): Date {
  const first = new Date(date.getFullYear(), date.getMonth() + months, 1)
  const lastDay = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate()
  return new Date(first.getFullYear(), first.getMonth(), Math.min(date.getDate(), lastDay))
}

export function startOfWeek(date: Date): Date {
  return addDays(date, -date.getDay())
}

export function isSameDay(a: Date, b: Date): boolean {
  return dayKey(a) === dayKey(b)
}

/** Local calendar date as YYYY-MM-DD. */
export function dayKey(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** The month containing `date` as whole Sunday-first weeks (5 or 6 rows of 7 days). */
export function monthGrid(date: Date): Date[][] {
  const first = new Date(date.getFullYear(), date.getMonth(), 1)
  const last = new Date(date.getFullYear(), date.getMonth() + 1, 0)
  const weeks: Date[][] = []
  for (let day = startOfWeek(first); day <= last; day = addDays(day, 7)) {
    weeks.push(Array.from({ length: 7 }, (_, index) => addDays(day, index)))
  }
  return weeks
}

/** The days a view shows, as a half-open range [start, end). */
export function viewRange(view: CalendarView, cursor: Date): { start: Date; end: Date } {
  if (view === 'day') return { start: startOfDay(cursor), end: addDays(cursor, 1) }
  if (view === 'week') {
    const start = startOfWeek(cursor)
    return { start, end: addDays(start, 7) }
  }
  const weeks = monthGrid(cursor)
  return { start: weeks[0][0], end: addDays(weeks[weeks.length - 1][6], 1) }
}

/** Moves the cursor one view-length back (-1) or forward (1). */
export function shiftCursor(view: CalendarView, cursor: Date, direction: -1 | 1): Date {
  if (view === 'month') return addMonths(cursor, direction)
  return addDays(cursor, direction * (view === 'week' ? 7 : 1))
}

const MONTH_YEAR = new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric' })
const MONTH_DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' })
const FULL_DAY = new Intl.DateTimeFormat('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })

export function viewTitle(view: CalendarView, cursor: Date): string {
  if (view === 'month') return MONTH_YEAR.format(cursor)
  if (view === 'day') return FULL_DAY.format(cursor)
  const start = startOfWeek(cursor)
  const end = addDays(start, 6)
  if (start.getFullYear() !== end.getFullYear()) {
    return `${MONTH_DAY.format(start)}, ${start.getFullYear()} – ${MONTH_DAY.format(end)}, ${end.getFullYear()}`
  }
  if (start.getMonth() !== end.getMonth()) {
    return `${MONTH_DAY.format(start)} – ${MONTH_DAY.format(end)}, ${end.getFullYear()}`
  }
  return `${MONTH_DAY.format(start)} – ${end.getDate()}, ${end.getFullYear()}`
}

/** Short local time for month cells, e.g. "8:30a", "10a", "3:45p" (the day list shows the full time). */
export function compactTime(date: Date): string {
  const hour = date.getHours() % 12 || 12
  const minutes = date.getMinutes()
  return `${hour}${minutes ? `:${String(minutes).padStart(2, '0')}` : ''}${date.getHours() < 12 ? 'a' : 'p'}`
}
