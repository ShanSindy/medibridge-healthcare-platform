import { describe, expect, it } from 'vitest'
import { paginate } from './pagination'

const rows = Array.from({ length: 45 }, (_, index) => index + 1)

describe('paginate', () => {
  it('returns the requested page with 1-based bounds', () => {
    expect(paginate(rows, 2, 20)).toEqual({
      rows: rows.slice(20, 40),
      page: 2,
      pageCount: 3,
      first: 21,
      last: 40,
      total: 45,
    })
  })

  it('returns a short last page', () => {
    const slice = paginate(rows, 3, 20)
    expect(slice.rows).toEqual([41, 42, 43, 44, 45])
    expect([slice.first, slice.last]).toEqual([41, 45])
  })

  it('clamps a page past the end to the last page (a filter shrank the list)', () => {
    expect(paginate(rows, 9, 20).page).toBe(3)
    expect(paginate(rows.slice(0, 5), 3, 20)).toMatchObject({ page: 1, pageCount: 1, first: 1, last: 5 })
  })

  it('clamps zero, negative, fractional and non-numeric pages', () => {
    expect(paginate(rows, 0, 20).page).toBe(1)
    expect(paginate(rows, -4, 20).page).toBe(1)
    expect(paginate(rows, 2.7, 20).page).toBe(2)
    expect(paginate(rows, Number.NaN, 20).page).toBe(1)
  })

  it('describes an empty list as one empty page', () => {
    expect(paginate([], 1, 20)).toEqual({ rows: [], page: 1, pageCount: 1, first: 0, last: 0, total: 0 })
  })

  it('fits an exact multiple without an empty trailing page', () => {
    expect(paginate(rows.slice(0, 40), 2, 20)).toMatchObject({ pageCount: 2, first: 21, last: 40 })
  })

  it('rejects a page size that is not a positive integer', () => {
    for (const size of [0, -1, 1.5, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(() => paginate(rows, 1, size)).toThrow(RangeError)
    }
  })

  it('does not modify the input', () => {
    const input = [3, 1, 2]
    paginate(input, 1, 2)
    expect(input).toEqual([3, 1, 2])
  })
})
