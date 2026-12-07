/**
 * Patient profile in a right-hand drawer. It loads the current record (`GET /patients/{id}`)
 * rather than reusing the list row, so it reflects edits made elsewhere, and says plainly when the
 * record no longer exists. Only stored fields are shown.
 */
import { useCallback, type ReactNode } from 'react'
import { getPatient } from '../../api/patients'
import { useAsync } from '../../hooks/useAsync'
import { ageInYears, formatDateOnly, formatGender, initials } from '../../lib/format'
import { isApiError } from '../../services/http'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { Avatar, Callout } from '../ui/Misc'
import { EmptyState, ErrorState, LoadingState } from '../ui/States'

interface Props {
  patientId: number
  /** The name from the list row, shown until the record has loaded. */
  fallbackName: string
  canWrite: boolean
  onEdit: () => void
  onClose: () => void
}

export function PatientProfileDrawer({ patientId, fallbackName, canWrite, onEdit, onClose }: Props) {
  const fetchPatient = useCallback((signal: AbortSignal) => getPatient(patientId, { signal }), [patientId])
  const { state, reload } = useAsync(fetchPatient)
  const patient = state.status === 'success' ? state.data : null
  const name = patient ? `${patient.firstName} ${patient.lastName}` : fallbackName
  const [first = '', last = ''] = patient ? [patient.firstName, patient.lastName] : fallbackName.split(' ')

  return (
    <Dialog
      variant="drawer"
      title={name}
      subtitle={`Patient ID ${patientId}`}
      leading={<Avatar initials={initials(first, last)} size="lg" />}
      closeLabel="Close patient profile"
      onClose={onClose}
      footer={
        canWrite && patient ? (
          <Button variant="primary" onClick={onEdit}>
            Edit patient
          </Button>
        ) : undefined
      }
    >
      {state.status === 'loading' && <LoadingState label="Loading the patient record" rows={3} />}
      {state.status === 'error' &&
        (isApiError(state.error, 'not_found') ? (
          <EmptyState
            icon="search"
            title="This patient record no longer exists"
            description="It may have been removed. Close this panel and refresh the directory."
          />
        ) : (
          <ErrorState title="Unable to load the patient record" message={state.error.message} onRetry={reload} />
        ))}
      {patient && (
        <div className="space-y-6">
          <section aria-labelledby="patient-demographics">
            <h3 id="patient-demographics" className="text-overline font-semibold text-ink-muted uppercase">
              Demographics
            </h3>
            <dl className="mt-3 divide-y divide-line-subtle rounded-panel border border-line">
              <Field label="Patient ID">
                <span className="font-mono">{patient.id}</span>
              </Field>
              <Field label="Date of birth">
                {formatDateOnly(patient.dateOfBirth)}{' '}
                <span className="text-ink-muted">({ageInYears(patient.dateOfBirth, new Date())} years)</span>
              </Field>
              <Field label="Gender">{formatGender(patient.gender)}</Field>
            </dl>
          </section>
          <Callout title="What this record holds">
            MediBridge stores the patient’s name, date of birth and gender. Contact details, identifiers, care team
            and visit history are not available here.
          </Callout>
        </div>
      )}
    </Dialog>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[8rem_1fr] gap-3 px-4 py-3 text-sm">
      <dt className="text-ink-muted">{label}</dt>
      <dd className="min-w-0 text-ink tabular-nums">{children}</dd>
    </div>
  )
}
