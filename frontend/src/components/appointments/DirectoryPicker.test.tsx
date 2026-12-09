// @vitest-environment jsdom
/**
 * The picker's result buttons: the accessible name of each must contain the text a sighted user
 * sees on the button (WCAG 2.5.3, Label in Name), so voice-control users can say what they read.
 * Found by axe (label-content-name-mismatch) in the integrated browser run against the real backend.
 */
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { axe } from 'vitest-axe'
import { DirectoryPicker } from './DirectoryPicker'

afterEach(cleanup)

const rows = [
  { id: 1, name: 'Mira Eriksen' },
  { id: 2, name: 'Sofia Barzani' },
]

function renderPicker() {
  return render(
    <DirectoryPicker
      label="Patient"
      searchLabel="Search patients by family name"
      search={async () => ({ kind: 'page', items: rows, total: rows.length, limit: 25, offset: 0, mayHaveMore: false })}
      describe={(row) => ({ label: row.name, detail: `Patient ID ${row.id}` })}
      chosen={null}
      onChoose={() => {}}
      onClear={() => {}}
      clearLabel="Change patient"
    />,
  )
}

describe('DirectoryPicker result buttons', () => {
  it('are named by their visible text, with the action first', async () => {
    renderPicker()
    const buttons = await screen.findAllByRole('button', { name: /^Select / })
    expect(buttons).toHaveLength(2)
    for (const button of buttons) {
      // The text a browser's accessibility checks see: the button's text content, whitespace collapsed.
      const visible = (button.textContent ?? '').replace(/\s+/g, ' ').trim()
      const name = button.getAttribute('aria-label') ?? visible
      expect(name.replace(/\s+/g, ' ')).toContain(visible)
    }
    expect(screen.getByRole('button', { name: 'Select Mira Eriksen Patient ID 1' })).toBeTruthy()
  })

  it('has no automatically detectable violations', async () => {
    const { container } = renderPicker()
    await screen.findAllByRole('button', { name: /^Select / })
    const results = await axe(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})
