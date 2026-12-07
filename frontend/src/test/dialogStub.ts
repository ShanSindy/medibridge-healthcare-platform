/**
 * jsdom has no `HTMLDialogElement.showModal()` / `close()`. This stub provides only what the
 * components rely on: the `open` attribute and the `close` event. Modality, inertness and the
 * browser's Escape handling are not emulated; they are verified in a real browser instead.
 */
export function installDialogStub(): () => void {
  const proto = HTMLDialogElement.prototype
  const original = {
    showModal: Object.getOwnPropertyDescriptor(proto, 'showModal'),
    close: Object.getOwnPropertyDescriptor(proto, 'close'),
  }
  Object.defineProperty(proto, 'showModal', {
    configurable: true,
    value(this: HTMLDialogElement) {
      this.setAttribute('open', '')
    },
  })
  Object.defineProperty(proto, 'close', {
    configurable: true,
    value(this: HTMLDialogElement) {
      if (!this.hasAttribute('open')) return
      this.removeAttribute('open')
      this.dispatchEvent(new Event('close'))
    },
  })
  return () => {
    for (const name of ['showModal', 'close'] as const) {
      const descriptor = original[name]
      if (descriptor) Object.defineProperty(proto, name, descriptor)
      else delete (proto as unknown as Record<string, unknown>)[name]
    }
  }
}

/** What the browser does on Escape in a modal dialog: a cancelable `cancel` event, then close. */
export function pressEscapeIn(dialog: HTMLDialogElement): void {
  const cancel = new Event('cancel', { cancelable: true })
  if (dialog.dispatchEvent(cancel)) dialog.close()
}
