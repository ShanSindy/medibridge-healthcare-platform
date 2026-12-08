import { describe, expect, it } from 'vitest'
import type { FhirResource } from '../api/fhir'
import { describeResource } from './fhirDisplay'

const patient = (extra: Record<string, unknown> = {}): FhirResource => ({ resourceType: 'Patient', id: '12', ...extra })
const labels = (details: Array<{ label: string }>) => details.map((detail) => detail.label)
const value = (details: Array<{ label: string; value: string }>, label: string) =>
  details.find((detail) => detail.label === label)?.value

describe('describeResource: Patient', () => {
  const full = patient({
    name: [{ use: 'official', family: 'Syntheticson', given: ['Quill', 'Ann'] }],
    gender: 'female',
    birthDate: '1980-02-03',
    identifier: [
      { system: 'urn:example:mrn', value: 'MRN-0001' },
      { value: 'ALT-7' },
    ],
  })

  it('builds the title and the card summary from the fields present', () => {
    const view = describeResource(full)
    expect(view.title).toBe('Quill Ann Syntheticson')
    expect(view.summary).toEqual([
      { label: 'Gender', value: 'female' },
      { label: 'Birth date', value: 'Feb 3, 1980' },
      { label: 'Identifier', value: 'MRN-0001 (urn:example:mrn)' },
    ])
  })

  it('lists every identifier, with its system, in the full field list', () => {
    const { fields } = describeResource(full)
    expect(fields.filter((field) => field.label === 'Identifier').map((field) => field.value)).toEqual([
      'MRN-0001 (urn:example:mrn)',
      'ALT-7',
    ])
    expect(fields.slice(0, 2)).toEqual([
      { label: 'Resource type', value: 'Patient' },
      { label: 'ID', value: '12' },
    ])
  })

  it('omits what is missing and never writes "undefined", "null" or a placeholder', () => {
    const view = describeResource(patient())
    expect(view.title).toBe('Patient 12')
    expect(view.summary).toEqual([])
    expect(labels(view.fields)).toEqual(['Resource type', 'ID'])
    const text = JSON.stringify(view)
    expect(text).not.toMatch(/undefined|null|Unknown|N\/A/)
  })

  it('prefers the name text and ignores values of the wrong type', () => {
    expect(describeResource(patient({ name: [{ text: 'Display Name', family: 'Other' }] })).title).toBe('Display Name')
    const hostile = describeResource(
      patient({
        name: 'not a list',
        gender: 5,
        birthDate: { y: 1 },
        identifier: [null, 'x', { value: 7 }, { value: '  ' }],
      }),
    )
    expect(hostile.title).toBe('Patient 12')
    expect(hostile.summary).toEqual([])
    expect(describeResource(patient({ name: [{ given: [1, null, 'Real'], family: 3 }] })).title).toBe('Real')
  })

  it('shows a partial birth date as the server sent it', () => {
    expect(value(describeResource(patient({ birthDate: '1980-02' })).summary, 'Birth date')).toBe('1980-02')
  })

  it('renders a name as plain text, never as markup', () => {
    const { title } = describeResource(patient({ name: [{ family: '<img src=x onerror=alert(1)>' }] }))
    expect(title).toBe('<img src=x onerror=alert(1)>')
  })
})

describe('describeResource: Practitioner and PractitionerRole', () => {
  it('shows a practitioner name and the contact points present', () => {
    const view = describeResource({
      resourceType: 'Practitioner',
      id: '3',
      name: [{ family: 'Mockwell', given: ['Given03'] }],
      telecom: [
        { system: 'email', value: 'p3@example.test' },
        { system: 'phone', value: '555-0103' },
        { system: 'fax', value: '555-0100' },
        { value: 'no-system' },
      ],
    })
    expect(view.title).toBe('Given03 Mockwell')
    expect(view.summary).toEqual([
      { label: 'Email', value: 'p3@example.test' },
      { label: 'Phone', value: '555-0103' },
      { label: 'Fax', value: '555-0100' },
      { label: 'Contact', value: 'no-system' },
    ])
  })

  it('has no contact rows when the practitioner has none', () => {
    expect(describeResource({ resourceType: 'Practitioner', id: '4', name: [{ family: 'Only' }] }).summary).toEqual([])
  })

  it('shows the role practitioner, specialty and active flag', () => {
    const view = describeResource({
      resourceType: 'PractitionerRole',
      id: '3',
      practitioner: { reference: 'Practitioner/3' },
      specialty: [{ text: 'Cardiology' }, { coding: [{ display: 'Neurology' }] }],
      active: false,
    })
    expect(view.title).toBe('Practitioner/3')
    expect(view.summary).toEqual([
      { label: 'Specialty', value: 'Cardiology, Neurology' },
      { label: 'Active', value: 'No' },
    ])
  })

  it('prefers the practitioner display text and omits an absent active flag', () => {
    const view = describeResource({
      resourceType: 'PractitionerRole',
      id: '5',
      practitioner: { reference: 'Practitioner/5', display: 'Dr Display' },
      active: true,
    })
    expect(view.title).toBe('Dr Display')
    expect(view.summary).toEqual([
      { label: 'Practitioner', value: 'Practitioner/5' },
      { label: 'Active', value: 'Yes' },
    ])
    expect(describeResource({ resourceType: 'PractitionerRole', id: '6' }).title).toBe('PractitionerRole 6')
  })
})
