// @vitest-environment jsdom
/**
 * Dialog and ConfirmDialog in jsdom with a minimal `<dialog>` stub (see test/dialogStub.ts):
 * labelling, initial focus, every close path, focus restoration and which callback a
 * confirmation calls. Modality and native Escape handling are checked in a real browser.
 */
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef, useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { axe } from 'vitest-axe'
import { installDialogStub, pressEscapeIn } from '../../test/dialogStub'
import { ConfirmDialog, Dialog, useDialogClose } from './Dialog'

let restoreDialog: () => void
beforeEach(() => {
  restoreDialog = installDialogStub()
})
afterEach(() => {
  cleanup()
  restoreDialog()
})

function openDialog(): HTMLDialogElement {
  const dialog = document.querySelector('dialog')
  if (!dialog?.open) throw new Error('expected an open dialog')
  return dialog
}

function FooterClose() {
  const close = useDialogClose()
  return <button onClick={close}>Done</button>
}

/** An opener button that mounts the dialog, as the pages do. */
function Harness({ onClose = () => {}, dismissOnBackdrop }: { onClose?: () => void; dismissOnBackdrop?: boolean }) {
  const [open, setOpen] = useState(false)
  const focusRef = useRef<HTMLInputElement>(null)
  return (
    <>
      <button onClick={() => setOpen(true)}>Open details</button>
      {open && (
        <Dialog
          title="Record details"
          subtitle="Synthetic record"
          closeLabel="Close record details"
          initialFocusRef={focusRef}
          dismissOnBackdrop={dismissOnBackdrop}
          footer={<FooterClose />}
          onClose={() => {
            onClose()
            setOpen(false)
          }}
        >
          <label>
            Note <input ref={focusRef} />
          </label>
        </Dialog>
      )}
    </>
  )
}

describe('Dialog', () => {
  it('opens modally, is named by its title and focuses the requested element', async () => {
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Open details' }))
    const dialog = openDialog()
    expect(screen.getByRole('dialog', { name: 'Record details' })).toBe(dialog)
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Note' }))
  })

  it.each([
    ['the close button', () => userEvent.click(screen.getByRole('button', { name: 'Close record details' }))],
    ['a control using useDialogClose', () => userEvent.click(screen.getByRole('button', { name: 'Done' }))],
    ['Escape', async () => pressEscapeIn(openDialog())],
    ['a backdrop click', async () => fireEvent.click(openDialog())],
  ])('closes through %s, calls onClose once and returns focus to the opener', async (_, act) => {
    const onClose = vi.fn()
    render(<Harness onClose={onClose} />)
    const opener = screen.getByRole('button', { name: 'Open details' })
    await userEvent.click(opener)
    await act()
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(document.querySelector('dialog')).toBeNull()
    expect(document.activeElement).toBe(opener)
  })

  it('ignores clicks inside the panel and, when told to, on the backdrop', async () => {
    const onClose = vi.fn()
    render(<Harness onClose={onClose} dismissOnBackdrop={false} />)
    await userEvent.click(screen.getByRole('button', { name: 'Open details' }))
    await userEvent.click(screen.getByText('Synthetic record'))
    fireEvent.click(openDialog())
    expect(onClose).not.toHaveBeenCalled()
    expect(openDialog().open).toBe(true)
  })

  it('returns focus to the opener when it is removed without closing (e.g. navigation)', async () => {
    function Unmounting() {
      const [open, setOpen] = useState(false)
      return (
        <>
          <button onClick={() => setOpen(true)}>Open</button>
          <button onClick={() => setOpen(false)}>Remove</button>
          {open && (
            <Dialog title="Details" closeLabel="Close" onClose={() => {}}>
              Body
            </Dialog>
          )}
        </>
      )
    }
    render(<Unmounting />)
    const opener = screen.getByRole('button', { name: 'Open' })
    await userEvent.click(opener)
    fireEvent.click(screen.getByRole('button', { name: 'Remove', hidden: true }))
    expect(document.querySelector('dialog')).toBeNull()
    expect(document.activeElement).toBe(opener)
  })

  it('makes a drawer body keyboard-reachable and named by the title, so it can scroll without a mouse', () => {
    render(
      <Dialog title="Mira Eriksen" variant="drawer" closeLabel="Close profile" onClose={() => {}}>
        <p>Profile text that may be taller than the screen at high zoom.</p>
      </Dialog>,
    )
    const body = within(openDialog()).getByRole('region', { name: 'Mira Eriksen' })
    expect(body.getAttribute('tabindex')).toBe('0')
    expect(body.className).toContain('overflow-y-auto')
  })

  it('does not make an ordinary modal body a tab stop', () => {
    render(
      <Dialog title="Edit" onClose={() => {}}>
        <input aria-label="Name" />
      </Dialog>,
    )
    expect(within(openDialog()).queryByRole('region')).toBeNull()
  })

  it('has no automatically detectable violations while open', async () => {
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Open details' }))
    const results = await axe(document.body, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})

function ConfirmHarness({ onConfirm, onCancel }: { onConfirm: () => void; onCancel: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Delete draft</button>
      {open && (
        <ConfirmDialog
          title="Delete this draft?"
          confirmLabel="Delete"
          tone="danger"
          onConfirm={() => {
            setOpen(false)
            onConfirm()
          }}
          onCancel={() => {
            setOpen(false)
            onCancel()
          }}
        >
          The synthetic draft will be removed.
        </ConfirmDialog>
      )}
    </>
  )
}

describe('ConfirmDialog', () => {
  async function open() {
    const onConfirm = vi.fn()
    const onCancel = vi.fn()
    render(<ConfirmHarness onConfirm={onConfirm} onCancel={onCancel} />)
    const opener = screen.getByRole('button', { name: 'Delete draft' })
    await userEvent.click(opener)
    return { onConfirm, onCancel, opener }
  }

  it('is an alert dialog, named and described, with focus on Cancel', async () => {
    await open()
    const dialog = screen.getByRole('alertdialog', { name: 'Delete this draft?' })
    const description = document.getElementById(dialog.getAttribute('aria-describedby') ?? '')
    expect(description?.textContent).toBe('The synthetic draft will be removed.')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }))
    expect(within(dialog).getAllByRole('button').map((button) => button.textContent)).toEqual(['Cancel', 'Delete'])
  })

  it('confirms only through the confirm button', async () => {
    const { onConfirm, onCancel, opener } = await open()
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(onCancel).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(opener)
  })

  it('pressing Enter on the initially focused button cancels', async () => {
    const { onConfirm, onCancel } = await open()
    await userEvent.keyboard('{Enter}')
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it.each([
    ['Cancel', () => userEvent.click(screen.getByRole('button', { name: 'Cancel' }))],
    ['Escape', async () => pressEscapeIn(openDialog())],
  ])('cancels through %s and returns focus to the opener', async (_, act) => {
    const { onConfirm, onCancel, opener } = await open()
    await act()
    expect(onCancel).toHaveBeenCalledTimes(1)
    expect(onConfirm).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(opener)
  })

  it('is not dismissed by a backdrop click', async () => {
    const { onConfirm, onCancel } = await open()
    fireEvent.click(openDialog())
    expect(openDialog().open).toBe(true)
    expect(onConfirm).not.toHaveBeenCalled()
    expect(onCancel).not.toHaveBeenCalled()
  })

  it('has no automatically detectable violations while open', async () => {
    await open()
    const results = await axe(document.body, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations.map((violation) => `${violation.id}: ${violation.help}`)).toEqual([])
  })
})
