import { isApiError } from '../../services/http'

/**
 * Failures after which a write may still have been applied: the request may have reached the server
 * (no response, timeout, 5xx), or the server answered with success but an unreadable body. These are
 * never reported as "not saved", and nothing is resent automatically.
 */
const UNCERTAIN_KINDS = ['network', 'timeout', 'server', 'invalid_response'] as const

export const isUncertainOutcome = (error: unknown): boolean => UNCERTAIN_KINDS.some((kind) => isApiError(error, kind))

export const UNCERTAIN_TITLE = 'We couldn’t confirm whether this change was saved'
export const UNCERTAIN_MESSAGE =
  'The request may have reached MediBridge. Nothing is sent again automatically. Check the schedule before trying again, so the change is not applied twice.'

export const CONFLICT_MESSAGE =
  'This provider already has a scheduled appointment during that time. Choose a different time; what you entered is kept.'

export const FORBIDDEN_MESSAGE = 'Your account is not allowed to change appointments.'

export const GONE_MESSAGE = 'This appointment no longer exists. Close this dialog; the schedule has been refreshed.'

/** The error as text for the user: fixed per kind, or a recognised backend explanation (never raw backend text). */
export const messageOf = (error: unknown, fallback: string): string => (error instanceof Error ? error.message : fallback)

/** True when `iso` and `other` are the same instant. */
export const sameInstant = (iso: string, other: string): boolean => new Date(iso).getTime() === new Date(other).getTime()
