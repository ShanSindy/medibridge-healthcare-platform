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
import { array, fail, integer, isoDateTime, oneOf, optionalString, record } from './validate'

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
  /** Changes with every write; sent back with a reschedule or cancellation so a stale one is refused (409). */
  version: number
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
    version: integer(item.version, `${path}.version`, { min: 1 }),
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

/* ------------------------------------------------------------------ */
/* Schedule page                                                       */
/* ------------------------------------------------------------------ */

/**
 * One server page of the schedule with patient and provider names. Unlike `listAppointments`, the
 * total is required: a page without `X-Total-Count` breaks the contract and is an invalid response
 * rather than a list shown with a guessed total.
 */
export async function listAppointmentPage(
  query: Omit<AppointmentQuery, 'includeDetails' | 'page'> & { page: PageRequest },
  options: ApiCallOptions = {},
): Promise<Extract<ListResult<ApiAppointment>, { kind: 'page' }>> {
  const result = await listAppointments({ ...query, includeDetails: true }, options)
  if (result.kind !== 'page' || result.total === null) fail('X-Total-Count')
  return result
}

/* ------------------------------------------------------------------ */
/* Single appointments and writes (appointments:write: admin, scheduler) */
/* ------------------------------------------------------------------ */

function checkId(id: number): void {
  if (!Number.isSafeInteger(id) || id < 1) throw new RangeError('An appointment id must be a positive integer')
}

function checkInstant(value: string, name: string): void {
  if (!TIMEZONE_AWARE.test(value)) throw new RangeError(`${name} must include a timezone offset`)
}

/** The record the backend returned for a write, which must be the status and (when known) id the write implies. */
function writtenRecord(
  data: unknown,
  status: number,
  expected: { status: number; appointmentStatus: AppointmentStatusValue; id?: number },
): ApiAppointment {
  if (status !== expected.status) fail('status')
  const appointment = parseAppointment(data, 'appointment', false)
  if (appointment.status !== expected.appointmentStatus) fail('appointment.status')
  if (expected.id !== undefined && appointment.id !== expected.id) fail('appointment.id')
  return appointment
}

export async function getAppointment(id: number, options: ApiCallOptions = {}): Promise<ApiAppointment> {
  checkId(id)
  const { data } = await authorizedFetch(`/appointments/${id}`, options)
  return parseAppointment(data, 'appointment', false)
}

export interface NewAppointment {
  patientId: number
  providerId: number
  /** ISO 8601 instant with an offset. */
  startsAt: string
  endsAt: string
  reason: string | null
}

/** `POST /appointments`: a new appointment, always `scheduled`. A provider overlap is a 409. */
export async function createAppointment(input: NewAppointment, options: ApiCallOptions = {}): Promise<ApiAppointment> {
  checkInstant(input.startsAt, 'starts_at')
  checkInstant(input.endsAt, 'ends_at')
  const { data, status } = await authorizedFetch('/appointments', {
    ...options,
    method: 'POST',
    json: {
      patient_id: input.patientId,
      provider_id: input.providerId,
      starts_at: input.startsAt,
      ends_at: input.endsAt,
      reason: input.reason,
    },
  })
  return writtenRecord(data, status, { status: 201, appointmentStatus: 'scheduled' })
}

export interface AppointmentChange {
  /** The version the user was looking at; the backend refuses the write if the appointment moved on (409). */
  version: number
  startsAt: string
  endsAt: string
  /** `PUT` replaces all four fields, so the current status and reason are sent back unchanged. */
  status: 'scheduled'
  reason: string | null
}

/**
 * `PUT /appointments/{id}`: moves a scheduled appointment; its status and reason are resent as they were.
 * The write is conditional on `change.version` (decided by the server, atomically). A 409 carries
 * `conflictCode`: `appointment_version_conflict` (changed since loaded) or `appointment_state_conflict`
 * (no longer scheduled). It is never resent automatically.
 */
export async function rescheduleAppointment(
  id: number,
  change: AppointmentChange,
  options: ApiCallOptions = {},
): Promise<ApiAppointment> {
  checkId(id)
  checkInstant(change.startsAt, 'starts_at')
  checkInstant(change.endsAt, 'ends_at')
  const { data, status } = await authorizedFetch(`/appointments/${id}`, {
    ...options,
    method: 'PUT',
    json: {
      version: change.version,
      starts_at: change.startsAt,
      ends_at: change.endsAt,
      status: change.status,
      reason: change.reason,
    },
  })
  return writtenRecord(data, status, { status: 200, appointmentStatus: 'scheduled', id })
}

/**
 * `PATCH /appointments/{id}/cancel`, conditional on `version` (the one the user was looking at). An already
 * cancelled appointment comes back unchanged whatever the version; a completed one is a 409.
 */
export async function cancelAppointment(
  id: number,
  version: number,
  options: ApiCallOptions = {},
): Promise<ApiAppointment> {
  checkId(id)
  if (!Number.isSafeInteger(version) || version < 1) throw new RangeError('An appointment version must be a positive integer')
  const { data, status } = await authorizedFetch(`/appointments/${id}/cancel`, {
    ...options,
    method: 'PATCH',
    json: { version },
  })
  return writtenRecord(data, status, { status: 200, appointmentStatus: 'cancelled', id })
}
