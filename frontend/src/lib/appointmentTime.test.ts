import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import {
  dateRangeBounds,
  formatOffset,
  parseLocalDateTime,
  toLocalInputValue,
  viewBounds,
  zoneLabelFor,
} from './appointmentTime'

/** A zone with a spring-forward gap (2026-03-08 02:00-03:00) and a fall-back overlap (2026-11-01 01:00-02:00). */
const ZONE = 'America/New_York'
beforeAll(() => {
  vi.stubEnv('TZ', ZONE)
})
afterAll(() => {
  vi.unstubAllEnvs()
})

describe('zoneLabelFor', () => {
  it('states the offset in force at the given instants, not the current one', () => {
    expect(zoneLabelFor(['2026-07-10T13:30:00Z'])).toBe('America/New_York (UTC-04:00)')
    expect(zoneLabelFor(['2026-01-10T15:00:00Z', '2026-01-10T16:00:00Z'])).toBe('America/New_York (UTC-05:00)')
  })

  it('lists both offsets when the instants straddle a clock change, in the order given', () => {
    expect(zoneLabelFor(['2026-01-10T15:00:00Z', '2026-07-10T13:30:00Z'])).toBe('America/New_York (UTC-05:00 and UTC-04:00)')
  })
})

describe('parseLocalDateTime', () => {
  it('reads a datetime-local value as local time and reports the offset it used', () => {
    const parsed = parseLocalDateTime('2026-06-15T09:30')
    expect(parsed.kind).toBe('ok')
    if (parsed.kind !== 'ok') return
    expect(parsed.date.toISOString()).toBe('2026-06-15T13:30:00.000Z')
    expect(parsed.ambiguous).toBe(false)
    expect(parsed.offsetLabel).toBe('UTC-04:00')
  })

  it('rejects a local time that does not exist (spring-forward gap)', () => {
    expect(parseLocalDateTime('2026-03-08T02:30')).toEqual({ kind: 'gap' })
    expect(parseLocalDateTime('2026-03-08T01:59').kind).toBe('ok')
    expect(parseLocalDateTime('2026-03-08T03:00').kind).toBe('ok')
  })

  it('flags a repeated local time (fall-back overlap) and uses the first occurrence', () => {
    const parsed = parseLocalDateTime('2026-11-01T01:30')
    expect(parsed.kind).toBe('ok')
    if (parsed.kind !== 'ok') return
    expect(parsed.ambiguous).toBe(true)
    expect(parsed.date.toISOString()).toBe('2026-11-01T05:30:00.000Z')
    expect(parsed.offsetLabel).toBe('UTC-04:00')
    const after = parseLocalDateTime('2026-11-01T02:30')
    expect(after.kind === 'ok' && after.ambiguous).toBe(false)
  })

  it('rejects empty, malformed and impossible values', () => {
    for (const value of ['', '2026-06-15', '2026-02-30T10:00', '2026-13-01T10:00', '2026-06-15T25:00', 'tomorrow']) {
      expect(parseLocalDateTime(value)).toEqual({ kind: 'invalid' })
    }
  })
})

describe('range bounds', () => {
  it('uses local midnights, so a day is 23 hours across the spring change', () => {
    const bounds = viewBounds('day', new Date(2026, 2, 8, 12))
    expect(bounds).toEqual({ startsFrom: '2026-03-08T05:00:00.000Z', startsBefore: '2026-03-09T04:00:00.000Z' })
  })

  it('is 25 hours across the autumn change', () => {
    const bounds = viewBounds('day', new Date(2026, 10, 1, 12))
    expect(bounds).toEqual({ startsFrom: '2026-11-01T04:00:00.000Z', startsBefore: '2026-11-02T05:00:00.000Z' })
  })

  it('covers the whole Sunday-first month grid for a month containing the change', () => {
    // March 2026: Sunday 1 March to Sunday 5 April (exclusive); EST at the start, EDT at the end.
    expect(viewBounds('month', new Date(2026, 2, 15))).toEqual({
      startsFrom: '2026-03-01T05:00:00.000Z',
      startsBefore: '2026-04-05T04:00:00.000Z',
    })
  })

  it('covers a Sunday-first week', () => {
    expect(viewBounds('week', new Date(2026, 5, 17))).toEqual({
      startsFrom: '2026-06-14T04:00:00.000Z',
      startsBefore: '2026-06-21T04:00:00.000Z',
    })
  })

  it('turns inclusive dates into [from midnight, day after to midnight)', () => {
    expect(dateRangeBounds('2026-03-07', '2026-03-08')).toEqual({
      ok: true,
      startsFrom: '2026-03-07T05:00:00.000Z',
      startsBefore: '2026-03-09T04:00:00.000Z',
    })
    expect(dateRangeBounds('2026-03-07', '')).toEqual({ ok: true, startsFrom: '2026-03-07T05:00:00.000Z' })
    expect(dateRangeBounds('', '2026-03-08')).toEqual({ ok: true, startsBefore: '2026-03-09T04:00:00.000Z' })
    expect(dateRangeBounds('', '')).toEqual({ ok: true })
  })

  it('refuses an end date before the start date and malformed dates', () => {
    expect(dateRangeBounds('2026-03-09', '2026-03-08')).toEqual({ ok: false })
    expect(dateRangeBounds('2026-02-31', '')).toEqual({ ok: false })
  })
})

describe('local display values', () => {
  it('prefills a datetime-local input from an instant, in local time and not by slicing the ISO text', () => {
    expect(toLocalInputValue('2026-06-15T13:30:00Z')).toBe('2026-06-15T09:30')
    expect(toLocalInputValue('2026-06-15T23:30:00-05:00')).toBe('2026-06-16T00:30')
  })

  it('names the offset of an instant', () => {
    expect(formatOffset(new Date('2026-01-10T12:00:00Z'))).toBe('UTC-05:00')
    expect(formatOffset(new Date('2026-07-10T12:00:00Z'))).toBe('UTC-04:00')
  })
})
