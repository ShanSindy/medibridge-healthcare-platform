/**
 * Books (`POST /appointments`) or reschedules (`PUT /appointments/{id}`) an appointment
 * (appointments:write: admin, scheduler).
 *
 * - Two steps: the form, then a summary to confirm. Nothing is sent before the confirmation.
 * - Checks mirror the backend (end after start, reason up to 500 characters, both people chosen); the
 *   server stays authoritative, and only it knows about overlaps for a provider (409).
 * - A time the clocks skip is refused; a time that occurs twice uses its first occurrence and says so.
 * - Rescheduling resends the appointment's status (`scheduled`) and reason, because `PUT` replaces all four
 *   fields, together with the `version` the user was looking at. The server decides atomically whether that
 *   version is still current; the dialog does not read first. A refusal (409) keeps what the user entered:
 *   a changed appointment is re-read (a read, never a write), its new version is adopted and the user must
 *   confirm again; a cancelled or completed one blocks the write. Nothing is resent automatically.
 * - One request at a time (a ref guards a second click). When the outcome is unknown (no response,
 *   timeout, 5xx) it says so, never resends, and keeps the submit disabled until the user has checked
 *   the schedule or chosen to start over. Unmounting (e.g. sign-out) cancels the request.
 * - Closing with entered values asks first.
 */
import { useEffect, useId, useRef, useState, type FormEvent, type RefObject } from 'react'
import { createAppointment, getAppointment, rescheduleAppointment, type ApiAppointment } from '../../api/appointments'
import { describeSlot, resolveSlot, type SlotErrors } from '../../lib/appointmentForm'
import { toLocalInputValue, zoneLabelFor, zoneName } from '../../lib/appointmentTime'
import { isApiError } from '../../services/http'
import { Button } from '../ui/Button'
import { ConfirmDialog, Dialog } from '../ui/Dialog'
import { patientOf, providerOf } from './names'
import { DateTimeField } from './DateTimeField'
import { DirectoryPicker, type Chosen } from './DirectoryPicker'
import { describePatient, describeProvider, searchPatientsByFamily, searchProvidersByName } from './useSchedule'
import {
  CONFLICT_MESSAGE,
  FORBIDDEN_MESSAGE,
  GONE_MESSAGE,
  UNCERTAIN_MESSAGE,
  UNCERTAIN_TITLE,
  isUncertainOutcome,
  messageOf,
  sameInstant,
} from './writeProblems'

export type AppointmentFormMode = { kind: 'book' } | { kind: 'reschedule'; appointment: ApiAppointment }

interface Props {
  mode: AppointmentFormMode
  /** The write is done (or confirmed done): close, refresh and tell the user. */
  onDone: (message: string) => void
  onClose: () => void
  /** Reload the schedule behind the dialog. */
  onRefresh: () => void
}

type Problem = { kind: 'unknown' } | { kind: 'error' | 'info'; title?: string; message: string }
type Field = 'patient' | 'provider' | 'start' | 'end' | 'reason'
type Errors = SlotErrors & { patient?: string; provider?: string }

const FIELD_ORDER: Field[] = ['patient', 'provider', 'start', 'end', 'reason']

