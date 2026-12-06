/**
 * Route access policy, shared by navigation and the route guard.
 *
 * In API mode a page mounts only when the decision is `allow`, so a page the user may
 * not see never renders and never starts a request. In demo mode every page shows
 * synthetic, in-browser data and makes no authenticated request, so all pages are
 * allowed and nobody signs in.
 *
 * The backend remains authoritative: an allowed page still handles 401 and 403.
 */
import type { DataSource } from '../config/api'
import type { AuthSession } from '../services/auth'
import { hasPermission, rolesWith, type Permission } from './permissions'

export type RouteAccess =
  /** Anyone, signed in or not. The page must not request protected data. */
  | { kind: 'public' }
  /** Any signed-in user. */
  | { kind: 'authenticated' }
  /** A signed-in user whose role holds the permission. */
  | { kind: 'permission'; permission: Permission }

export type AccessDecision = 'allow' | 'sign_in' | 'forbidden'

export function decideAccess(
  access: RouteAccess,
  mode: DataSource,
  session: Pick<AuthSession, 'user'> | null,
): AccessDecision {
  if (mode !== 'api') return 'allow'
  if (access.kind === 'public') return 'allow'
  if (!session) return 'sign_in'
  if (access.kind === 'authenticated') return 'allow'
  // Without a recognised role (profile not loaded, or unknown role) access is denied.
  return hasPermission(session.user?.role, access.permission) ? 'allow' : 'forbidden'
}

/** Who may open a page, in words, for the sign-in and access-denied states. */
export function accessNote(access: RouteAccess): string {
  if (access.kind !== 'permission') return 'Any active MediBridge account can sign in.'
  return `Access requires the ${formatRoles(rolesWith(access.permission))} role.`
}

function formatRoles(roles: readonly string[]): string {
  if (roles.length <= 1) return roles.join('')
  return `${roles.slice(0, -1).join(', ')} or ${roles[roles.length - 1]}`
}
