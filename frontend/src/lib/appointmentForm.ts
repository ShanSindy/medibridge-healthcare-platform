/**
 * Booking and rescheduling input: validation that mirrors the backend (end after start, reason up to
 * 500 characters, both references chosen), and plain-words descriptions of a time slot. The server
 * stays authoritative; it also refuses overlaps for one provider, which only it can know.
 */
import { formatOffset, parseLocalDateTime, zoneName } from './appointmentTime'

export const REASON_MAX_LENGTH = 500

export interface SlotValues {
  start: string
  end: string
  reason: string
}

export interface SlotErrors {
  start?: string
  end?: string
  reason?: string
}

export interface ResolvedSlot {
  startsAt: string
  endsAt: string
  reason: string | null
  /** Notes about repeated local times, to show before the user confirms. */
  notes: string[]
}

type Resolved = { ok: true; slot: ResolvedSlot } | { ok: false; errors: SlotErrors }

type TimeResult = { kind: 'error'; error: string } | { kind: 'ok'; date: Date; note: string | null }

function resolveTime(value: string, name: 'start' | 'end'): TimeResult {
  if (value === '') return { kind: 'error', error: `Enter a ${name} time` }
  const parsed = parseLocalDateTime(value)
  if (parsed.kind === 'invalid') return { kind: 'error', error: `Enter a valid ${name} time` }
  if (parsed.kind === 'gap') {
    return {
      kind: 'error',
      error: `This ${name} time does not exist in ${zoneName()} because the clocks move forward. Choose another time.`,
    }
  }
  return {
    kind: 'ok',
    date: parsed.date,
    note: parsed.ambiguous
      ? `This ${name} time occurs twice because the clocks go back. The earlier one (${parsed.offsetLabel}) will be used.`
      : null,
  }
}

/** Reads the form's local date and time fields into instants, or says what is wrong with each. */
export function resolveSlot(values: SlotValues): Resolved {
  const errors: SlotErrors = {}
  const start = resolveTime(values.start, 'start')
  const end = resolveTime(values.end, 'end')
  if (start.kind === 'error') errors.start = start.error
  if (end.kind === 'error') errors.end = end.error
  if (start.kind === 'ok' && end.kind === 'ok' && end.date.getTime() <= start.date.getTime()) {
    errors.end = 'End time must be after the start time'
  }
  if (values.reason.length > REASON_MAX_LENGTH) {
    errors.reason = `Reason must be ${REASON_MAX_LENGTH} characters or fewer`
  }
  if (Object.keys(errors).length > 0 || start.kind !== 'ok' || end.kind !== 'ok') return { ok: false, errors }
  const reason = values.reason.trim()
  return {
    ok: true,
    slot: {
      startsAt: start.date.toISOString(),
      endsAt: end.date.toISOString(),
      reason: reason === '' ? null : reason,
      notes: [start.note, end.note].filter((note): note is string => note !== null),
    },
  }
}

const DATE = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('en-US', { hour: 'numeric', minute: '2-digit' })

/** Intl may separate the time from AM/PM with a narrow no-break space; plain spaces read and match better. */
const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, ' ')

/** "Mon, Jun 1, 2026, 9:00 AM – 9:30 AM" (the end carries its date when it is on another day). */
export function describeSlot(startsAt: string, endsAt: string): string {
  const start = new Date(startsAt)
  const end = new Date(endsAt)
  const sameDay = DATE.format(start) === DATE.format(end)
  const endText = sameDay ? TIME.format(end) : `${DATE.format(end)}, ${TIME.format(end)}`
  return plain(`${DATE.format(start)}, ${TIME.format(start)} – ${endText}`)
}

/** The offset in force at an instant, e.g. "UTC-04:00". */
export const offsetAt = (iso: string) => formatOffset(new Date(iso))
