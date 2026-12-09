/**
 * Confirms and sends `PATCH /appointments/{id}/cancel` (appointments:write).
 *
 * Asks first, naming the patient, provider and time. One request at a time. When the outcome is
 * unknown (no response, timeout, 5xx) it says so, never resends, and lets the user check the
 * appointment on the server before trying again. Unmounting (e.g. sign-out) cancels the request.
 */
import { useEffect, useId, useRef, useState, type RefObject } from 'react'
import { cancelAppointment, getAppointment, type ApiAppointment } from '../../api/appointments'
import { describeSlot } from '../../lib/appointmentForm'
import { isApiError } from '../../services/http'
import { Button } from '../ui/Button'
import { Dialog, useDialogClose } from '../ui/Dialog'
import { patientOf, providerOf } from './names'
import { FORBIDDEN_MESSAGE, GONE_MESSAGE, UNCERTAIN_MESSAGE, UNCERTAIN_TITLE, isUncertainOutcome, messageOf } from './writeProblems'

interface Props {
  appointment: ApiAppointment
  onDone: (message: string) => void
  onClose: () => void
  onRefresh: () => void
}

type Problem = { kind: 'unknown' } | { kind: 'error' | 'info'; message: string }

export function CancelAppointmentDialog({ appointment, onDone, onClose, onRefresh }: Props) {
  const descriptionId = useId()
  const keepRef = useRef<HTMLButtonElement>(null)
  const controllerRef = useRef<AbortController | null>(null)
  const sendingRef = useRef(false)
  const [busy, setBusy] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)

  useEffect(() => () => controllerRef.current?.abort(), [])

  const start = () => {
    const controller = new AbortController()
    controllerRef.current = controller
    return controller
  }

  async function confirm() {
    if (sendingRef.current || blocked) return
    sendingRef.current = true
    setBusy(true)
    setProblem(null)
    const controller = start()
    try {
      await cancelAppointment(appointment.id, { signal: controller.signal })
      if (!controller.signal.aborted) onDone('Appointment cancelled.')
    } catch (error) {
      if (controller.signal.aborted || isApiError(error, 'cancelled')) return
      if (isUncertainOutcome(error)) {
        setProblem({ kind: 'unknown' })
        setBlocked(true)
      } else if (isApiError(error, 'not_found')) {
        setProblem({ kind: 'error', message: GONE_MESSAGE })
        setBlocked(true)
        onRefresh()
      } else if (isApiError(error, 'forbidden')) {
        setProblem({ kind: 'error', message: FORBIDDEN_MESSAGE })
      } else {
        setProblem({ kind: 'error', message: messageOf(error, 'The appointment could not be cancelled.') })
      }
    } finally {
      sendingRef.current = false
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  async function check() {
    if (sendingRef.current) return
    sendingRef.current = true
    setBusy(true)
    const controller = start()
    try {
      const current = await getAppointment(appointment.id, { signal: controller.signal })
      if (controller.signal.aborted) return
      onRefresh()
      if (current.status === 'cancelled') {
        onDone('The cancellation was saved.')
      } else {
        setBlocked(false)
        setProblem({
          kind: 'info',
          message: `This appointment is still ${current.status}, so the cancellation was not applied. You can try again.`,
        })
      }
    } catch (error) {
      if (controller.signal.aborted || isApiError(error, 'cancelled')) return
      if (isApiError(error, 'not_found')) {
        onRefresh()
        setProblem({ kind: 'error', message: GONE_MESSAGE })
      } else {
        setProblem({ kind: 'error', message: `${messageOf(error, 'The check did not complete.')} Try again.` })
      }
    } finally {
      sendingRef.current = false
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return (
    <Dialog
      role="alertdialog"
      size="sm"
      title="Cancel this appointment?"
      describedBy={descriptionId}
      initialFocusRef={keepRef}
      dismissOnBackdrop={false}
      onEscape={() => !busy}
      onClose={onClose}
      footer={<Actions keepRef={keepRef} busy={busy} blocked={blocked} onConfirm={confirm} />}
    >
      <div id={descriptionId} className="space-y-2 text-sm text-ink-secondary">
        <p>
          {patientOf(appointment)} with {providerOf(appointment)}, {describeSlot(appointment.startsAt, appointment.endsAt)}.
        </p>
        <p>The appointment will be marked cancelled. This cannot be undone here.</p>
      </div>
      {problem?.kind === 'unknown' && (
        <div role="alert" className="mt-4 rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm text-danger-fg">
          <p className="font-semibold">{UNCERTAIN_TITLE}</p>
          <p>{UNCERTAIN_MESSAGE}</p>
          <Button className="mt-2" size="sm" onClick={check} disabled={busy}>
            Check the appointment
          </Button>
        </div>
      )}
      {problem?.kind === 'error' && (
        <div role="alert" className="mt-4 rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm text-danger-fg">
          <p className="font-semibold">The appointment was not cancelled</p>
          <p>{problem.message}</p>
        </div>
      )}
      {problem?.kind === 'info' && (
        <p role="status" className="mt-4 rounded-panel border border-info-line bg-info-bg px-4 py-3 text-sm text-info-fg">
          {problem.message}
        </p>
      )}
    </Dialog>
  )
}

function Actions({
  keepRef,
  busy,
  blocked,
  onConfirm,
}: {
  keepRef: RefObject<HTMLButtonElement | null>
  busy: boolean
  blocked: boolean
  onConfirm: () => void
}) {
  const close = useDialogClose()
  return (
    <>
      <Button ref={keepRef} onClick={close} disabled={busy}>
        Keep appointment
      </Button>
      <Button variant="danger" onClick={onConfirm} disabled={busy || blocked} aria-busy={busy || undefined}>
        {busy ? 'Working…' : 'Cancel appointment'}
      </Button>
    </>
  )
}
