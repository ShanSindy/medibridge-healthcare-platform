import { describe, expect, it } from 'vitest'
import { formatWeekdayDate } from './format'

describe('formatWeekdayDate', () => {
  // The appointment list spans more than a year, so month and day alone are ambiguous.
  it('names the year, so a visit a year ago does not read like tomorrow', () => {
    expect(formatWeekdayDate('2025-12-11T15:00:00Z')).toBe('Thu, Dec 11, 2025')
    expect(formatWeekdayDate('2026-12-11T15:00:00Z')).toBe('Fri, Dec 11, 2026')
  })
})
