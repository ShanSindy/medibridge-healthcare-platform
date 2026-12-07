/**
 * `GET /appointments` (permission `appointments:read`: admin, clinician, scheduler).
 *
 * - Only patient, provider or status filters: the complete matching list, no total header.
 * - Any schedule parameter (time range, limit/offset, sort, details): `X-Total-Count` is sent.
 *   With limit/offset the response is one page; without them it is every match.
 * - `includeDetails` adds patient and provider names and also needs `patients:read` and
 *   `providers:read`; the backend answers 403 rather than omitting them.
 */
import { authorizedFetch } from '../services/authorizedRequest'
import { checkPageRequest, parseTotalCount, serverPage, type ListResult, type PageRequest } from './pagination'
import type { ApiCallOptions } from './request'
import { array, integer, isoDateTime, oneOf, optionalString, record } from './validate'

export const APPOINTMENT_STATUSES = ['scheduled', 'completed', 'cancelled'] as const
export type AppointmentStatusValue = (typeof APPOINTMENT_STATUSES)[number]

export interface ApiAppointment {
  id: number
  patientId: number
  providerId: number
  startsAt: string
  endsAt: string
  reason: string | null
  status: AppointmentStatusValue
  createdAt: string
  /** Present only when requested with `includeDetails`. */
  details?: { patientName: string | null; providerName: string | null; providerSpecialty: string | null }
}

export interface AppointmentQuery {
  patientId?: number
  providerId?: number
  status?: AppointmentStatusValue
  /** Inclusive; must carry a timezone offset (ISO 8601). */
  startsFrom?: string
  /** Exclusive; must carry a timezone offset and be later than `startsFrom`. */
  startsBefore?: string
  includeDetails?: boolean
  page?: PageRequest
}

export function parseAppointment(value: unknown, path: string, withDetails: boolean): ApiAppointment {
  const item = record(value, path)
  const appointment: ApiAppointment = {
    id: integer(item.id, `${path}.id`, { min: 1 }),
    patientId: integer(item.patient_id, `${path}.patient_id`, { min: 1 }),
    providerId: integer(item.provider_id, `${path}.provider_id`, { min: 1 }),
    startsAt: isoDateTime(item.starts_at, `${path}.starts_at`),
    endsAt: isoDateTime(item.ends_at, `${path}.ends_at`),
    reason: optionalString(item.reason, `${path}.reason`),
    status: oneOf(item.status, `${path}.status`, APPOINTMENT_STATUSES),
    createdAt: isoDateTime(item.created_at, `${path}.created_at`),
  }
  if (withDetails) {
    appointment.details = {
      patientName: optionalString(item.patient_name, `${path}.patient_name`),
      providerName: optionalString(item.provider_name, `${path}.provider_name`),
      providerSpecialty: optionalString(item.provider_specialty, `${path}.provider_specialty`),
    }
  }
  return appointment
}

const TIMEZONE_AWARE = /(Z|[+-]\d{2}:\d{2})$/

export async function listAppointments(
  query: AppointmentQuery = {},
  options: ApiCallOptions = {},
): Promise<ListResult<ApiAppointment>> {
  const { page, includeDetails = false } = query
  if (page) checkPageRequest(page)
  for (const bound of [query.startsFrom, query.startsBefore]) {
    if (bound !== undefined && !TIMEZONE_AWARE.test(bound)) {
      throw new RangeError('Appointment time bounds must include a timezone offset')
    }
  }
  const response = await authorizedFetch('/appointments', {
    ...options,
    query: {
      patient_id: query.patientId,
      provider_id: query.providerId,
      status: query.status,
      starts_from: query.startsFrom,
      starts_before: query.startsBefore,
      include_details: includeDetails || undefined,
      limit: page?.limit,
      offset: page?.offset,
    },
  })
  const items = array(response.data, 'appointments', (item, path) => parseAppointment(item, path, includeDetails))
  return page ? serverPage(items, page, parseTotalCount(response.headers)) : { kind: 'complete', items }
}
