// @vitest-environment jsdom
/**
 * Demo-mode appointment calendar (read-only): month, week and day views, navigation, filters,
 * keyboard movement between days, appointment details and the upcoming summary. "Now" is fixed at
 * Monday 7 December 2026, 9:00 local time.
 */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { installDialogStub } from '../test/dialogStub'
import type { AppointmentDetails } from '../types/domain'
import { AppointmentsPage } from './AppointmentsPage'

vi.mock(import('../config/api'), async (importOriginal) => ({ ...(await importOriginal()), DATA_SOURCE: 'demo' as const }))
vi.mock(import('../lib/clock'), async (importOriginal) => ({
  ...(await importOriginal()),
  DEMO_NOW: new Date(2026, 11, 7, 9, 0),
}))

const at = (day: number, hour: number, minute = 0, month = 11) => new Date(2026, month, day, hour, minute).toISOString()

function appointment(id: number, fields: Partial<AppointmentDetails> & Pick<AppointmentDetails, 'startsAt' | 'endsAt'>): AppointmentDetails {
  return {
    id,
    patientId: id,
    providerId: 1,
    reason: 'Routine follow-up',
    status: 'scheduled',
    mode: 'in-person',
    location: 'Northside Clinic',
    patientName: `Patient ${id}`,
    patientMrn: `DEMO-10${id}`,
    providerName: 'Dr. Elena Vasquez',
    providerSpecialty: 'Family Medicine',
    ...fields,
  }
}

const FIXTURES: AppointmentDetails[] = [
  appointment(1, { startsAt: at(7, 8, 30), endsAt: at(7, 9), status: 'completed', patientName: 'Avery Thompson', reason: 'Annual wellness visit' }),
  appointment(2, { startsAt: at(7, 10), endsAt: at(7, 10, 30), patientName: 'Diego Alvarez', reason: 'Blood pressure follow-up' }),
  appointment(3, {
    startsAt: at(7, 14, 15),
    endsAt: at(7, 14, 45),
    status: 'cancelled',
    patientName: 'Victor Reyes',
    reason: 'Post-operative check',
    providerId: 2,
    providerName: 'Dr. Natalie Brooks',
    providerSpecialty: 'Orthopedics',
  }),
  appointment(4, {
    startsAt: at(9, 11),
    endsAt: at(9, 11, 45),
    patientName: 'Kai Holloway',
    mode: 'telehealth',
    location: 'Telehealth',
    providerId: 2,
    providerName: 'Dr. Natalie Brooks',
    providerSpecialty: 'Orthopedics',
  }),
  appointment(5, { startsAt: at(15, 9), endsAt: at(15, 9, 30), patientName: 'Sofia Petrova' }),
  appointment(6, { startsAt: at(5, 9, 0, 0).replace('2026', '2027'), endsAt: at(5, 9, 30, 0).replace('2026', '2027'), patientName: 'Mei Nakamura' }),
]

vi.mock(import('../services/appointments'), async (importOriginal) => ({
  ...(await importOriginal()),
  listDemoAppointments: vi.fn(async () => structuredClone(FIXTURES)),
}))

let restoreDialog: () => void
beforeEach(() => {
  restoreDialog = installDialogStub()
})
afterEach(() => {
  cleanup()
  restoreDialog()
})

async function renderCalendar() {
  render(<AppointmentsPage />)
  return screen.findByRole('heading', { level: 2, name: 'December 2026' })
}

const dayButton = (name: RegExp) => screen.getByRole('button', { name })


