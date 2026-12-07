// @vitest-environment jsdom
/** HL7 page: the sample message is broken down by segment, in message order, with the standard segment names. */
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { axe } from 'vitest-axe'
import { HL7_EXAMPLE_MESSAGE } from '../content/examples'
import { Hl7IntegrationPage } from './Hl7IntegrationPage'

afterEach(cleanup)

describe('Hl7IntegrationPage — sample segment breakdown', () => {
  it('lists each segment of the sample with its name and field count', () => {
    render(<Hl7IntegrationPage />)
    const list = screen.getByRole('list', { name: 'Segments in the sample message' })
    const rows = within(list).getAllByRole('listitem').map((item) => item.textContent)
    const segments = HL7_EXAMPLE_MESSAGE.split(/\r\n|\r|\n/).filter(Boolean)
    expect(rows).toHaveLength(segments.length)
    expect(rows[0]).toContain('MSH')
    expect(rows[0]).toContain('Message header')
    expect(rows.find((row) => row?.startsWith('PID'))).toContain('Patient identification')
    const pid = segments.find((segment) => segment.startsWith('PID|'))!
    expect(rows.find((row) => row?.startsWith('PID'))).toContain(`${pid.split('|').length - 1} fields`)
  })

  it('has no automatically detectable accessibility violations', async () => {
    const { container } = render(<Hl7IntegrationPage />)
    expect((await axe(container)).violations).toEqual([])
  })
})
