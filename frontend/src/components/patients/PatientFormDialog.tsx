/**
 * Registers a patient (`POST /patients`) or edits one (`PUT /patients/{id}`).
 *
 * - Editing starts from the current record (`GET /patients/{id}`), not the list row.
 * - Fields are validated here first (lib/patientForm.ts). A failed submit moves focus to an error
 *   summary whose links lead to each field; each field also shows its own error.
 * - One request at a time: the submit button is disabled and a ref guards against a second submit.
 * - Server errors use the shared allowlist; a record removed meanwhile is reported as such. When
 *   the outcome is unknown (no response, timeout, 5xx), the form says so rather than "not saved".
 * - Writes are not versioned by the backend, so a save replaces the record as stored (last write wins).
 * - Closing with unsaved changes asks first. Unmounting (e.g. the session ends) cancels the request.
 */
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { createPatient, getPatient, updatePatient } from '../../api/patients'
import { useAsync } from '../../hooks/useAsync'
import {
  EMPTY_PATIENT_FORM,
  NAME_MAX_LENGTH,
  toPatientInput,
  validatePatientForm,
  type PatientFormErrors,
  type PatientFormValues,
} from '../../lib/patientForm'
import { isApiError } from '../../services/http'
import type { Gender, Patient } from '../../types/domain'
import { Button } from '../ui/Button'
import { ConfirmDialog, Dialog } from '../ui/Dialog'
import { SelectField, TextField, type SelectOption } from '../ui/FormFields'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'

export type PatientFormMode = { kind: 'create' } | { kind: 'edit'; id: number }

interface Props {
  mode: PatientFormMode
  onSaved: (patient: Patient, mode: PatientFormMode) => void
  onClose: () => void
}

const GENDER_OPTIONS: SelectOption<Gender | ''>[] = [
  { value: '', label: 'Choose…' },
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'other', label: 'Other' },
  { value: 'unknown', label: 'Unknown' },
]

const FIELD_ORDER: Array<keyof PatientFormValues> = ['firstName', 'lastName', 'dateOfBirth', 'gender']

const GONE = 'This patient record no longer exists. Close this form and refresh the directory.'

/**
 * Failures after which the write may still have been applied: the request may have reached the
 * server (no response, timeout, 5xx), or the server answered with success but an unreadable body.
 * These are never reported as "not saved", and nothing is resent automatically.
 */
const UNCERTAIN_KINDS = ['network', 'timeout', 'server', 'invalid_response'] as const

interface SaveProblem {
  title: string
  message: string
}

function saveProblem(error: unknown, isCreate: boolean): SaveProblem {
  if (UNCERTAIN_KINDS.some((kind) => isApiError(error, kind))) {
    return isCreate
      ? {
          title: 'We couldn’t confirm whether the patient was registered',
          message:
            'The request may have reached MediBridge. To avoid a duplicate record, search the directory for this patient before registering again.',
        }
      : {
          title: 'We couldn’t confirm whether your changes were saved',
          message: 'The request may have reached MediBridge. Close this form and reopen the patient to check before editing again.',
        }
  }
  const message = isApiError(error, 'not_found')
    ? GONE
    : error instanceof Error
      ? error.message
      : 'The patient could not be saved.'
  return { title: 'The patient was not saved', message }
}

