import { isRole, type Role } from '../../auth/permissions'
import { Badge } from '../ui/Badge'

const ROLE_LABELS: Record<Role, string> = {
  admin: 'Administrator',
  clinician: 'Clinician',
  scheduler: 'Scheduler',
  viewer: 'Viewer',
}

/**
 * The signed-in role, as the backend reports it. An unrecognised role is shown as given and marked,
 * because the permission mirror grants it nothing (see auth/permissions.ts).
 */
export function RoleBadge({ role }: { role: string }) {
  if (!isRole(role)) {
    return (
      <Badge tone="warning" icon>
        Unrecognised role: {role}
      </Badge>
    )
  }
  return (
    <Badge tone="neutral" icon="shield">
      <span className="sr-only">Role: </span>
      {ROLE_LABELS[role]}
    </Badge>
  )
}
