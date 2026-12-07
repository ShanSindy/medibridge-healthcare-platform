/** Calendar date arithmetic: local dates, Sunday-first weeks, month clamping, view ranges and titles. */
import { describe, expect, it } from 'vitest'
import {
  compactTime,
  addDays,
  addMonths,
  dayKey,
  monthGrid,
  shiftCursor,
  startOfWeek,
  viewRange,
  viewTitle,
} from './calendar'

const d = (year: number, month: number, day: number, hour = 12) => new Date(year, month - 1, day, hour)

describe('calendar dates', () => {
  it('keys a day by its local date', () => {
    expect(dayKey(d(2026, 12, 7, 23))).toBe('2026-12-07')
    expect(dayKey(d(2026, 1, 3, 0))).toBe('2026-01-03')
  })

  it('adds days by calendar date, across month ends and daylight-saving changes', () => {
    expect(dayKey(addDays(d(2026, 12, 30), 3))).toBe('2027-01-02')
    // US daylight saving starts on 8 March 2026; local midnight stays midnight.
    const next = addDays(new Date(2026, 2, 7, 0, 0), 1)
    expect([next.getDate(), next.getHours()]).toEqual([8, 0])
  })

  it('starts weeks on Sunday', () => {
    expect(dayKey(startOfWeek(d(2026, 12, 7)))).toBe('2026-12-06')
    expect(dayKey(startOfWeek(d(2026, 12, 6)))).toBe('2026-12-06')
  })

  it('moves by months without overflowing short months', () => {
    expect(dayKey(addMonths(d(2026, 1, 31), 1))).toBe('2026-02-28')
    expect(dayKey(addMonths(d(2026, 3, 31), -1))).toBe('2026-02-28')
    expect(dayKey(addMonths(d(2026, 12, 15), 1))).toBe('2027-01-15')
  })

  it('lays out a month as whole Sunday-first weeks covering every day of the month', () => {
    const weeks = monthGrid(d(2026, 12, 7))
    expect(weeks.every((week) => week.length === 7)).toBe(true)
    expect(dayKey(weeks[0][0])).toBe('2026-11-29')
    expect(dayKey(weeks.at(-1)!.at(-1)!)).toBe('2027-01-02')
    expect(weeks).toHaveLength(5)
  })

  it('gives each view a half-open range', () => {
    const cursor = d(2026, 12, 7)
    expect(Object.values(viewRange('day', cursor)).map(dayKey)).toEqual(['2026-12-07', '2026-12-08'])
    expect(Object.values(viewRange('week', cursor)).map(dayKey)).toEqual(['2026-12-06', '2026-12-13'])
    expect(Object.values(viewRange('month', cursor)).map(dayKey)).toEqual(['2026-11-29', '2027-01-03'])
  })

  it('steps the cursor by the size of the view', () => {
    const cursor = d(2026, 12, 7)
    expect(dayKey(shiftCursor('day', cursor, 1))).toBe('2026-12-08')
    expect(dayKey(shiftCursor('week', cursor, -1))).toBe('2026-11-30')
    expect(dayKey(shiftCursor('month', cursor, 1))).toBe('2027-01-07')
  })

  it('titles each view', () => {
    const cursor = d(2026, 12, 7)
    expect(viewTitle('month', cursor)).toBe('December 2026')
    expect(viewTitle('week', cursor)).toBe('Dec 6 – 12, 2026')
    expect(viewTitle('week', d(2026, 12, 29))).toBe('Dec 27, 2026 – Jan 2, 2027')
    expect(viewTitle('week', d(2027, 1, 27))).toBe('Jan 24 – 30, 2027')
    expect(viewTitle('day', cursor)).toBe('Monday, December 7, 2026')
  })
})

describe('compactTime', () => {
  it('writes month-cell times short: minutes only when not on the hour, a/p for AM/PM', () => {
    expect(compactTime(new Date(2026, 11, 7, 8, 30))).toBe('8:30a')
    expect(compactTime(new Date(2026, 11, 7, 10, 0))).toBe('10a')
    expect(compactTime(new Date(2026, 11, 7, 12, 0))).toBe('12p')
    expect(compactTime(new Date(2026, 11, 7, 0, 15))).toBe('12:15a')
    expect(compactTime(new Date(2026, 11, 7, 15, 45))).toBe('3:45p')
  })
})