/** The local calendar date as YYYY-MM-DD (the backend checks again with its own date). */
function localToday(): string {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

const valuesOf = (patient: Patient): PatientFormValues => ({
  firstName: patient.firstName,
  lastName: patient.lastName,
  dateOfBirth: patient.dateOfBirth,
  gender: patient.gender,
})

export function PatientFormDialog({ mode, onSaved, onClose }: Props) {
  if (mode.kind === 'create') {
    return <FormShell mode={mode} initial={EMPTY_PATIENT_FORM} onSaved={onSaved} onClose={onClose} />
  }
  return <EditLoader id={mode.id} mode={mode} onSaved={onSaved} onClose={onClose} />
}

function EditLoader({ id, mode, onSaved, onClose }: Props & { id: number }) {
  const fetchPatient = useCallback((signal: AbortSignal) => getPatient(id, { signal }), [id])
  const { state, reload } = useAsync(fetchPatient)
  if (state.status === 'success') {
    return <FormShell mode={mode} initial={valuesOf(state.data)} onSaved={onSaved} onClose={onClose} />
  }
  return (
    <Dialog title="Edit patient" closeLabel="Close" onClose={onClose}>
      {state.status === 'loading' ? (
        <LoadingState label="Loading the patient record" rows={3} />
      ) : isApiError(state.error, 'not_found') ? (
        <EmptyState icon="search" title="This patient record no longer exists" description="Close this form and refresh the directory." />
      ) : (
        <ErrorState title="Unable to load the patient record" message={state.error.message} onRetry={reload} />
      )}
    </Dialog>
  )
}

interface ShellProps extends Omit<Props, 'mode'> {
  mode: PatientFormMode
  initial: PatientFormValues
}

function FormShell({ mode, initial, onSaved, onClose }: ShellProps) {
  const formId = useId()
  const ids = {
    firstName: `${formId}-first`,
    lastName: `${formId}-last`,
    dateOfBirth: `${formId}-dob`,
    gender: `${formId}-gender`,
  }
  const [values, setValues] = useState(initial)
  const [submitted, setSubmitted] = useState(false)
  const [saving, setSaving] = useState(false)
  const [serverError, setServerError] = useState<SaveProblem | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [focusSummary, setFocusSummary] = useState(0)
  const savingRef = useRef(false)
  const controllerRef = useRef<AbortController | null>(null)
  const summaryRef = useRef<HTMLDivElement>(null)
  const today = localToday()

  const errors: PatientFormErrors = submitted ? validatePatientForm(values, today) : {}
  const problems = FIELD_ORDER.filter((field) => errors[field])
  const dirty = FIELD_ORDER.some((field) => values[field] !== initial[field])
  const isCreate = mode.kind === 'create'

  useEffect(() => () => controllerRef.current?.abort(), [])
  useEffect(() => {
    if (focusSummary) summaryRef.current?.focus()
  }, [focusSummary])

  const set = (field: keyof PatientFormValues) => (value: string) => setValues((current) => ({ ...current, [field]: value }))

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (savingRef.current) return
    setSubmitted(true)
    setServerError(null)
    if (Object.keys(validatePatientForm(values, today)).length > 0) {
      setFocusSummary((count) => count + 1)
      return
    }
    savingRef.current = true
    setSaving(true)
    const controller = new AbortController()
    controllerRef.current = controller
    try {
      const input = toPatientInput(values)
      const patient = isCreate
        ? await createPatient(input, { signal: controller.signal })
        : await updatePatient(mode.id, input, { signal: controller.signal })
      if (!controller.signal.aborted) onSaved(patient, mode)
    } catch (error) {
      if (controller.signal.aborted || isApiError(error, 'cancelled')) return
      setServerError(saveProblem(error, isCreate))
    } finally {
      savingRef.current = false
      if (!controller.signal.aborted) setSaving(false)
    }
  }

  function requestClose() {
    if (saving) return
    if (dirty) setConfirming(true)
    else onClose()
  }

  return (
    <>
      <Dialog
        title={isCreate ? 'Register patient' : 'Edit patient'}
        subtitle={isCreate ? 'Fields marked * are required.' : `Patient ID ${mode.id} · fields marked * are required.`}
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
            <Button type="submit" form={formId} variant="primary" disabled={saving} aria-busy={saving || undefined}>
              {saving ? 'Saving…' : isCreate ? 'Register patient' : 'Save changes'}
            </Button>
          </>
        }
      >
        <form id={formId} noValidate onSubmit={submit} className="space-y-4">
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
                        document.getElementById(ids[field])?.focus()
                      }}
                      className="inline-flex min-h-6 items-center text-danger-fg underline underline-offset-2"
                    >
                      {errors[field]}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {serverError && (
            <div role="alert" className="rounded-panel border border-danger-line bg-danger-bg px-4 py-3 text-sm text-danger-fg">
              <p className="font-semibold">{serverError.title}</p>
              <p>{serverError.message}</p>
            </div>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField
              id={ids.firstName}
              label="First name"
              required
              autoComplete="off"
              maxLength={NAME_MAX_LENGTH + 20}
              value={values.firstName}
              error={errors.firstName}
              onChange={set('firstName')}
              disabled={saving}
            />
            <TextField
              id={ids.lastName}
              label="Last name"
              required
              autoComplete="off"
              maxLength={NAME_MAX_LENGTH + 20}
              value={values.lastName}
              error={errors.lastName}
              onChange={set('lastName')}
              disabled={saving}
            />
            <TextField
              id={ids.dateOfBirth}
              type="date"
              label="Date of birth"
              required
              max={today}
              value={values.dateOfBirth}
              error={errors.dateOfBirth}
              onChange={set('dateOfBirth')}
              disabled={saving}
            />
            <SelectField
              id={ids.gender}
              label="Gender"
              required
              options={GENDER_OPTIONS}
              value={values.gender}
              error={errors.gender}
              onChange={set('gender')}
              disabled={saving}
            />
          </div>
          {!isCreate && (
            <p className="text-xs text-ink-muted">
              Saving replaces the stored record. If someone else changed it after you opened this form, their change
              is overwritten.
            </p>
          )}
        </form>
      </Dialog>
      {confirming && (
        <ConfirmDialog
          title="Discard these details?"
          confirmLabel="Discard"
          cancelLabel="Keep editing"
          tone="danger"
          onConfirm={onClose}
          onCancel={() => setConfirming(false)}
        >
          The {isCreate ? 'details you entered' : 'changes you made'} will not be saved.
        </ConfirmDialog>
      )}
    </>
  )
}
