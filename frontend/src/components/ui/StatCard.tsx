import type { ReactNode } from 'react'
import { Icon, type IconName } from './Icon'

interface StatCardProps {
  label: string
  value: string
  icon: IconName
  /** Short supporting context shown under the value. */
  detail: ReactNode
  href?: string
  linkLabel?: string
}

/** A single headline metric. Deliberately a number, not a chart. */
export function StatCard({ label, value, icon, detail, href, linkLabel }: StatCardProps) {
  return (
    <div className="flex h-full flex-col rounded-panel border border-line bg-surface p-5 shadow-panel transition-shadow hover:shadow-raised">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm font-medium text-ink-muted">{label}</p>
        <span className="flex size-9 shrink-0 items-center justify-center rounded-control bg-brand-50 text-accent-ink">
          <Icon name={icon} className="size-[18px]" />
        </span>
      </div>
      <p className="mt-2 text-3xl font-semibold tracking-tight text-ink tabular-nums">{value}</p>
      <p className="mt-1 text-sm text-ink-muted">{detail}</p>
      {href && linkLabel && (
        <a
          href={href}
          className="mt-auto inline-flex items-center gap-1 self-start pt-4 rounded text-sm font-medium text-accent-ink hover:text-accent-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600"
        >
          {linkLabel}
          <Icon name="chevronRight" className="size-4" />
        </a>
      )}
    </div>
  )
}
