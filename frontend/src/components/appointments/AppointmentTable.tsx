import type { ApiAppointment } from '../../api/appointments'
import { describeSlot } from '../../lib/appointmentForm'
import { formatTimeRange, formatWeekdayDate } from '../../lib/format'
import { AppointmentStatusBadge } from '../domain/StatusBadges'
import { Button } from '../ui/Button'
import { DataTable, type Column } from '../ui/DataTable'
import { EmptyState } from '../ui/States'
import { patientOf, providerOf } from './names'

interface Props {
  appointments: ApiAppointment[]
  /** Offer reschedule and cancel (appointments:write); both only for scheduled appointments. */
  canWrite: boolean
  onReschedule: (appointment: ApiAppointment) => void
  onCancel: (appointment: ApiAppointment) => void
  empty: { title: string; description: string }
}

export function AppointmentTable({ appointments, canWrite, onReschedule, onCancel, empty }: Props) {
  const columns: Column<ApiAppointment>[] = [
    {
      key: 'when',
      header: 'Date & time',
      cell: (appointment) => (
        <div>
          <p className="font-medium whitespace-nowrap text-ink">
            <time dateTime={appointment.startsAt}>{formatWeekdayDate(appointment.startsAt)}</time>
          </p>
          <p className="text-xs whitespace-nowrap text-ink-muted tabular-nums">
            {formatTimeRange(appointment.startsAt, appointment.endsAt)}
          </p>
        </div>
      ),
    },
    {
      key: 'patient',
      header: 'Patient',
      cell: (appointment) => (
        <div>
          <p className="font-medium text-ink">{patientOf(appointment)}</p>
          <p className="text-xs text-ink-muted">Patient ID {appointment.patientId}</p>
        </div>
      ),
    },
    {
      key: 'provider',
      header: 'Provider',
      cell: (appointment) => (
        <div>
          <p>{providerOf(appointment)}</p>
          {appointment.details?.providerSpecialty && (
            <p className="text-xs text-ink-muted">{appointment.details.providerSpecialty}</p>
          )}
        </div>
      ),
    },
    {
      key: 'reason',
      header: 'Reason',
      cell: (appointment) => appointment.reason ?? <span className="text-ink-muted">Not specified</span>,
    },
    { key: 'status', header: 'Status', cell: (appointment) => <AppointmentStatusBadge status={appointment.status} /> },
  ]
  if (canWrite) {
    columns.push({
      key: 'actions',
      header: 'Actions',
      hideHeader: true,
      cell: (appointment) => {
        if (appointment.status !== 'scheduled') return null
        const subject = `${patientOf(appointment)}, ${describeSlot(appointment.startsAt, appointment.endsAt)}`
        return (
          <div className="flex gap-2">
            <Button size="sm" aria-label={`Reschedule appointment for ${subject}`} onClick={() => onReschedule(appointment)}>
              Reschedule
            </Button>
            <Button size="sm" aria-label={`Cancel appointment for ${subject}`} onClick={() => onCancel(appointment)}>
              Cancel
            </Button>
          </div>
        )
      },
    })
  }
  return (
    <DataTable
      caption="Appointments"
      columns={columns}
      rows={appointments}
      getRowKey={(appointment) => appointment.id}
      minWidth="900px"
      emptyState={<EmptyState icon="calendar" title={empty.title} description={empty.description} />}
    />
  )
}
