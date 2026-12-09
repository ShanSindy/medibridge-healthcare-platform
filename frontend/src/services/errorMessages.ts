/**
 * Which backend error text may be shown to a user.
 *
 * Backend text is never passed through just because it was cleaned: some 422 responses carry
 * `str(exception)`, and a future handler could echo a submitted value, an identifier or an internal
 * error. Only these are shown:
 * - an exact match against the fixed messages the backend's handlers raise (404, 409, 422);
 * - a validation list (`detail: [{loc, msg, type}]`), rebuilt from its structured `type` and a
 *   recognised field label, using messages written here. The backend's own `msg` is never displayed.
 * Anything else yields null, and the caller shows its generic message for the status.
 */

/** Fixed `detail` / OperationOutcome `diagnostics` strings raised by the backend routers. */
const KNOWN_MESSAGES: ReadonlySet<string> = new Set([
  'Patient not found',
  'Provider not found',
  'Appointment not found',
  'Practitioner not found',
  'PractitionerRole not found',
  'starts_before must be later than starts_from.',
  'This provider already has a scheduled appointment during the requested time.',
  'Patient has appointments and cannot be deleted.',
  'Provider has appointments and cannot be deleted.',
  'A provider with this email already exists.',
  'Invalid FHIR request parameters',
  "'from' must be a date as YYYY-MM-DD",
  "'to' must be a date as YYYY-MM-DD",
  "'from' must be a valid calendar date",
  "'to' must be a valid calendar date",
  // Dashboard trends window (dashboard_service.resolve_window); fixed text, no submitted values.
  "'from' and 'to' must be given together",
  "'from' must not be after 'to'",
  "'to' must not be in the future",
  'The window must not exceed 90 days',
])

/** Messages for the backend's sanitized validation `type` codes (see safe_validation_detail). */
const VALIDATION_MESSAGES: Readonly<Record<string, string>> = {
  missing: 'is required',
  int_parsing: 'must be a whole number',
  int_type: 'must be a whole number',
  float_parsing: 'must be a number',
  float_type: 'must be a number',
  bool_parsing: 'must be true or false',
  bool_type: 'must be true or false',
  date_parsing: 'must be a valid date',
  date_type: 'must be a valid date',
  datetime_parsing: 'must be a valid date and time',
  datetime_type: 'must be a valid date and time',
  string_type: 'must be text',
  string_too_short: 'is too short',
  string_too_long: 'is too long',
  string_pattern_mismatch: 'is not in the required format',
  literal_error: 'is not an allowed value',
  enum: 'is not an allowed value',
  extra_forbidden: 'is not an accepted field',
  greater_than: 'is too small',
  greater_than_equal: 'is too small',
  less_than: 'is too large',
  less_than_equal: 'is too large',
  value_error: 'is not valid',
  assertion_error: 'is not valid',
}

/**
 * Labels for the field names the backend's request contracts declare (request bodies, query and
 * path parameters), written here. A `loc` name is shown only through this map, so a value the
 * server places in `loc` - even one shaped like a field name - is never displayed; any other name
 * reads "A value ...". Labels are lower case because they can appear mid-sentence.
 */
const FIELD_LABELS: ReadonlyMap<string, string> = new Map([
  // Request bodies: patients, providers, appointments, sign-in.
  ['first_name', 'first name'],
  ['last_name', 'last name'],
  ['date_of_birth', 'date of birth'],
  ['gender', 'gender'],
  ['specialty', 'specialty'],
  ['email', 'email'],
  ['phone', 'phone'],
  ['patient_id', 'patient'],
  ['provider_id', 'provider'],
  ['starts_at', 'start time'],
  ['ends_at', 'end time'],
  ['reason', 'reason'],
  ['status', 'status'],
  ['version', 'record version'],
  ['username', 'username'],
  ['password', 'password'],
  // Query parameters.
  ['limit', 'limit'],
  ['offset', 'offset'],
  ['_count', 'page size'],
  ['_offset', 'page offset'],
  ['count', 'count'],
  ['from', 'from date'],
  ['to', 'to date'],
  ['family', 'family name'],
  ['given', 'given name'],
  ['identifier', 'identifier'],
  ['name', 'name'],
  ['include_details', 'include details'],
  ['sort', 'sort'],
  ['starts_from', 'range start'],
  ['starts_before', 'range end'],
  ['created_from', 'created from'],
  ['created_to', 'created to'],
  ['received_from', 'received from'],
  ['received_to', 'received to'],
  ['message_type', 'message type'],
  ['sending_application', 'sending application'],
  ['sending_facility', 'sending facility'],
  ['action', 'action'],
  ['outcome', 'outcome'],
  ['resource_type', 'resource type'],
  ['resource_id', 'resource ID'],
  ['user_id', 'user'],
  // Path parameters.
  ['appointment_id', 'appointment ID'],
  ['practitioner_id', 'practitioner ID'],
  ['role_id', 'role ID'],
])
const LOCATIONS = new Set(['body', 'query', 'path'])
const MAX_VALIDATION_ITEMS = 5

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function validationItem(item: unknown): string | null {
  if (!isRecord(item) || typeof item.type !== 'string') return null
  const problem = VALIDATION_MESSAGES[item.type] ?? VALIDATION_MESSAGES.value_error
  const loc = Array.isArray(item.loc) ? item.loc : []
  const label = LOCATIONS.has(loc[0] as string) && typeof loc[1] === 'string' ? FIELD_LABELS.get(loc[1]) : undefined
  return label ? `${label} ${problem}` : `A value ${problem}`
}

/** The user-facing explanation for a 404, 409 or 422 body, or null when none is recognised. */
export function recognisedErrorMessage(payload: unknown): string | null {
  if (!isRecord(payload)) return null
  if (payload.resourceType === 'OperationOutcome') {
    const issues = Array.isArray(payload.issue) ? payload.issue : []
    const known = issues
      .map((issue) => (isRecord(issue) ? issue.diagnostics : null))
      .filter((text): text is string => typeof text === 'string' && KNOWN_MESSAGES.has(text))
    return known.length === issues.length && known.length > 0 ? [...new Set(known)].join('; ') : null
  }
  const { detail } = payload
  if (typeof detail === 'string') return KNOWN_MESSAGES.has(detail) ? detail : null
  if (Array.isArray(detail) && detail.length > 0) {
    const messages = detail.slice(0, MAX_VALIDATION_ITEMS).map(validationItem)
    if (messages.some((message) => message === null)) return null
    const unique = [...new Set(messages as string[])]
    const more = detail.length > MAX_VALIDATION_ITEMS ? ' (and other problems)' : ''
    return `${unique.join('; ')}${more}.`.replace(/^./, (first) => first.toUpperCase())
  }
  return null
}

/**
 * The machine-readable `code` of a 409 the backend marks as a state conflict on an appointment, only when it
 * is one of these two (never an arbitrary backend string): the version the client sent is stale, or the
 * appointment's status does not allow the change.
 */
export const CONFLICT_CODES = ['appointment_version_conflict', 'appointment_state_conflict'] as const
export type ConflictCode = (typeof CONFLICT_CODES)[number]

export function recognisedConflictCode(payload: unknown): ConflictCode | null {
  if (!isRecord(payload)) return null
  return CONFLICT_CODES.find((code) => code === payload.code) ?? null
}
