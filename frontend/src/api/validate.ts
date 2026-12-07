/**
 * Small runtime checks for API responses. TypeScript types describe what the backend should send;
 * these confirm it did, at the trust boundary, before data reaches the UI. Not a general schema
 * library: only what the contracts in this folder need.
 *
 * A failed check throws `invalid_response` with a fixed message. The offending value is never put
 * in the message, so clinical data cannot leak into the UI or logs through an error.
 */
import { ApiError } from '../services/http'

export const INVALID_RESPONSE_MESSAGE = 'The MediBridge API returned data in an unexpected format.'

/** Where a check failed, e.g. `items[3].received_at`. For tests and debugging; not shown to users. */
export class InvalidResponseError extends ApiError {
  readonly path: string

  constructor(path: string) {
    super('invalid_response', INVALID_RESPONSE_MESSAGE)
    this.path = path
  }
}

export function fail(path: string): never {
  throw new InvalidResponseError(path)
}

export function record(value: unknown, path: string): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) fail(path)
  return value as Record<string, unknown>
}

export function array<T>(value: unknown, path: string, item: (value: unknown, path: string) => T): T[] {
  if (!Array.isArray(value)) fail(path)
  return value.map((entry, index) => item(entry, `${path}[${index}]`))
}

export function string(value: unknown, path: string): string {
  if (typeof value !== 'string') fail(path)
  return value
}

/** `null` and an absent field both mean "no value". */
export function optionalString(value: unknown, path: string): string | null {
  return value === undefined || value === null ? null : string(value, path)
}

export function integer(value: unknown, path: string, { min = 0 }: { min?: number } = {}): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < min) fail(path)
  return value
}

export function optionalInteger(value: unknown, path: string, options?: { min?: number }): number | null {
  return value === undefined || value === null ? null : integer(value, path, options)
}

export function oneOf<const T extends string>(value: unknown, path: string, allowed: readonly T[]): T {
  if (typeof value !== 'string' || !(allowed as readonly string[]).includes(value)) fail(path)
  return value as T
}

const DATE = /^\d{4}-\d{2}-\d{2}$/
/** Date and time with an explicit offset or Z, as the backend serializes aware datetimes. */
const DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/

/** A calendar date (YYYY-MM-DD) that exists. */
export function isoDate(value: unknown, path: string): string {
  const text = string(value, path)
  if (!DATE.test(text) || Number.isNaN(Date.parse(`${text}T00:00:00Z`))) fail(path)
  const [year, month, day] = text.split('-').map(Number)
  const parsed = new Date(Date.UTC(year, month - 1, day))
  if (parsed.getUTCMonth() !== month - 1 || parsed.getUTCDate() !== day) fail(path)
  return text
}

/** A timezone-aware timestamp. Naive timestamps are rejected: their instant is ambiguous. */
export function isoDateTime(value: unknown, path: string): string {
  const text = string(value, path)
  if (!DATE_TIME.test(text) || Number.isNaN(Date.parse(text))) fail(path)
  return text
}
