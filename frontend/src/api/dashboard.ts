/**
 * `GET /dashboard/summary` and `GET /dashboard/trends` (permission `dashboard:read`: admin, clinician).
 *
 * The backend omits each section the caller's role may not see, so an absent section means "not
 * permitted", never zero. Counts are aggregates; no patient identifiers are returned.
 *
 * Time semantics (dashboard_service.py): one `as_of` instant per response, in UTC. "Today" is the UTC
 * calendar date of `as_of`; the upcoming count covers scheduled appointments starting in the 168 hours
 * after `as_of`. Trend windows are inclusive UTC dates, default the last 30 days up to today, at most
 * 90 days, never in the future. Appointment series count appointments by start date and their
 * current status, not status changes over time.
 */
import { authorizedRequest } from '../services/authorizedRequest'
import type { ApiCallOptions } from './request'
import { array, fail, integer, isoDate, isoDateTime, record, string } from './validate'

export interface StatusCounts {
  scheduled: number
  completed: number
  cancelled: number
}

export interface DashboardSummary {
  asOf: string
  patients?: {
    total: number
    byGender: { male: number; female: number; other: number; unknown: number; unrecognized: number }
    ageBands: { '0-17': number; '18-39': number; '40-64': number; '65+': number; invalidDob: number }
  }
  providers?: { total: number }
  appointments?: { today: StatusCounts; upcomingScheduled7Days: number; byStatus: StatusCounts }
  hl7?: {
    processedToday: number
    processedTotal: number
    byMessageType: { 'ADT^A04': number; 'ADT^A08': number; unrecognized: number }
  }
}

export interface DashboardTrends {
  asOf: string
  window: { from: string; to: string; days: number; timezone: string }
  appointments?: Array<StatusCounts & { date: string }>
  providers?: Array<{ date: string; created: number }>
  hl7?: Array<{ date: string; processed: number }>
}

/** Both dates, inclusive, as YYYY-MM-DD in UTC; at most 90 days, not in the future (backend-checked). */
export interface TrendWindow {
  from: string
  to: string
}

export const DEFAULT_TREND_DAYS = 30
export const MAX_TREND_DAYS = 90
const DAY_MS = 86_400_000

const dayNumber = (day: string) => Date.parse(`${day}T00:00:00Z`) / DAY_MS

/** The UTC calendar date of an instant, as YYYY-MM-DD. */
export function utcDate(instant: Date | string): string {
  return new Date(instant).toISOString().slice(0, 10)
}

export function addDays(day: string, days: number): string {
  return new Date((dayNumber(day) + days) * DAY_MS).toISOString().slice(0, 10)
}

/** The window of `days` days ending on `to`. */
export function trendWindowEnding(to: string, days: number): TrendWindow {
  return { from: addDays(to, 1 - days), to }
}

/**
 * Why a window would be refused, checked before any request with the backend's rules, or null if
 * it is acceptable. `today` is the UTC date the window may not go beyond.
 */
export function trendWindowProblem(window: { from: string; to: string }, today: string): string | null {
  const { from, to } = window
  if (!from || !to) return 'Enter both a start and an end date.'
  const valid = (day: string) => /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(dayNumber(day)) && addDays(day, 0) === day
  if (!valid(from) || !valid(to)) return 'Enter dates as YYYY-MM-DD.'
  if (from > to) return 'The start date must not be after the end date.'
  if (to > today) return `The end date must not be after today (${today}, UTC).`
  if (dayNumber(to) - dayNumber(from) + 1 > MAX_TREND_DAYS) return `Choose a range of at most ${MAX_TREND_DAYS} days.`
  return null
}

function counts<const K extends string>(value: unknown, path: string, keys: readonly K[]): Record<K, number> {
  const source = record(value, path)
  return Object.fromEntries(keys.map((key) => [key, integer(source[key], `${path}.${key}`)])) as Record<K, number>
}

const STATUS_KEYS = ['scheduled', 'completed', 'cancelled'] as const

/** Present sections are validated; absent ones stay absent. */
function section<T>(source: Record<string, unknown>, key: string, decode: (value: unknown, path: string) => T): T | undefined {
  return source[key] === undefined || source[key] === null ? undefined : decode(source[key], key)
}

