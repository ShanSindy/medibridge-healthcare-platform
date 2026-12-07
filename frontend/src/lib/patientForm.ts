/**
 * Registration and edit form rules, mirroring the backend `PatientCreate` model: names of 1-100
 * characters after trimming, a real date of birth not after today, and one of the four gender values.
 * The messages are written here; backend validation text is never shown directly.
 */
import type { PatientInput } from '../api/patients'
import { isValidDateOnly } from '../services/patientMapper'
import type { Gender } from '../types/domain'

export const NAME_MAX_LENGTH = 100
export const GENDERS: readonly Gender[] = ['female', 'male', 'other', 'unknown']

export interface PatientFormValues {
  firstName: string
  lastName: string
  dateOfBirth: string
  /** Empty until chosen: there is no default, so a gender is never recorded by accident. */
  gender: Gender | ''
}

export type PatientFormErrors = Partial<Record<keyof PatientFormValues, string>>

export const EMPTY_PATIENT_FORM: PatientFormValues = { firstName: '', lastName: '', dateOfBirth: '', gender: '' }

function nameProblem(value: string, label: 'first name' | 'last name'): string | undefined {
  const trimmed = value.trim()
  if (!trimmed) return `Enter the ${label}`
  if (trimmed.length > NAME_MAX_LENGTH) {
    return `${label[0].toUpperCase()}${label.slice(1)} must be ${NAME_MAX_LENGTH} characters or fewer`
  }
  return undefined
}

/** `today` is the local calendar date as YYYY-MM-DD; the backend checks again with its own date. */
export function validatePatientForm(values: PatientFormValues, today: string): PatientFormErrors {
  const errors: PatientFormErrors = {}
  const first = nameProblem(values.firstName, 'first name')
  const last = nameProblem(values.lastName, 'last name')
  if (first) errors.firstName = first
  if (last) errors.lastName = last
  if (!values.dateOfBirth) errors.dateOfBirth = 'Enter the date of birth'
  else if (!isValidDateOnly(values.dateOfBirth)) errors.dateOfBirth = 'Enter a real date'
  else if (values.dateOfBirth > today) errors.dateOfBirth = 'Date of birth can’t be in the future'
  if (!(GENDERS as readonly string[]).includes(values.gender)) errors.gender = 'Select a gender'
  return errors
}

/** The request body for a form that passed validation. */
export function toPatientInput(values: PatientFormValues): PatientInput {
  return {
    firstName: values.firstName.trim(),
    lastName: values.lastName.trim(),
    dateOfBirth: values.dateOfBirth,
    gender: values.gender as Gender,
  }
}
