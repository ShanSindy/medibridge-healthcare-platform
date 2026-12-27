/**
 * Pure helpers for the audit view: turning the filter form into the query `GET /audit-logs`
 * accepts (or inline errors, with nothing sent), and displaying events. Nothing here looks up
 * names or invents fields; unknown actions are shown as the backend wrote them.
 */
import type { AuditQuery } from '../api/activity'

export const AUDIT_PAGE_SIZE = 50
export const MAX_USER_ID = 2147483647
const MAX_TEXT = 100

export interface AuditForm {
  action: string
  resourceType: string
  resourceId: string
  outcome: '' | 'success' | 'failure'
  userId: string
  /** `datetime-local` values (local time, no zone). */
  from: string
  to: string
}

export const EMPTY_AUDIT_FORM: AuditForm = {
  action: '',
  resourceType: '',
  resourceId: '',
  outcome: '',
  userId: '',
  from: '',
  to: '',
}

export type AuditFilters = Omit<AuditQuery, 'page'>
export type AuditFormErrors = Partial<Record<keyof AuditForm, string>>

export type BuiltFilters = { ok: true; filters: AuditFilters } | { ok: false; errors: AuditFormErrors }

const TEXT_FIELDS = [
  ['action', 'Action'],
  ['resourceType', 'Resource type'],
  ['resourceId', 'Resource ID'],
] as const

/** Local `datetime-local` text to an instant, or null when it is not a date. */
function parseLocal(value: string): Date | null {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function buildAuditFilters(form: AuditForm): BuiltFilters {
  const errors: AuditFormErrors = {}
  const filters: AuditFilters = {}

  for (const [name, label] of TEXT_FIELDS) {
    const value = form[name].trim()
    if (value === '') continue
    if (value.length > MAX_TEXT) errors[name] = `${label} can be at most ${MAX_TEXT} characters.`
    else filters[name] = value
  }

  if (form.outcome === 'success' || form.outcome === 'failure') filters.outcome = form.outcome

  const userId = form.userId.trim()
  if (userId !== '') {
    if (/^\d+$/.test(userId) && Number(userId) >= 1 && Number(userId) <= MAX_USER_ID) filters.userId = Number(userId)
    else errors.userId = `User ID must be a whole number from 1 to ${MAX_USER_ID}.`
  }

  const from = form.from.trim() === '' ? null : parseLocal(form.from.trim())
  const to = form.to.trim() === '' ? null : parseLocal(form.to.trim())
  if (form.from.trim() !== '' && !from) errors.from = 'Enter a valid start date and time.'
  if (form.to.trim() !== '' && !to) errors.to = 'Enter a valid end date and time.'
  if (from && to && to.getTime() <= from.getTime()) errors.to = 'The end must be after the start.'
  if (!errors.from && from) filters.createdFrom = from.toISOString()
  if (!errors.to && to) filters.createdTo = to.toISOString()

  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, filters }
}

function timeFormat(timeZone: string | undefined, zoneName?: 'short') {
  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
    timeZone,
    timeZoneName: zoneName,
  })
}

/** The instant (parsed from its own offset) in the viewer's zone, or `timeZone` when given. */
export function formatAuditTime(iso: string, timeZone?: string): string {
  return timeFormat(timeZone).format(new Date(iso))
}

/** The zone times are shown in, stated once, e.g. "Europe/London (GMT+1)". */
export function zoneLabel(timeZone?: string, now: Date = new Date()): string {
  const name = timeZone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  const short = timeFormat(timeZone, 'short').formatToParts(now).find((part) => part.type === 'timeZoneName')?.value
  return short && short !== name ? `${name} (${short})` : name
}

export const describeUser = (userId: number | null) => (userId === null ? 'No user recorded' : `User #${userId}`)

export const describeResource = (type: string, id: string | null) => ({ type, id: id === null ? '—' : `#${id}` })

const KNOWN_ACTIONS: Readonly<Record<string, string>> = {
  'patient.create': 'Patient created',
  'patient.update': 'Patient updated',
  'patient.delete': 'Patient deleted',
  'provider.create': 'Provider created',
  'provider.update': 'Provider updated',
  'provider.delete': 'Provider deleted',
  'appointment.create': 'Appointment created',
  'appointment.update': 'Appointment updated',
  'appointment.cancel': 'Appointment cancelled',
  'hl7.control_id_conflict': 'HL7 control ID conflict',
  'hl7.source_refused': 'HL7 sender refused',
  'hl7.inbound_purge': 'HL7 message records purged',
  'hl7.update_held': 'HL7 update held as possibly stale',
  'identity.event_order_require': 'Interface update ordering required',
  'identity.event_order_ignore': 'Interface update ordering switched off',
  'identity.event_order_reset': 'Interface message times reset',
  'hl7.payload_read': 'HL7 payload read by an operator',
  'hl7.payload_delete': 'HL7 payload deleted',
  'hl7.payload_expire': 'Expired HL7 payloads deleted',
  'identity.legacy_review': 'Legacy identifiers reviewed for a namespace',
  'identity.legacy_review_withdraw': 'Legacy identifier review withdrawn',
  'identity.credential_issue': 'Interface credential issued',
  'identity.credential_revoke': 'Interface credential revoked',
  'identity.credential_require': 'Interface now requires its credential',
  'identity.credential_allow_account': 'Interface accepts account tokens again',
  'hl7.sender_held': 'HL7 sender held for unreconciled identifiers',
  'hl7.reconciliation_required': 'HL7 identity needs reconciliation',
  'identity.reconcile': 'Identifier reconciled',
  'identity.namespace_create': 'Identifier namespace declared',
  'identity.interface_create': 'HL7 interface configured',
  'identity.interface_activate': 'HL7 interface activated',
  'identity.interface_deactivate': 'HL7 interface deactivated',
}

/** A friendlier label for a known action, or null: unknown actions are shown verbatim only. */
export function actionLabel(action: string): string | null {
  return Object.hasOwn(KNOWN_ACTIONS, action) ? KNOWN_ACTIONS[action] : null
}
