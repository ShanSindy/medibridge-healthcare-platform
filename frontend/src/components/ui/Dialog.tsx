import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { cx } from '../../lib/cx'
import { Button, IconButton } from './Button'

const DialogCloseContext = createContext<() => void>(() => {})

/** Closes the enclosing dialog (as the close button or Escape would). */
// eslint-disable-next-line react-refresh/only-export-components
export function useDialogClose(): () => void {
  return useContext(DialogCloseContext)
}

interface DialogProps {
  title: ReactNode
  /** Text under the title, e.g. a record identifier. */
  subtitle?: ReactNode
  /** Shown before the title, e.g. an avatar. */
  leading?: ReactNode
  /** Accessible name of the header close button, e.g. "Close provider details". Omit for no close button. */
  closeLabel?: string
  /** Called once the dialog has closed (close button, Escape, backdrop or `useDialogClose`). */
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
  /** The element to focus when the dialog opens; defaults to the browser's choice (the first control). */
  initialFocusRef?: RefObject<HTMLElement | null>
  /** Close when the backdrop is clicked. Default true; confirmations turn it off. */
  dismissOnBackdrop?: boolean
  role?: 'dialog' | 'alertdialog'
  describedBy?: string
  size?: 'sm' | 'md'
  /** `drawer`: a full-height panel on the right (full width on small screens) for a record profile. */
  variant?: 'modal' | 'drawer'
  /**
   * Called when Escape asks to close. Return false to keep the dialog open (e.g. to confirm
   * discarding unsaved changes first).
   */
  onEscape?: () => boolean
}

/**
 * Modal dialog on the native `<dialog>` element. `showModal()` makes the rest of the page inert,
 * keeps focus inside and closes on Escape. Focus returns to the element that opened it, also when
 * the dialog is removed without closing (e.g. the page changes).
 *
 * Render it only while it is open; `onClose` should remove it.
 */
export function Dialog({
  title,
  subtitle,
  leading,
  closeLabel,
  onClose,
  children,
  footer,
  initialFocusRef,
  dismissOnBackdrop = true,
  role = 'dialog',
  describedBy,
  size = 'md',
  variant = 'modal',
  onEscape,
}: DialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const titleId = useId()

  useEffect(() => {
    const dialog = dialogRef.current
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    initialFocusRef?.current?.focus()
    return () => {
      if (opener?.isConnected) opener.focus()
    }
    // Opens once per mount; the focus target is read at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const close = useCallback(() => {
    const dialog = dialogRef.current
    if (dialog?.open) dialog.close()
    else onClose()
  }, [onClose])

  const onBackdropClick = (event: MouseEvent<HTMLDialogElement>) => {
    if (dismissOnBackdrop && event.target === dialogRef.current) close()
  }

  return (
    <dialog
      ref={dialogRef}
      role={role === 'alertdialog' ? 'alertdialog' : undefined}
      aria-labelledby={titleId}
      aria-describedby={describedBy}
      onClose={onClose}
      onCancel={(event) => {
        if (onEscape && !onEscape()) event.preventDefault()
      }}
      onClick={onBackdropClick}
      className={cx(
        'w-full bg-surface p-0 text-ink shadow-overlay backdrop:bg-overlay',
        variant === 'drawer'
          ? 'm-0 ml-auto h-dvh max-h-none max-w-full open:flex open:flex-col sm:max-w-md'
          : cx('m-auto rounded-panel max-sm:max-w-[calc(100vw-2rem)]', size === 'sm' ? 'max-w-md' : 'max-w-lg'),
      )}
    >
      <DialogCloseContext.Provider value={close}>
        <div className="flex items-start gap-3 border-b border-line-subtle px-5 py-4">
          {leading}
          <div className="min-w-0 flex-1 self-center">
            <h2 id={titleId} className="text-base font-semibold text-ink">
              {title}
            </h2>
            {subtitle && <p className="text-sm text-ink-muted">{subtitle}</p>}
          </div>
          {closeLabel && <IconButton icon="close" label={closeLabel} onClick={close} className="-my-1.5 -mr-2" />}
        </div>
        {variant === 'drawer' ? (
          // A scrolling region must be reachable from the keyboard even when its content has no
          // control to focus (axe: scrollable-region-focusable, seen at 200% zoom).
          <div role="region" aria-labelledby={titleId} tabIndex={0} className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
            {children}
          </div>
        ) : (
          <div className="px-5 py-4">{children}</div>
        )}
        {footer && (
          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-line-subtle px-5 py-3">
            {footer}
          </div>
        )}
      </DialogCloseContext.Provider>
    </dialog>
  )
}

interface ConfirmDialogProps {
  title: string
  /** What will happen, in one or two sentences. */
  children: ReactNode
  confirmLabel: string
  cancelLabel?: string
  /** `danger` for actions that discard or remove something. */
  tone?: 'primary' | 'danger'
  onConfirm: () => void
  /** Called when the dialog closes without confirming. */
  onCancel: () => void
}

/**
 * Asks before an action. Focus starts on Cancel, so pressing Enter or Escape never confirms by
 * accident; the backdrop does not dismiss it. There is no header close button: Cancel and Escape
 * cover it, and a second control named like Cancel would be ambiguous.
 */
export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  cancelLabel = 'Cancel',
  tone = 'primary',
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  const descriptionId = useId()
  const confirmedRef = useRef(false)

  return (
    <Dialog
      role="alertdialog"
      size="sm"
      title={title}
      describedBy={descriptionId}
      initialFocusRef={cancelRef}
      dismissOnBackdrop={false}
      onClose={() => (confirmedRef.current ? onConfirm() : onCancel())}
      footer={<ConfirmActions {...{ cancelRef, cancelLabel, confirmLabel, tone, confirmedRef }} />}
    >
      <div id={descriptionId} className="text-sm text-ink-secondary">
        {children}
      </div>
    </Dialog>
  )
}

interface ConfirmActionsProps {
  cancelRef: RefObject<HTMLButtonElement | null>
  cancelLabel: string
  confirmLabel: string
  tone: 'primary' | 'danger'
  confirmedRef: RefObject<boolean>
}

function ConfirmActions({ cancelRef, cancelLabel, confirmLabel, tone, confirmedRef }: ConfirmActionsProps) {
  const close = useDialogClose()
  return (
    <>
      <Button ref={cancelRef} onClick={close}>
        {cancelLabel}
      </Button>
      <Button
        variant={tone}
        onClick={() => {
          confirmedRef.current = true
          close()
        }}
      >
        {confirmLabel}
      </Button>
    </>
  )
}
