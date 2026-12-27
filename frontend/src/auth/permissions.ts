/**
 * Frontend mirror of the backend role permissions (`permissions.py`).
 *
 * Used only to decide what the interface shows and which pages mount; the backend
 * enforces every permission on every request. `permissions.test.ts` parses
 * `permissions.py` and fails when this mirror and the backend differ.
 *
 * Fails closed: an unknown role, a missing role, or an unknown permission has no access.
 */

export const ROLES = ['admin', 'clinician', 'scheduler', 'viewer'] as const
export type Role = (typeof ROLES)[number]

export const PERMISSIONS = {
  'patients:read': ['admin', 'clinician', 'scheduler'],
  'patients:write': ['admin', 'clinician'],
  'providers:read': ['admin', 'clinician', 'scheduler', 'viewer'],
  'providers:write': ['admin'],
  'appointments:read': ['admin', 'clinician', 'scheduler'],
  'appointments:write': ['admin', 'scheduler'],
  'users:manage': ['admin'],
  'audit:read': ['admin'],
  'dashboard:read': ['admin', 'clinician'],
  'integration:read': ['admin'],
  'identity:manage': ['admin'],
} as const satisfies Record<string, readonly Role[]>

export type Permission = keyof typeof PERMISSIONS

export function isRole(value: unknown): value is Role {
  return typeof value === 'string' && (ROLES as readonly string[]).includes(value)
}

/** Whether `role` holds `permission`. Anything not recognised is denied. */
export function hasPermission(role: unknown, permission: Permission): boolean {
  if (!isRole(role) || !Object.hasOwn(PERMISSIONS, permission)) return false
  const allowed: readonly Role[] = PERMISSIONS[permission]
  return allowed.includes(role)
}

/** The roles that hold `permission`, for explanatory text. */
export function rolesWith(permission: Permission): readonly Role[] {
  return Object.hasOwn(PERMISSIONS, permission) ? PERMISSIONS[permission] : []
}
