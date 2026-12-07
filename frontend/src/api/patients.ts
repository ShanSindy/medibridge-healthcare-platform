/**
 * Patient records: `GET /patients/{id}` (patients:read), `POST /patients` and `PUT /patients/{id}`
 * (patients:write: admin, clinician). Searching and paging are in api/directory.ts.
 *
 * The backend stores only first name, last name, date of birth and gender; nothing else is sent or
 * shown. Writes are not versioned: a PUT replaces the record as it is on the server (last write wins).
 */
import { authorizedRequest } from '../services/authorizedRequest'
import { parsePatient } from '../services/patientMapper'
import type { Gender, Patient } from '../types/domain'
import type { ApiCallOptions } from './request'

export interface PatientInput {
  firstName: string
  lastName: string
  /** YYYY-MM-DD. */
  dateOfBirth: string
  gender: Gender
}

function checkId(id: number): void {
  if (!Number.isSafeInteger(id) || id < 1) throw new RangeError('A patient id must be a positive integer')
}

const body = (input: PatientInput) => ({
  first_name: input.firstName,
  last_name: input.lastName,
  date_of_birth: input.dateOfBirth,
  gender: input.gender,
})

export async function getPatient(id: number, options: ApiCallOptions = {}): Promise<Patient> {
  checkId(id)
  return parsePatient(await authorizedRequest(`/patients/${id}`, options))
}

export async function createPatient(input: PatientInput, options: ApiCallOptions = {}): Promise<Patient> {
  return parsePatient(await authorizedRequest('/patients', { ...options, method: 'POST', json: body(input) }))
}

export async function updatePatient(id: number, input: PatientInput, options: ApiCallOptions = {}): Promise<Patient> {
  checkId(id)
  return parsePatient(await authorizedRequest(`/patients/${id}`, { ...options, method: 'PUT', json: body(input) }))
}
