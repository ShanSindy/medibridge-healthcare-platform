import type { AsyncState } from '../../hooks/useAsync'
import { formatClock } from '../../lib/format'
import type { CheckState, SystemStatus } from '../../services/systemStatus'
import { Badge, type BadgeTone } from '../ui/Badge'
import { Card } from '../ui/Card'

const STATE_BADGES: Record<CheckState, { tone: BadgeTone; label: string }> = {
  operational: { tone: 'success', label: 'Operational' },
  unavailable: { tone: 'danger', label: 'Unavailable' },
  not_connected: { tone: 'neutral', label: 'Not connected' },
  not_reported: { tone: 'neutral', label: 'Not reported' },
}

interface SystemStatusCardProps {
  state: AsyncState<SystemStatus>
  /** When the checks last completed, or null if they have not yet. */
  checkedAt: number | null
}

export function SystemStatusCard({ state, checkedAt }: SystemStatusCardProps) {
  return (
    <Card
      title="System status"
      description={checkedAt === null ? 'Not checked yet' : `Last checked ${formatClock(checkedAt)}`}
      // A container: the checks sit side by side when the card spans the page, stacked in a column.
      bodyClassName="p-0 @container"
    >
      {state.status === 'loading' && (
        <p role="status" className="px-5 py-6 text-sm text-ink-muted">
          Checking services…
        </p>
      )}

      {state.status === 'error' && (
        <p role="alert" className="px-5 py-6 text-sm text-danger-fg">
          Status checks could not run: {state.error.message}
        </p>
      )}

      {state.status === 'success' && (
        <ul className="divide-y divide-line-subtle @5xl:grid @5xl:grid-cols-[repeat(auto-fit,minmax(16rem,1fr))] @5xl:divide-x @5xl:divide-y-0">
          {state.data.checks.map((check) => {
            const badge = STATE_BADGES[check.state]
            return (
              <li key={check.id} className="flex items-start justify-between gap-3 px-5 py-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-ink">{check.name}</p>
                  <p className="text-xs text-ink-muted">{check.detail}</p>
                </div>
                <Badge tone={badge.tone} icon className="shrink-0">
                  {badge.label}
                </Badge>
              </li>
            )
          })}
        </ul>
      )}
    </Card>
  )
}