describe('Appointments calendar — month view', () => {
  it('opens on the current month with today marked and counts on each day', async () => {
    await renderCalendar()
    const today = dayButton(/^Monday, December 7, 2026/)
    expect(today.getAttribute('aria-current')).toBe('date')
    expect(screen.getByRole('button', { name: 'Monday, December 7, 2026, today, 3 appointments' })).toBe(today)
    expect(dayButton(/^Wednesday, December 9, 2026, 1 appointment$/)).toBeTruthy()
    expect(dayButton(/^Tuesday, December 8, 2026, no appointments$/)).toBeTruthy()
    // The selected day's appointments are listed beside the month.
    const agenda = screen.getByRole('region', { name: 'Monday, December 7, 2026' })
    const names = [
      '8:30 AM, Avery Thompson, Annual wellness visit, Completed',
      '10:00 AM, Diego Alvarez, Blood pressure follow-up, Scheduled',
      '2:15 PM, Victor Reyes, Post-operative check, Cancelled',
    ]
    expect(within(agenda).getAllByRole('button')).toEqual(names.map((name) => within(agenda).getByRole('button', { name })))
  })

  it('moves between months and back to today', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    await user.click(screen.getByRole('button', { name: 'Next month' }))
    expect(screen.getByRole('heading', { level: 2, name: 'January 2027' })).toBeTruthy()
    expect(dayButton(/^Tuesday, January 5, 2027, 1 appointment$/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Previous month' }))
    await user.click(screen.getByRole('button', { name: 'Previous month' }))
    expect(screen.getByRole('heading', { level: 2, name: 'November 2026' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Today' }))
    expect(screen.getByRole('heading', { level: 2, name: 'December 2026' })).toBeTruthy()
  })

  it('moves between days with the arrow, Home, End and Page keys', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    const today = dayButton(/^Monday, December 7, 2026/)
    expect(today.tabIndex).toBe(0)
    today.focus()
    await user.keyboard('{ArrowRight}')
    expect(document.activeElement).toBe(dayButton(/^Tuesday, December 8, 2026/))
    expect(screen.getByRole('region', { name: 'Tuesday, December 8, 2026' })).toBeTruthy()
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(dayButton(/^Tuesday, December 15, 2026/))
    await user.keyboard('{Home}')
    expect(document.activeElement).toBe(dayButton(/^Sunday, December 13, 2026/))
    await user.keyboard('{End}')
    expect(document.activeElement).toBe(dayButton(/^Saturday, December 19, 2026/))
    await user.keyboard('{PageDown}')
    expect(screen.getByRole('heading', { level: 2, name: 'January 2027' })).toBeTruthy()
    expect(document.activeElement).toBe(dayButton(/^Tuesday, January 19, 2027/))
    // Only one day is in the Tab order.
    expect(screen.getAllByRole('button').filter((button) => button.dataset.calendarDay !== undefined && button.tabIndex === 0)).toHaveLength(1)
  })

  it('has no automatically detectable accessibility violations', async () => {
    const { container } = render(<AppointmentsPage />)
    await screen.findByRole('heading', { level: 2, name: 'December 2026' })
    expect((await axe(container)).violations).toEqual([])
  })

  it('names day and appointment buttons from their content, so visible text is never contradicted', async () => {
    // jsdom cannot run axe's label-in-name check (no layout); an aria-label here would override the content.
    const { container } = render(<AppointmentsPage />)
    await screen.findByRole('heading', { level: 2, name: 'December 2026' })
    expect(container.querySelectorAll('button[data-calendar-day][aria-label], button[aria-haspopup="dialog"][aria-label]')).toHaveLength(0)
  })
})

describe('Appointments calendar — week and day views', () => {
  it('shows the week with each day and its appointments', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    await user.click(screen.getByRole('button', { name: 'Week' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Dec 6 – 12, 2026' })).toBeTruthy()
    const wednesday = screen.getByRole('region', { name: 'Wednesday, December 9, 2026' })
    expect(within(wednesday).getByRole('button', { name: '11:00 AM, Kai Holloway, Routine follow-up, Scheduled' })).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'Tuesday, December 8, 2026' })).getByText('No appointments')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Next week' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Dec 13 – 19, 2026' })).toBeTruthy()
  })

  it('shows one day in time order', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    await user.click(screen.getByRole('button', { name: 'Day' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Monday, December 7, 2026' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Next day' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Tuesday, December 8, 2026' })).toBeTruthy()
    expect(screen.getByText('No appointments on this day.')).toBeTruthy()
  })
})

describe('Appointments calendar — filters, details and summary', () => {
  it('filters by status and provider', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'cancelled')
    expect(dayButton(/^Monday, December 7, 2026, today, 1 appointment$/)).toBeTruthy()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'all')
    const provider = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Provider' })
    expect([...provider.options].map((option) => option.text)).toEqual([
      'All providers',
      'Dr. Elena Vasquez',
      'Dr. Natalie Brooks',
    ])
    await user.selectOptions(provider, 'Dr. Natalie Brooks')
    expect(dayButton(/^Monday, December 7, 2026, today, 1 appointment$/)).toBeTruthy()
    expect(dayButton(/^Wednesday, December 9, 2026, 1 appointment$/)).toBeTruthy()
    expect(screen.getByText((_, element) => element?.tagName === 'P' && element.textContent === 'Showing 2 of 6 appointments')).toBeTruthy()
  })

  it('shows read-only details for a selected appointment and returns focus when closed', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    const opener = screen.getByRole('button', { name: '2:15 PM, Victor Reyes, Post-operative check, Cancelled' })
    await user.click(opener)
    const dialog = screen.getByRole('dialog', { name: 'Victor Reyes' })
    expect(dialog.textContent).toContain('Post-operative check')
    expect(dialog.textContent).toContain('Dr. Natalie Brooks')
    expect(dialog.textContent).toContain('Orthopedics')
    expect(dialog.textContent).toContain('Cancelled')
    expect(dialog.textContent).toContain('2:15 PM – 2:45 PM')
    // Read-only: no editing or rescheduling controls.
    expect(within(dialog).getAllByRole('button').map((button) => button.textContent?.trim() || button.getAttribute('aria-label'))).toEqual([
      'Close appointment details',
      'Close',
    ])
    await user.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(opener)
  })

  it('summarises the next scheduled appointments, excluding past and cancelled ones', async () => {
    await renderCalendar()
    const upcoming = screen.getByRole('region', { name: 'Upcoming appointments' })
    const items = within(upcoming).getAllByRole('listitem').map((item) => item.textContent)
    expect(items).toHaveLength(4)
    expect(items[0]).toContain('Diego Alvarez')
    expect(items[1]).toContain('Kai Holloway')
    expect(items[3]).toContain('Mei Nakamura')
    expect(items.join(' ')).not.toMatch(/Avery Thompson|Victor Reyes/)
  })

  it('switches to the list layout with the existing table', async () => {
    const user = userEvent.setup()
    await renderCalendar()
    await user.click(screen.getByRole('button', { name: 'List' }))
    expect(screen.getByRole('table', { name: 'Appointments (synthetic demo data)' })).toBeTruthy()
    expect(screen.queryByRole('heading', { level: 2, name: 'December 2026' })).toBeNull()
  })
})
