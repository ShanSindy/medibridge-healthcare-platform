// @vitest-environment jsdom
/** Restoring defaults asks first: cancelling keeps everything, confirming clears local preferences. */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { axe } from 'vitest-axe'
import { installDialogStub, pressEscapeIn } from '../test/dialogStub'
import { DEFAULT_SETTINGS } from '../services/settingsStore'
import { SettingsPage } from './SettingsPage'

const STORAGE_KEY = 'medibridge.settings.v1'
const SAVED = { ...DEFAULT_SETTINGS, organizationName: 'Synthetic Test Clinic' }

let restoreDialog: () => void
beforeEach(() => {
  restoreDialog = installDialogStub()
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(SAVED))
})
afterEach(() => {
  cleanup()
  restoreDialog()
  window.localStorage.clear()
})

const orgName = () => screen.getByRole<HTMLInputElement>('textbox', { name: /Organization name/ })

async function askToRestore() {
  render(<SettingsPage />)
  const opener = screen.getByRole('button', { name: 'Restore defaults' })
  await userEvent.click(opener)
  return { opener, dialog: screen.getByRole('alertdialog', { name: 'Restore default preferences?' }) }
}

describe('Settings — restore defaults', () => {
  it('asks for confirmation instead of resetting immediately', async () => {
    const { dialog } = await askToRestore()
    expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(orgName().value).toBe('Synthetic Test Clinic')
    expect(window.localStorage.getItem(STORAGE_KEY)).not.toBeNull()
  })

  it.each([
    ['Cancel', (dialog: HTMLElement) => userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))],
    ['Escape', async (dialog: HTMLElement) => pressEscapeIn(dialog as HTMLDialogElement)],
  ])('keeps the saved preferences when cancelled with %s', async (_, cancel) => {
    const { opener, dialog } = await askToRestore()
    await cancel(dialog)
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(orgName().value).toBe('Synthetic Test Clinic')
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null')).toEqual(SAVED)
    expect(screen.getByRole('status').textContent).toBe('')
    expect(document.activeElement).toBe(opener)
  })

  it('restores the defaults and clears local storage when confirmed', async () => {
    const { opener, dialog } = await askToRestore()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Restore defaults' }))
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(orgName().value).toBe(DEFAULT_SETTINGS.organizationName)
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull()
    expect(screen.getByRole('status').textContent).toBe('Preferences restored to defaults.')
    expect(document.activeElement).toBe(opener)
  })
})

describe('Settings — appearance', () => {
  it('offers Light, Dark and System, applying and saving a choice at once and apart from the form', async () => {
    render(<SettingsPage />)
    const group = screen.getByRole('radiogroup', { name: 'Theme' })
    const system = within(group).getByRole<HTMLInputElement>('radio', { name: /System/ })
    expect(system.checked).toBe(true)

    await userEvent.click(within(group).getByRole('radio', { name: /Dark/ }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(window.localStorage.getItem('medibridge.theme')).toBe('dark')
    // Not part of the saved settings form: no save needed, and the settings record is untouched.
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null')).toEqual(SAVED)

    // Restoring default settings does not change the theme.
    await userEvent.click(screen.getByRole('button', { name: 'Restore defaults' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Restore default preferences?' })
    await userEvent.click(within(dialog).getByRole('button', { name: /Restore/ }))
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull()
    expect(window.localStorage.getItem('medibridge.theme')).toBe('dark')
    expect(within(screen.getByRole('radiogroup', { name: 'Theme' })).getByRole<HTMLInputElement>('radio', { name: /Dark/ }).checked).toBe(true)
  })
})

describe('Settings — sections', () => {
  it('puts Appearance first, outside the saved preferences form', () => {
    render(<SettingsPage />)
    const headings = screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)
    expect(headings[0]).toBe('Appearance')
    expect(headings).toEqual(expect.arrayContaining(['Organization', 'Notifications', 'Demo environment']))
    const appearance = screen.getByRole('region', { name: 'Appearance' })
    expect(appearance.closest('form')).toBeNull()
    expect(screen.getByRole('button', { name: 'Save preferences' }).closest('form')).not.toBeNull()
  })

  it('describes each theme choice and marks the selected one in text, not colour alone', async () => {
    render(<SettingsPage />)
    const group = screen.getByRole('radiogroup', { name: 'Theme' })
    const card = (name: string) => within(group).getByRole('radio', { name: new RegExp(name) }).closest('label')!
    // The preference is shared module state; start from System whatever an earlier test chose.
    await userEvent.click(within(group).getByRole('radio', { name: /System/ }))
    expect(card('Light').textContent).toContain('Always light')
    expect(card('Dark').textContent).toContain('Always dark')
    expect(card('System').textContent).toContain('Match this device')
    expect(card('System').textContent).toContain('Selected')
    expect(card('Dark').textContent).not.toContain('Selected')

    await userEvent.click(within(group).getByRole('radio', { name: /Dark/ }))
    expect(card('Dark').textContent).toContain('Selected')
    expect(card('System').textContent).not.toContain('Selected')
  })

  it('moves between theme choices with the arrow keys', async () => {
    render(<SettingsPage />)
    const group = screen.getByRole('radiogroup', { name: 'Theme' })
    await userEvent.click(within(group).getByRole('radio', { name: /System/ }))
    await userEvent.keyboard('{ArrowLeft}')
    expect(within(group).getByRole<HTMLInputElement>('radio', { name: /Dark/ }).checked).toBe(true)
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('has no automatically detectable violations', async () => {
    render(<SettingsPage />)
    // Rendered without the application shell, so there is no main landmark around it here.
    const results = await axe(document.body, {
      rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
    })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})
