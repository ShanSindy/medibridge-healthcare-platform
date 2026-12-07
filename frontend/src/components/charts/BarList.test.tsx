// @vitest-environment jsdom
/** Share-of-total bars: valid definition-list structure, printed values and decorative bars. */
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { axe } from 'vitest-axe'
import { BarList } from './BarList'

afterEach(cleanup)

const ROWS = [
  { label: 'Female', count: 3 },
  { label: 'Male', count: 1 },
]

describe('BarList', () => {
  it('keeps every term and description a direct child of a row in the list', () => {
    const { container } = render(<BarList rows={ROWS} color="#157a77" />)
    const list = container.querySelector('dl')!
    for (const row of Array.from(list.children)) {
      expect(row.tagName).toBe('DIV')
      for (const child of Array.from(row.children)) expect(['DT', 'DD']).toContain(child.tagName)
    }
    expect(list.querySelectorAll(':scope > div > dt')).toHaveLength(2)
  })

  it('prints counts and percentages and hides the bars from assistive technology', () => {
    const { container } = render(<BarList rows={ROWS} color="#157a77" />)
    const visible = Array.from(container.querySelectorAll('dd:not([aria-hidden])')).map((dd) => dd.textContent)
    expect(visible).toEqual(['3 · 75%', '1 · 25%'])
    expect(container.querySelectorAll('dd[aria-hidden="true"]')).toHaveLength(2)
  })

  it('shows 0% for every row when the total is zero', () => {
    const { container } = render(<BarList rows={[{ label: 'None', count: 0 }]} color="#157a77" />)
    expect(container.querySelector('dd:not([aria-hidden])')?.textContent).toBe('0 · 0%')
  })

  it('has no automatically detectable list-structure violations', async () => {
    const { container } = render(<BarList rows={ROWS} color="#157a77" />)
    const results = await axe(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})
