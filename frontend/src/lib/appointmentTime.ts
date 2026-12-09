/**
 * Time handling for the appointment schedule. The browser's local zone is the display zone; every
 * timestamp sent to the backend is an ISO instant (`toISOString()`, which always carries an offset).
 * Dates are never built by slicing ISO text, and days are added by calendar date (lib/calendar.ts), so
 * a day is 23, 24 or 25 hours long across a daylight-saving change.
 */
import { addDays, startOfDay, viewRange, type CalendarView } from './calendar'

export type LocalDateTime =
  | { kind: 'invalid' }
  /** The local time does not exist (the clocks jump forward over it). */
  | { kind: 'gap' }
  | { kind: 'ok'; date: Date; /** The local time occurs twice; the earlier one is used. */ ambiguous: boolean; offsetLabel: string }

const LOCAL_INPUT = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/

const pad = (value: number) => String(value).padStart(2, '0')

/** "UTC-04:00" for the offset in force at `date`. */
export function formatOffset(date: Date): string {
  const minutes = -date.getTimezoneOffset()
  const sign = minutes < 0 ? '-' : '+'
  const abs = Math.abs(minutes)
  return `UTC${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
}

/** The display zone's name (e.g. "America/New_York"), or "local time" when the browser does not say. */
export function zoneName(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || 'local time'
}

/** The zone's name with its current offset, for the toolbar, e.g. "America/New_York (UTC-04:00)". */
export function zoneLabel(now: Date = new Date()): string {
  return `${zoneName()} (${formatOffset(now)})`
}

/**
 * The zone's name with the offset in force at each given instant, e.g. "America/New_York (UTC-05:00)",
 * or "America/New_York (UTC-05:00 and UTC-04:00)" when they straddle a clock change. The offset of
 * the appointment, not of today: a summer visit booked in winter is at a different offset.
 */
export function zoneLabelFor(instants: readonly string[]): string {
  const offsets = [...new Set(instants.map((iso) => formatOffset(new Date(iso))))]
  return `${zoneName()} (${offsets.join(' and ')})`
}

function sameLocalFields(date: Date, y: number, mo: number, d: number, h: number, mi: number): boolean {
  return (
    date.getFullYear() === y &&
    date.getMonth() === mo - 1 &&
    date.getDate() === d &&
    date.getHours() === h &&
    date.getMinutes() === mi
  )
}

/**
 * Reads a `datetime-local` value (YYYY-MM-DDTHH:mm) as local time. A time inside a spring-forward
 * gap is refused; a time that occurs twice (autumn change) is flagged and resolves to its first
 * occurrence, which is what the browser's Date does.
 */
export function parseLocalDateTime(value: string): LocalDateTime {
  const match = LOCAL_INPUT.exec(value)
  if (!match) return { kind: 'invalid' }
  const [y, mo, d, h, mi] = match.slice(1).map(Number)
  const calendar = new Date(Date.UTC(y, mo - 1, d))
  if (calendar.getUTCFullYear() !== y || calendar.getUTCMonth() !== mo - 1 || calendar.getUTCDate() !== d) {
    return { kind: 'invalid' }
  }
  if (h > 23 || mi > 59) return { kind: 'invalid' }
  const date = new Date(y, mo - 1, d, h, mi)
  if (!sameLocalFields(date, y, mo, d, h, mi)) return { kind: 'gap' }
  const ambiguous = [-3, -2, -1, 1, 2, 3].some((hours) =>
    sameLocalFields(new Date(date.getTime() + hours * 3_600_000), y, mo, d, h, mi),
  )
  return { kind: 'ok', date, ambiguous, offsetLabel: formatOffset(date) }
}

/** A local `datetime-local` value (YYYY-MM-DDTHH:mm) for an instant. */
export function toLocalInputValue(iso: string): string {
  const date = new Date(iso)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export interface TimeBounds {
  /** Inclusive; an instant with an offset. */
  startsFrom?: string
  /** Exclusive; an instant with an offset. */
  startsBefore?: string
}

/** The half-open range a calendar view shows, as instants for `starts_from` / `starts_before`. */
export function viewBounds(view: CalendarView, cursor: Date): Required<TimeBounds> {
  const { start, end } = viewRange(view, cursor)
  return { startsFrom: start.toISOString(), startsBefore: end.toISOString() }
}

function dateOnly(value: string): Date | null | undefined {
  if (value === '') return undefined
  const parsed = parseLocalDateTime(`${value}T00:00`)
  return parsed.kind === 'ok' ? startOfDay(parsed.date) : null
}

/**
 * Inclusive first and last dates (YYYY-MM-DD, either may be empty) as the half-open range the backend
 * filters on: from local midnight of the first date to local midnight of the day after the last.
 */
export function dateRangeBounds(from: string, to: string): ({ ok: true } & TimeBounds) | { ok: false } {
  const first = dateOnly(from)
  const last = dateOnly(to)
  if (first === null || last === null) return { ok: false }
  if (first && last && last < first) return { ok: false }
  const bounds: TimeBounds = {}
  if (first) bounds.startsFrom = first.toISOString()
  if (last) bounds.startsBefore = addDays(last, 1).toISOString()
  return { ok: true, ...bounds }
}
