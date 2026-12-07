import { DATA_SOURCE, type DataSource } from '../config/api'
import { loadDemoData } from '../data/demo/load'
import type { Patient } from '../types/domain'
import { getAccessToken } from './auth'
import { authorizedRequest } from './authorizedRequest'
import { demoRequest } from './demoRequest'
import { parsePatientList } from './patientMapper'

export interface ListPatientsOptions {
  /** Defaults to the configured `VITE_DATA_SOURCE`. */
  source?: DataSource
  /** Returns the current access token (API mode). */
  getToken?: () => string | null
  /** Replaces the default handling of a rejected token (ending the requesting session). */
  onUnauthorized?: () => void
  /** Cancels the request (API mode); a cancelled request rejects with a `cancelled` ApiError. */
  signal?: AbortSignal
}

function sortByName(patients: Patient[]): Patient[] {
  return [...patients].sort(
    (a, b) =>
      a.lastName.localeCompare(b.lastName) || a.firstName.localeCompare(b.firstName) || a.id - b.id,
  )
}

/**
 * Lists patients, sorted by last then first name.
 *
 * - Demo mode: synthetic records, no network access. An API-mode build has none (see data/demo/load.ts).
 * - API mode: `GET /patients` with the signed-in user's Bearer token.
 *   Requires the backend `patients:read` permission (admin, clinician or scheduler).
 */
export async function listPatients({
  source = DATA_SOURCE,
  getToken = getAccessToken,
  onUnauthorized,
  signal,
}: ListPatientsOptions = {}): Promise<Patient[]> {
  if (source === 'demo') {
    const { demoPatients } = await loadDemoData()
    return demoRequest(() => sortByName(demoPatients))
  }

  const payload = await authorizedRequest('/patients', {
    getToken,
    onUnauthorized,
    signal,
    signInMessage: 'Sign in to view patients from the MediBridge API.',
  })
  return sortByName(parsePatientList(payload))
}
