import type { ReactNode } from 'react'
import { cx, focusRing } from '../../lib/cx'
import { Icon } from './Icon'

interface StatCardProps {
  label: string
  value: string
  /** Short supporting context shown under the value. */
  detail: ReactNode
  href?: string
  linkLabel?: string
}

/**
 * A single headline metric. Deliberately a number, not a chart, and without a decorative icon:
 * the label names the metric. Lay several out with StatGrid so a row never leaves a gap.
 */
export function StatCard({ label, value, detail, href, linkLabel }: StatCardProps) {
  return (
    <div className="flex min-w-0 flex-col rounded-panel border border-line bg-surface p-5 shadow-panel">
      <p className="text-sm font-medium text-ink-secondary">{label}</p>
      <p className="mt-1.5 text-3xl font-semibold tracking-tight text-ink tabular-nums">{value}</p>
      <p className="mt-1 text-sm text-ink-muted">{detail}</p>
      {href && linkLabel && (
        <a
          href={href}
          className={cx(
            'mt-auto inline-flex items-center gap-1 self-start rounded pt-4 text-sm font-medium text-accent-ink underline-offset-4 hover:underline',
            focusRing,
          )}
        >
          {linkLabel}
          <Icon name="chevronRight" className="size-4" />
        </a>
      )}
    </div>
  )
}

/**
 * Lays out metric cards in rows that always fill the width: cards are at least 13rem wide and
 * share any remaining space, so five metrics never leave an empty cell as a fixed grid would.
 * Cards in a row stretch to the same height (StatCard sets no height of its own for this reason).
 */
export function StatGrid({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap gap-4 *:flex-[1_1_13rem]">{children}</div>
}
