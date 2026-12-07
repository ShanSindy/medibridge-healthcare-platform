import { loadDemoData } from '../data/demo/load'
import { patientName, providerName } from '../lib/format'
import type { Appointment, AppointmentDetails, Patient, Provider } from '../types/domain'
import { demoRequest } from './demoRequest'

/** Joins appointments with patient and provider display details. */
export function toAppointmentDetails(
  appointments: Appointment[],
  patients: Patient[],
  providers: Provider[],
): AppointmentDetails[] {
  const patientsById = new Map(patients.map((patient) => [patient.id, patient]))
  const providersById = new Map(providers.map((provider) => [provider.id, provider]))

  return appointments
    .map((appointment) => {
      const patient = patientsById.get(appointment.patientId)
      const provider = providersById.get(appointment.providerId)
      return {
        ...appointment,
        patientName: patient ? patientName(patient) : `Patient #${appointment.patientId}`,
        patientMrn: patient?.mrn ?? '—',
        providerName: provider ? providerName(provider) : `Provider #${appointment.providerId}`,
        providerSpecialty: provider?.specialty ?? '—',
      }
    })
    .sort((a, b) => a.startsAt.localeCompare(b.startsAt))
}

/**
 * Lists the synthetic demo appointments with patient and provider details, ordered by start time.
 *
 * Demo builds only: rejects in an API-mode build. The typed API client is `listAppointments` in
 * api/appointments.ts; the schedule pages are not connected to it yet.
 */
export async function listDemoAppointments(): Promise<AppointmentDetails[]> {
  const { demoAppointments, demoPatients, demoProviders } = await loadDemoData()
  return demoRequest(() => toAppointmentDetails(demoAppointments, demoPatients, demoProviders))
}