export function parseDashboardSummary(payload: unknown): DashboardSummary {
  const body = record(payload, 'summary')
  return {
    asOf: isoDateTime(body.as_of, 'as_of'),
    patients: section(body, 'patients', (value, path) => {
      const patients = record(value, path)
      const bands = counts(patients.age_bands, `${path}.age_bands`, ['0-17', '18-39', '40-64', '65+', 'invalid_dob'])
      return {
        total: integer(patients.total, `${path}.total`),
        byGender: counts(patients.by_gender, `${path}.by_gender`, ['male', 'female', 'other', 'unknown', 'unrecognized']),
        ageBands: {
          '0-17': bands['0-17'],
          '18-39': bands['18-39'],
          '40-64': bands['40-64'],
          '65+': bands['65+'],
          invalidDob: bands.invalid_dob,
        },
      }
    }),
    providers: section(body, 'providers', (value, path) => ({
      total: integer(record(value, path).total, `${path}.total`),
    })),
    appointments: section(body, 'appointments', (value, path) => {
      const appointments = record(value, path)
      return {
        today: counts(appointments.today, `${path}.today`, STATUS_KEYS),
        upcomingScheduled7Days: integer(appointments.upcoming_scheduled_7_days, `${path}.upcoming_scheduled_7_days`),
        byStatus: counts(appointments.by_status, `${path}.by_status`, STATUS_KEYS),
      }
    }),
    hl7: section(body, 'hl7', (value, path) => {
      const hl7 = record(value, path)
      return {
        processedToday: integer(hl7.processed_today, `${path}.processed_today`),
        processedTotal: integer(hl7.processed_total, `${path}.processed_total`),
        byMessageType: counts(hl7.by_message_type, `${path}.by_message_type`, ['ADT^A04', 'ADT^A08', 'unrecognized']),
      }
    }),
  }
}

/** A daily series has exactly one entry per day of the window, in order (the backend zero-fills). */
function series<T extends { date: string }>(
  source: Record<string, unknown>,
  key: string,
  from: string,
  days: number,
  entry: (item: Record<string, unknown>, path: string) => Omit<T, 'date'>,
): T[] | undefined {
  return section(source, key, (value, path) => {
    const items = array(record(value, path).series, `${path}.series`, (item, itemPath) => {
      const fields = record(item, itemPath)
      return { date: isoDate(fields.date, `${itemPath}.date`), ...entry(fields, itemPath) } as T
    })
    if (items.length !== days) fail(`${path}.series`)
    items.forEach((item, index) => {
      if (item.date !== addDays(from, index)) fail(`${path}.series[${index}].date`)
    })
    return items
  })
}

export function parseDashboardTrends(payload: unknown): DashboardTrends {
  const body = record(payload, 'trends')
  const window = record(body.window, 'window')
  const days = integer(window.days, 'window.days', { min: 1 })
  if (days > MAX_TREND_DAYS) fail('window.days')
  const from = isoDate(window.from, 'window.from')
  const to = isoDate(window.to, 'window.to')
  if (addDays(from, days - 1) !== to) fail('window.days')
  // Every date on the dashboard is labelled UTC, so another reporting timezone is not accepted.
  if (string(window.timezone, 'window.timezone') !== 'UTC') fail('window.timezone')
  return {
    asOf: isoDateTime(body.as_of, 'as_of'),
    window: { from, to, days, timezone: 'UTC' },
    appointments: series(body, 'appointments', from, days, (item, path) => counts(item, path, STATUS_KEYS)),
    providers: series(body, 'providers', from, days, (item, path) => ({ created: integer(item.created, `${path}.created`) })),
    hl7: series(body, 'hl7', from, days, (item, path) => ({ processed: integer(item.processed, `${path}.processed`) })),
  }
}

export async function getDashboardSummary(options: ApiCallOptions = {}): Promise<DashboardSummary> {
  return parseDashboardSummary(await authorizedRequest('/dashboard/summary', options))
}

/** Without a window the backend uses its default (the last days up to today, UTC). */
export async function getDashboardTrends(window?: TrendWindow, options: ApiCallOptions = {}): Promise<DashboardTrends> {
  const query = window ? { from: window.from, to: window.to } : undefined
  const trends = parseDashboardTrends(await authorizedRequest('/dashboard/trends', { ...options, query }))
  // A requested window must come back as asked, not merely as some internally consistent window.
  if (window && (trends.window.from !== window.from || trends.window.to !== window.to)) fail('window')
  return trends
}
