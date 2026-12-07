// @vitest-environment jsdom
/** Restoring defaults asks first: cancelling keeps everything, confirming clears local preferences. */
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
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
