// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { BarChart } from './BarChart'

const series = [
  { key: 'a', label: 'Accepted', color: 'var(--color-chart-1)' },
  { key: 'b', label: 'Rejected', color: 'var(--color-chart-critical)' },
]
const data = [
  { id: 'd1', axisLabel: 'Mon', title: 'Monday', values: { a: 3, b: 1 } },
  { id: 'd2', axisLabel: 'Tue', title: 'Tuesday', values: { a: 2, b: 0 } },
]

afterEach(cleanup)

describe('BarChart', () => {
  it('offers the plotted values as a table for assistive technology', () => {
    render(<BarChart data={data} series={series} label="Messages per day" categoryLabel="Day" />)
    const table = screen.getByRole('table', { name: 'Messages per day' })
    expect(screen.getByRole('rowheader', { name: 'Monday' })).toBeTruthy()
    expect(table.textContent).toContain('Rejected')
  })

  it('hides the table inside a visually hidden wrapper, not on the table itself', () => {
    // A table ignores the 1px width of .sr-only and keeps its content width, which widened the page on phones.
    render(<BarChart data={data} series={series} label="Messages per day" categoryLabel="Day" />)
    const table = screen.getByRole('table', { name: 'Messages per day' })
    expect(table.classList.contains('sr-only')).toBe(false)
    expect(table.parentElement?.classList.contains('sr-only')).toBe(true)
  })

  it('shows half as many axis labels on narrow screens, keeping the highlighted bar labelled', () => {
    const days = Array.from({ length: 7 }, (_, index) => ({
      id: `d${index}`,
      axisLabel: `L${index}`,
      title: `Day ${index}`,
      values: { a: 1, b: 0 },
      highlighted: index === 3,
    }))
    const { container } = render(<BarChart data={days} series={series} label="Per day" categoryLabel="Day" labelEvery={1} />)
    const labels = [...container.querySelectorAll('[data-axis-label]')]
    const narrowHidden = labels.filter((label) => label.classList.contains('max-sm:invisible')).map((label) => label.textContent)
    expect(narrowHidden).toEqual(['L0', 'L2', 'L4', 'L6'])
  })
})
