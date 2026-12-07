import { describe, expect, it } from 'vitest'
import { EMPTY_PATIENT_FORM, toPatientInput, validatePatientForm, type PatientFormValues } from './patientForm'

const TODAY = '2026-12-07'
const VALID: PatientFormValues = { firstName: 'Ada', lastName: 'Synthetic', dateOfBirth: '1980-04-02', gender: 'female' }

describe('patient form validation', () => {
  it('accepts a complete form', () => {
    expect(validatePatientForm(VALID, TODAY)).toEqual({})
  })

  it('asks for every required field on an empty form', () => {
    expect(validatePatientForm(EMPTY_PATIENT_FORM, TODAY)).toEqual({
      firstName: 'Enter the first name',
      lastName: 'Enter the last name',
      dateOfBirth: 'Enter the date of birth',
      gender: 'Select a gender',
    })
  })

  it('treats whitespace-only names as empty', () => {
    expect(validatePatientForm({ ...VALID, firstName: '   ', lastName: '\t' }, TODAY)).toMatchObject({
      firstName: 'Enter the first name',
      lastName: 'Enter the last name',
    })
  })

  it('limits names to 100 characters after trimming', () => {
    expect(validatePatientForm({ ...VALID, firstName: ` ${'a'.repeat(100)} ` }, TODAY)).toEqual({})
    expect(validatePatientForm({ ...VALID, lastName: 'a'.repeat(101) }, TODAY)).toEqual({
      lastName: 'Last name must be 100 characters or fewer',
    })
  })

  it('rejects an impossible calendar date', () => {
    expect(validatePatientForm({ ...VALID, dateOfBirth: '2026-02-30' }, TODAY)).toEqual({ dateOfBirth: 'Enter a real date' })
    expect(validatePatientForm({ ...VALID, dateOfBirth: '1980/04/02' }, TODAY)).toEqual({ dateOfBirth: 'Enter a real date' })
  })

  it('rejects a future date of birth but accepts today', () => {
    expect(validatePatientForm({ ...VALID, dateOfBirth: '2026-12-08' }, TODAY)).toEqual({
      dateOfBirth: 'Date of birth can’t be in the future',
    })
    expect(validatePatientForm({ ...VALID, dateOfBirth: TODAY }, TODAY)).toEqual({})
  })

  it('accepts only the backend gender values', () => {
    expect(validatePatientForm({ ...VALID, gender: 'nonbinary' as never }, TODAY)).toEqual({ gender: 'Select a gender' })
  })

  it('trims names when building the request', () => {
    expect(toPatientInput({ ...VALID, firstName: '  Ada ', lastName: ' Synthetic' })).toEqual({
      firstName: 'Ada',
      lastName: 'Synthetic',
      dateOfBirth: '1980-04-02',
      gender: 'female',
    })
  })
})
