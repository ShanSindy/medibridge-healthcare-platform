/**
 * Readable summaries of FHIR resources, built defensively from optional fields.
 *
 * A resource arrives from the server and only its type and id are checked (api/fhir.ts), so every
 * other field is treated as untrusted: a value of the wrong type is ignored, and a field that is
 * missing is left out. Nothing is invented or defaulted ("Unknown", "N/A"), and nothing is
 * interpreted as markup (the result is plain text for React to escape).
 */
import type { FhirResource } from '../api/fhir'
import { formatDateOnly } from './format'

export interface Detail {
  label: string
  value: string
}

export interface ResourceView {
  /** What to call the resource: a name where there is one, otherwise "<Type> <id>". */
  title: string
  /** Short list for a result card: the first row of each kind. Excludes the type and id. */
  summary: Detail[]
  /** Every field this view knows about, starting with the resource type and id. */
  fields: Detail[]
}

function text(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const trimmed = value.trim()
  return trimmed === '' ? undefined : trimmed
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function object(value: unknown): Record<string, unknown> | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : undefined
}

function humanName(value: unknown): string | undefined {
  const name = object(value)
  if (!name) return undefined
  const given = list(name.given).flatMap((part) => text(part) ?? [])
  const prefix = list(name.prefix).flatMap((part) => text(part) ?? [])
  const suffix = list(name.suffix).flatMap((part) => text(part) ?? [])
  const built = [...prefix, ...given, text(name.family), ...suffix].filter(Boolean).join(' ')
  return text(name.text) ?? (built === '' ? undefined : built)
}

function names(resource: FhirResource): string[] {
  return list(resource.name).flatMap((name) => humanName(name) ?? [])
}

function identifiers(resource: FhirResource): Detail[] {
  return list(resource.identifier).flatMap((entry) => {
    const identifier = object(entry)
    const value = text(identifier?.value)
    if (!value) return []
    const system = text(identifier?.system)
    return [{ label: 'Identifier', value: system ? `${value} (${system})` : value }]
  })
}

function telecom(resource: FhirResource): Detail[] {
  return list(resource.telecom).flatMap((entry) => {
    const point = object(entry)
    const value = text(point?.value)
    if (!value) return []
    const system = text(point?.system)
    return [{ label: system ? system.charAt(0).toUpperCase() + system.slice(1) : 'Contact', value }]
  })
}

function birthDate(resource: FhirResource): Detail[] {
  const value = text(resource.birthDate)
  if (!value) return []
  // FHIR allows partial dates (year, year-month); those are shown as sent.
  return [{ label: 'Birth date', value: /^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDateOnly(value) : value }]
}

function codeableText(value: unknown): string | undefined {
  const concept = object(value)
  if (!concept) return undefined
  const fromCoding = list(concept.coding).flatMap((coding) => text(object(coding)?.display) ?? [])[0]
  return text(concept.text) ?? fromCoding
}

function patientView(resource: FhirResource): { title?: string; details: Detail[] } {
  const all = names(resource)
  const gender = text(resource.gender)
  return {
    title: all[0],
    details: [
      ...all.map((value) => ({ label: 'Name', value })),
      ...(gender ? [{ label: 'Gender', value: gender }] : []),
      ...birthDate(resource),
      ...identifiers(resource),
    ],
  }
}

function practitionerView(resource: FhirResource): { title?: string; details: Detail[] } {
  const all = names(resource)
  return {
    title: all[0],
    details: [...all.map((value) => ({ label: 'Name', value })), ...identifiers(resource), ...telecom(resource)],
  }
}

function roleView(resource: FhirResource): { title?: string; details: Detail[] } {
  const practitioner = object(resource.practitioner)
  const display = text(practitioner?.display)
  const reference = text(practitioner?.reference)
  const specialties = list(resource.specialty).flatMap((entry) => codeableText(entry) ?? [])
  return {
    title: display ?? reference,
    details: [
      ...(display && reference ? [{ label: 'Practitioner', value: reference }] : []),
      ...(specialties.length ? [{ label: 'Specialty', value: specialties.join(', ') }] : []),
      ...(typeof resource.active === 'boolean' ? [{ label: 'Active', value: resource.active ? 'Yes' : 'No' }] : []),
      ...identifiers(resource),
    ],
  }
}

export function describeResource(resource: FhirResource): ResourceView {
  const view =
    resource.resourceType === 'Patient'
      ? patientView(resource)
      : resource.resourceType === 'Practitioner'
        ? practitionerView(resource)
        : roleView(resource)
  const firstOfEach = new Map<string, Detail>()
  for (const detail of view.details) if (!firstOfEach.has(detail.label)) firstOfEach.set(detail.label, detail)
  // The title already says the name, so the card does not repeat it.
  const summary = [...firstOfEach.values()].filter((detail) => !(detail.label === 'Name'))
  return {
    title: view.title ?? `${resource.resourceType} ${resource.id}`,
    summary,
    fields: [
      { label: 'Resource type', value: resource.resourceType },
      { label: 'ID', value: resource.id },
      ...view.details,
    ],
  }
}
