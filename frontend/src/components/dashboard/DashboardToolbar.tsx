import type { ReactNode } from 'react'
import { DEMO_NOW } from '../../lib/clock'
import { cx } from '../../lib/cx'
import { formatClock, formatLongDate } from '../../lib/format'
import { PageActions } from '../layout/PageHeader'
import { Button } from '../ui/Button'
import { Icon } from '../ui/Icon'

interface DashboardToolbarProps {
  /** When the dashboard data last loaded successfully, or null if it has not. */
  lastRefreshedAt: number | null
  refreshing: boolean
  disabled: boolean
  onRefresh: () => void
  /** Data-source badge shown beside the refresh button. */
  badge: ReactNode
  /** Replaces the local calendar date, e.g. with the server's reporting date. */
  dateLabel?: string
}

export function DashboardToolbar({ lastRefreshedAt, refreshing, disabled, onRefresh, badge, dateLabel }: DashboardToolbarProps) {
  return (
    <PageActions>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <p className="font-medium text-ink-secondary">{dateLabel ?? formatLongDate(DEMO_NOW)}</p>
        <p className="text-ink-muted" aria-live="polite">
          {lastRefreshedAt === null ? 'No successful refresh yet' : `Last refreshed ${formatClock(lastRefreshedAt)}`}
        </p>
      </div>
      <div className="flex items-center gap-3">
        {badge}
        <Button onClick={onRefresh} disabled={disabled}>
          <Icon name="refresh" className={cx('size-4', refreshing && 'animate-spin')} />
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </Button>
      </div>
    </PageActions>
  )
}
