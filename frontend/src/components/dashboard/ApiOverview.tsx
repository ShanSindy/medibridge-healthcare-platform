import { accessNote } from '../../auth/access'
import { hasPermission } from '../../auth/permissions'
import { useAsync } from '../../hooks/useAsync'
import { useAuthSession } from '../../hooks/useAuthSession'
import { Card } from '../ui/Card'
import { EmptyState } from '../ui/States'
import { getSystemStatus } from '../../services/systemStatus'
import { ClinicalDashboard } from './ClinicalDashboard'
import { SystemStatusCard } from './SystemStatusCard'

/**
 * Dashboard for API mode. The analytics mount only for a role with `dashboard:read` (admin,
 * clinician), so another role never requests them; the backend still decides which sections each
 * role receives. Keyed by session, so a new session (even with an identical token) starts afresh and
 * nothing from an earlier one is shown.
 */
export function ApiOverview() {
  const { session } = useAuthSession()
  if (!hasPermission(session?.user?.role, 'dashboard:read')) return <NoDashboardAccess />
  return <ClinicalDashboard key={session?.id} role={session?.user?.role} />
}

const fetchApiStatus = (signal: AbortSignal) => getSystemStatus({ source: 'api', signal })

function NoDashboardAccess() {
  // The public health check only; no dashboard or clinical request is made.
  const status = useAsync(fetchApiStatus)
  return (
    <div className="space-y-6">
      <Card>
        <EmptyState
          icon="lock"
          title="Dashboard analytics aren’t available to your account"
          description={`${accessNote({ kind: 'permission', permission: 'dashboard:read' })} The pages your account can open are in the navigation.`}
        />
      </Card>
      <SystemStatusCard state={status.state} checkedAt={status.lastSuccessAt} />
    </div>
  )
}
