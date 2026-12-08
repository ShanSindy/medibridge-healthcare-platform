import { describe, expect, it } from 'vitest'
import {
  EMPTY_AUDIT_FORM,
  actionLabel,
  buildAuditFilters,
  formatAuditTime,
  describeUser,
  describeResource,
  zoneLabel,
} from './auditDisplay'

const form = (patch: Partial<typeof EMPTY_AUDIT_FORM>) => ({ ...EMPTY_AUDIT_FORM, ...patch })

describe('buildAuditFilters', () => {
  it('omits empty and whitespace-only fields', () => {
    expect(buildAuditFilters(form({ action: '   ' }))).toEqual({ ok: true, filters: {} })
  })

  it('maps each field to its backend filter, trimmed', () => {
    const result = buildAuditFilters(
      form({
        action: ' patient.create ',
        resourceType: 'patient',
        resourceId: '12',
        outcome: 'failure',
        userId: '7',
        from: '2026-03-01T10:00',
        to: '2026-03-02T10:00',
      }),
    )
    expect(result).toEqual({
      ok: true,
      filters: {
        action: 'patient.create',
        resourceType: 'patient',
        resourceId: '12',
        outcome: 'failure',
        userId: 7,
        createdFrom: new Date('2026-03-01T10:00').toISOString(),
        createdTo: new Date('2026-03-02T10:00').toISOString(),
      },
    })
  })

  it.each(['0', '-1', '1.5', 'abc', '2147483648', '1e3', ' 12x'])('rejects user id %s', (userId) => {
    const result = buildAuditFilters(form({ userId }))
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.errors.userId).toMatch(/whole number/)
  })

  it('accepts the largest user id', () => {
    expect(buildAuditFilters(form({ userId: '2147483647' }))).toEqual({ ok: true, filters: { userId: 2147483647 } })
  })

  it('rejects text over 100 characters', () => {
    const result = buildAuditFilters(form({ action: 'a'.repeat(101), resourceType: 'b'.repeat(101), resourceId: 'c'.repeat(101) }))
    expect(result.ok).toBe(false)
    if (!result.ok) expect(Object.keys(result.errors).sort()).toEqual(['action', 'resourceId', 'resourceType'])
  })

  it('rejects a To that is not after From', () => {
    for (const to of ['2026-03-01T10:00', '2026-03-01T09:00']) {
      const result = buildAuditFilters(form({ from: '2026-03-01T10:00', to }))
      expect(result.ok).toBe(false)
      if (!result.ok) expect(result.errors.to).toMatch(/after/)
    }
  })

  it('rejects an unparseable date', () => {
    const result = buildAuditFilters(form({ from: 'nonsense' }))
    expect(result.ok).toBe(false)
  })
})

describe('display helpers', () => {
  it('shows the instant in the requested zone, honouring the value offset', () => {
    expect(formatAuditTime('2026-03-01T10:00:00+02:00', 'UTC')).toBe('Mar 1, 2026, 8:00:00 AM')
    expect(formatAuditTime('2026-03-01T23:30:00-05:00', 'UTC')).toBe('Mar 2, 2026, 4:30:00 AM')
  })

  it('names the zone once', () => {
    expect(zoneLabel('UTC')).toMatch(/UTC/)
  })

  it('describes users and resources without lookups', () => {
    expect(describeUser(12)).toBe('User #12')
    expect(describeUser(null)).toBe('No user recorded')
    expect(describeResource('patient', '5')).toEqual({ type: 'patient', id: '#5' })
    expect(describeResource('patient', null)).toEqual({ type: 'patient', id: '—' })
  })

  it('labels known actions only, and passes unknown ones through as null', () => {
    expect(actionLabel('appointment.cancel')).toBe('Appointment cancelled')
    expect(actionLabel('something.new')).toBeNull()
    // Only actions the backend records get a label: it does not audit reads of patients.
    expect(actionLabel('patient.read')).toBeNull()
    expect(actionLabel('toString')).toBeNull()
  })
})
