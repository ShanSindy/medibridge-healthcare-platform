import type { ApiAppointment } from '../../api/appointments'

/** Names come from `include_details`; a record the details could not name falls back to its id, never a guess. */
export const patientOf = (appointment: ApiAppointment) =>
  appointment.details?.patientName ?? `Patient #${appointment.patientId}`
export const providerOf = (appointment: ApiAppointment) =>
  appointment.details?.providerName ?? `Provider #${appointment.providerId}`
