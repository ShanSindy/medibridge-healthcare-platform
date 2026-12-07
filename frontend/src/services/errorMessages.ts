/**
 * Which backend error text may be shown to a user.
 *
 * Backend text is never passed through just because it was cleaned: some 422 responses carry
 * `str(exception)`, and a future handler could echo a submitted value, an identifier or an internal
 * error. Only these are shown:
 * - an exact match against the fixed messages the backend's handlers raise (404, 409, 422);
 * - a validation list (`detail: [{loc, msg, type}]`), rebuilt from its structured `type` and a
 *   field name, using messages written here. The backend's own `msg` is never displayed.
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
 * A field name the request itself declares (e.g. `limit`, `date_of_birth`). Lower-case letters and
 * underscores only, so an identifier, number, email or free text the backend might place in `loc`
 * can never be shown; the backend already replaces untrusted locations with "?".
 */
const FIELD_NAME = /^[a-z][a-z_]{0,39}$/
const LOCATIONS = new Set(['body', 'query', 'path'])
const MAX_VALIDATION_ITEMS = 5

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function validationItem(item: unknown): string | null {
  if (!isRecord(item) || typeof item.type !== 'string') return null
  const problem = VALIDATION_MESSAGES[item.type] ?? VALIDATION_MESSAGES.value_error
  const loc = Array.isArray(item.loc) ? item.loc : []
  const field = LOCATIONS.has(loc[0] as string) && typeof loc[1] === 'string' && FIELD_NAME.test(loc[1]) ? loc[1] : null
  return field ? `${field.replace(/_/g, ' ')} ${problem}` : `A value ${problem}`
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