export function AppointmentFormDialog({ mode, onDone, onClose, onRefresh }: Props) {
  const book = mode.kind === 'book'
  const appointment = mode.kind === 'reschedule' ? mode.appointment : null
  const formId = useId()
  const initial = {
    start: appointment ? toLocalInputValue(appointment.startsAt) : '',
    end: appointment ? toLocalInputValue(appointment.endsAt) : '',
  }
  const [patient, setPatient] = useState<Chosen | null>(null)
  const [provider, setProvider] = useState<Chosen | null>(null)
  const [start, setStart] = useState(initial.start)
  const [end, setEnd] = useState(initial.end)
  const [reason, setReason] = useState('')
  // What the next PUT is conditional on: the version and reason the user was looking at, replaced only by a
  // deliberate re-read after the server refused a stale write.
  const [base, setBase] = useState({ version: appointment?.version ?? 0, reason: appointment?.reason ?? null })
  const [step, setStep] = useState<'edit' | 'confirm'>('edit')
  const [submitted, setSubmitted] = useState(false)
  const [saving, setSaving] = useState(false)
  const [blocked, setBlocked] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [discarding, setDiscarding] = useState(false)
  const [focusSummary, setFocusSummary] = useState(0)
  const busyRef = useRef(false)
  const controllerRef = useRef<AbortController | null>(null)
  const summaryRef = useRef<HTMLDivElement>(null)
  const stepRef = useRef<HTMLDivElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const shownStep = useRef(step)

  useEffect(() => () => controllerRef.current?.abort(), [])
  useEffect(() => {
    if (focusSummary) summaryRef.current?.focus()
  }, [focusSummary])
  // The button that was focused is replaced when the step changes, which would drop focus to the page: keep it in the dialog.
  useEffect(() => {
    if (shownStep.current === step) return
    shownStep.current = step
    if (step === 'confirm') stepRef.current?.focus()
    else formRef.current?.querySelector<HTMLElement>('input, textarea, select, button')?.focus()
  }, [step])

  const resolved = resolveSlot({ start, end, reason: book ? reason : '' })
  const errors: Errors = {}
  if (book && !patient) errors.patient = 'Choose a patient'
  if (book && !provider) errors.provider = 'Choose a provider'
  if (!resolved.ok) Object.assign(errors, resolved.errors)
  const shown: Errors = submitted ? errors : {}
  const problems = FIELD_ORDER.filter((field) => shown[field])
  const ids: Record<Field, string> = {
    patient: `${formId}-patient`,
    provider: `${formId}-provider`,
    start: `${formId}-start`,
    end: `${formId}-end`,
    reason: `${formId}-reason`,
  }

  const dirty = book ? patient !== null || provider !== null || start !== '' || end !== '' || reason !== '' : start !== initial.start || end !== initial.end
  const requestClose = () => {
    if (saving) return
    if (dirty) setDiscarding(true)
    else onClose()
  }

  function review(event: FormEvent) {
    event.preventDefault()
    setSubmitted(true)
    setProblem(null)
    if (Object.keys(errors).length > 0) {
      setFocusSummary((count) => count + 1)
      return
    }
    setStep('confirm')
  }

  const begin = () => {
    const controller = new AbortController()
    controllerRef.current = controller
    return controller
  }

  async function send() {
    if (busyRef.current || blocked || !resolved.ok) return
    if (book && (!patient || !provider)) return
    busyRef.current = true
    setSaving(true)
    setProblem(null)
    const controller = begin()
    try {
      if (book && patient && provider) {
        await createAppointment(
          {
            patientId: patient.id,
            providerId: provider.id,
            startsAt: resolved.slot.startsAt,
            endsAt: resolved.slot.endsAt,
            reason: resolved.slot.reason,
          },
          { signal: controller.signal },
        )
      } else if (appointment) {
        await rescheduleAppointment(
          appointment.id,
          {
            version: base.version,
            startsAt: resolved.slot.startsAt,
            endsAt: resolved.slot.endsAt,
            status: 'scheduled',
            reason: base.reason,
          },
          { signal: controller.signal },
        )
      }
      if (!controller.signal.aborted) onDone(book ? 'Appointment booked.' : 'Appointment rescheduled.')
    } catch (error) {
      if (controller.signal.aborted || isApiError(error, 'cancelled')) return
      await fail(error, controller)
    } finally {
      busyRef.current = false
      if (!controller.signal.aborted) setSaving(false)
    }
  }

  /** The appointment changed under the user (or can no longer change): say so, keep their input. */
  async function staleAppointment(error: { conflictCode?: string }, controller: AbortController) {
    if (!appointment) return
    const notSaved = (title: string, message: string): Problem => ({ kind: 'error', title, message })
    const closed = (title: string, message: string) => {
      setProblem(notSaved(title, message))
      setBlocked(true)
      onRefresh()
    }
    if (error.conflictCode !== 'appointment_version_conflict') {
      closed(
        'This appointment can no longer be rescheduled',
        'It was cancelled or completed since the schedule loaded, so nothing was changed. The schedule has been refreshed.',
      )
      return
    }
    try {
      const current = await getAppointment(appointment.id, { signal: controller.signal })
      if (controller.signal.aborted) return
      if (current.status !== 'scheduled') {
        closed(
          'This appointment can no longer be rescheduled',
          `It is now ${current.status}, so nothing was changed. The schedule has been refreshed.`,
        )
        return
      }
      setBase({ version: current.version, reason: current.reason })
      onRefresh()
      setStep('edit')
      setProblem({
        kind: 'error',
        title: 'This appointment was changed by someone else',
        message: `It is now ${describeSlot(current.startsAt, current.endsAt)}${
          current.reason ? ` (reason: ${current.reason})` : ''
        }. Nothing was saved, and what you entered is kept. Review it, and confirm again only if it still applies.`,
      })
    } catch (readError) {
      if (controller.signal.aborted || isApiError(readError, 'cancelled')) return
      if (isApiError(readError, 'not_found')) {
        closed('This appointment no longer exists', GONE_MESSAGE)
        return
      }
      // The read failed, so the new version is unknown: block rather than offer a write that will be refused.
      setProblem(
        notSaved(
          'This appointment was changed by someone else',
          'Nothing was saved, and what you entered is kept, but the current details could not be loaded. Close this dialog and reopen the appointment.',
        ),
      )
      setBlocked(true)
    }
  }

  async function fail(error: unknown, controller: AbortController) {
    const notSaved = (message: string, title = 'The appointment was not saved'): Problem => ({ kind: 'error', title, message })
    if (isUncertainOutcome(error)) {
      setProblem({ kind: 'unknown' })
      setBlocked(true)
    } else if (isApiError(error, 'conflict') && error.conflictCode && appointment) {
      await staleAppointment(error, controller)
    } else if (isApiError(error, 'conflict')) {
      setStep('edit')
      setProblem(notSaved(CONFLICT_MESSAGE, 'That time is not free for this provider'))
    } else if (isApiError(error, 'not_found')) {
      if (appointment) {
        setProblem(notSaved(GONE_MESSAGE, 'This appointment no longer exists'))
        setBlocked(true)
        onRefresh()
      } else {
        const which = /patient/i.test(error.message) ? 'patient' : /provider/i.test(error.message) ? 'provider' : null
        setStep('edit')
        setProblem(
          notSaved(which ? `The ${which} no longer exists. Choose another and try again.` : 'The patient or provider no longer exists.'),
        )
      }
    } else if (isApiError(error, 'forbidden')) {
      setProblem(notSaved(FORBIDDEN_MESSAGE))
    } else {
      setProblem(notSaved(messageOf(error, 'The appointment could not be saved.')))
    }
  }

  /** After an unknown outcome: look at the server (a reschedule), or reload the schedule (a booking). */
  async function check() {
    if (busyRef.current) return
    if (!appointment) {
      onRefresh()
      setBlocked(false)
      setProblem({
        kind: 'info',
        message: 'The schedule was refreshed. Look for this booking in it before you try again, so it is not booked twice.',
      })
      return
    }
    busyRef.current = true
    setSaving(true)
    const controller = begin()
    try {
      const current = await getAppointment(appointment.id, { signal: controller.signal })
      if (controller.signal.aborted) return
      onRefresh()
      if (
        resolved.ok &&
        current.status === 'scheduled' &&
        sameInstant(current.startsAt, resolved.slot.startsAt) &&
        sameInstant(current.endsAt, resolved.slot.endsAt)
      ) {
        onDone('The change was saved.')
        return
      }
      setBlocked(false)
      setProblem({
        kind: 'info',
        message: sameInstant(current.startsAt, appointment.startsAt)
          ? 'The appointment still has its original time, so the change was not applied. You can try again.'
          : 'The appointment has a different time from the one you asked for. The schedule was refreshed; review it before you try again.',
      })
    } catch (error) {
      if (controller.signal.aborted || isApiError(error, 'cancelled')) return
      if (isApiError(error, 'not_found')) {
        onRefresh()
        setProblem({ kind: 'error', title: 'This appointment no longer exists', message: GONE_MESSAGE })
      } else {
        setProblem({ kind: 'error', title: 'The check did not complete', message: messageOf(error, 'Try again.') })
      }
    } finally {
      busyRef.current = false
      if (!controller.signal.aborted) setSaving(false)
    }
  }

  const startOver = () => {
    setProblem(null)
    setBlocked(false)
    setStep('edit')
  }

  return (
    <>
      <Dialog
        title={book ? 'Book appointment' : 'Reschedule appointment'}
        subtitle={appointment ? `${patientOf(appointment)} with ${providerOf(appointment)}` : 'Fields marked * are required.'}
        dismissOnBackdrop={false}
        onEscape={() => {
          requestClose()
          return false
        }}
        onClose={onClose}
        footer={
          <>
            <Button onClick={requestClose} disabled={saving}>
              Cancel
            </Button>
            {step === 'confirm' ? (
              <>
                <Button onClick={startOver} disabled={saving}>
                  Back
                </Button>
                <Button variant="primary" onClick={send} disabled={saving || blocked} aria-busy={saving || undefined}>
                  {saving ? 'Saving…' : book ? 'Confirm booking' : 'Confirm new time'}
                </Button>
              </>
            ) : (
              <Button type="submit" form={formId} variant="primary" disabled={saving}>
                {book ? 'Review booking' : 'Review change'}
              </Button>
            )}
          </>
        }
      >
        {problem?.kind === 'unknown' && (
          <div role="alert" className="mb-4 rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm text-danger-fg">
            <p className="font-semibold">{UNCERTAIN_TITLE}</p>
            <p>{UNCERTAIN_MESSAGE}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button size="sm" onClick={check} disabled={saving}>
                {appointment ? 'Check the appointment' : 'Refresh schedule'}
              </Button>
              <Button size="sm" onClick={startOver} disabled={saving}>
                Start over
              </Button>
            </div>
          </div>
        )}
        {problem?.kind === 'error' && (
          <div role="alert" className="mb-4 rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm text-danger-fg">
            {problem.title && <p className="font-semibold">{problem.title}</p>}
            <p>{problem.message}</p>
          </div>
        )}
        {problem?.kind === 'info' && (
          <p role="status" className="mb-4 rounded-panel border border-info-line bg-info-bg px-4 py-3 text-sm text-info-fg">
            {problem.message}
          </p>
        )}

        {step === 'confirm' && resolved.ok ? (
          <Summary
            containerRef={stepRef}
            book={book}
            patient={patient?.label ?? ''}
            provider={provider?.label ?? ''}
            appointment={appointment}
            slot={resolved.slot}
          />
        ) : (
          <form ref={formRef} id={formId} noValidate onSubmit={review} className="space-y-4">
            {problems.length > 0 && (
              <div
                ref={summaryRef}
                role="alert"
                tabIndex={-1}
                aria-labelledby={`${formId}-summary`}
                className="rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
              >
                <h3 id={`${formId}-summary`} className="font-semibold text-danger-fg">
                  Check the highlighted {problems.length === 1 ? 'field' : 'fields'}
                </h3>
                <ul className="mt-1 list-disc space-y-0.5 pl-5">
                  {problems.map((field) => (
                    <li key={field}>
                      <a
                        href={`#${ids[field]}`}
                        onClick={(event) => {
                          event.preventDefault()
                          const target = document.getElementById(ids[field])
                          ;(target?.querySelector<HTMLElement>('input, button') ?? target)?.focus()
                        }}
                        className="inline-flex min-h-6 items-center text-danger-fg underline underline-offset-2"
                      >
                        {shown[field]}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {book && (
              <div className="grid gap-4">
                <div id={ids.patient}>
                  <DirectoryPicker
                    label="Patient"
                    searchLabel="Search patients by family name"
                    searchHint="Beginning of the family name"
                    clearLabel="Change patient"
                    required
                    error={shown.patient}
                    search={searchPatientsByFamily}
                    describe={describePatient}
                    chosen={patient}
                    onChoose={setPatient}
                    onClear={() => setPatient(null)}
                    disabled={saving}
                  />
                </div>
                <div id={ids.provider}>
                  <DirectoryPicker
                    label="Provider"
                    searchLabel="Search providers by name"
                    searchHint="Beginning of the first or last name"
                    clearLabel="Change provider"
                    required
                    error={shown.provider}
                    search={searchProvidersByName}
                    describe={describeProvider}
                    chosen={provider}
                    onChoose={setProvider}
                    onClear={() => setProvider(null)}
                    disabled={saving}
                  />
                </div>
              </div>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <DateTimeField
                id={ids.start}
                label="Start"
                required
                value={start}
                error={shown.start}
                hint={`Times are in ${zoneName()}`}
                onChange={setStart}
                disabled={saving}
              />
              <DateTimeField id={ids.end} label="End" required value={end} error={shown.end} onChange={setEnd} disabled={saving} />
            </div>
            {book ? (
              <div>
                <label htmlFor={ids.reason} className="mb-1.5 block text-sm font-medium text-ink">
                  Reason (optional)
                </label>
                <textarea
                  id={ids.reason}
                  rows={3}
                  value={reason}
                  disabled={saving}
                  aria-invalid={shown.reason ? true : undefined}
                  aria-describedby={`${ids.reason}-count`}
                  onChange={(event) => setReason(event.target.value)}
                  className="block w-full rounded-control border-0 bg-surface px-3 py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden disabled:bg-surface-sunken"
                />
                <p
                  id={`${ids.reason}-count`}
                  className={shown.reason ? 'mt-1.5 text-xs font-medium text-danger-fg' : 'mt-1.5 text-xs text-ink-muted'}
                >
                  {shown.reason ?? `${reason.length} of 500 characters`}
                </p>
              </div>
            ) : (
              <p className="text-xs text-ink-muted">
                Only the time changes. The status stays scheduled and the reason is kept as it is.
              </p>
            )}
          </form>
        )}
      </Dialog>
      {discarding && (
        <ConfirmDialog
          title="Discard these details?"
          confirmLabel="Discard"
          cancelLabel="Keep editing"
          tone="danger"
          onConfirm={onClose}
          onCancel={() => setDiscarding(false)}
        >
          What you entered will not be saved.
        </ConfirmDialog>
      )}
    </>
  )
}

function Summary({
  containerRef,
  book,
  patient,
  provider,
  appointment,
  slot,
}: {
  containerRef: RefObject<HTMLDivElement | null>
  book: boolean
  patient: string
  provider: string
  appointment: ApiAppointment | null
  slot: { startsAt: string; endsAt: string; reason: string | null; notes: string[] }
}) {
  return (
    <div ref={containerRef} tabIndex={-1} className="space-y-3 text-sm text-ink focus:outline-hidden">
      {book ? (
        <p className="font-medium">
          Book {patient} with {provider} on {describeSlot(slot.startsAt, slot.endsAt)}.
        </p>
      ) : (
        appointment && (
          <p className="font-medium">
            From {describeSlot(appointment.startsAt, appointment.endsAt)} to {describeSlot(slot.startsAt, slot.endsAt)}.
          </p>
        )
      )}
      {book && <p className="text-ink-secondary">Reason: {slot.reason ?? 'not given'}</p>}
      <p className="text-ink-secondary">
        Times are in {zoneLabelFor(appointment ? [appointment.startsAt, slot.startsAt] : [slot.startsAt])}.
      </p>
      {slot.notes.map((note) => (
        <p key={note} className="text-ink-secondary">
          {note}
        </p>
      ))}
      <p className="text-ink-secondary">Nothing is saved until you confirm.</p>
    </div>
  )
}
