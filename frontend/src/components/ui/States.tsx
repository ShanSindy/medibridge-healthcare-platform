import type { ReactNode } from 'react'
import { cx } from '../../lib/cx'
import { Button } from './Button'
import { Icon, type IconName } from './Icon'

/** A placeholder block for content that is loading. Purely visual: hidden from assistive technology. */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cx('animate-pulse rounded bg-surface-sunken', className)} />
}

interface LoadingStateProps {
  label: string
  /** Number of skeleton rows to render. */
  rows?: number
}

/** Announces `label` politely and shows skeleton rows shaped like a list. */
export function LoadingState({ label, rows = 6 }: LoadingStateProps) {
  return (
    <div role="status" aria-live="polite" className="rounded-panel border border-line bg-surface p-5 shadow-panel">
      <span className="sr-only">{label}…</span>
      <div aria-hidden="true" className="space-y-4">
        <Skeleton className="h-4 w-1/3 bg-line" />
        {Array.from({ length: rows }, (_, index) => (
          <div key={index} className="flex items-center gap-4">
            <Skeleton className="size-9 shrink-0 rounded-full" />
            <Skeleton className="h-3 flex-1" />
            <Skeleton className="hidden h-3 w-24 sm:block" />
            <Skeleton className="hidden h-3 w-16 md:block" />
          </div>
        ))}
      </div>
    </div>
  )
}

type StateTone = 'neutral' | 'danger' | 'locked'

const STATE_ICON_CLASSES: Record<StateTone, string> = {
  neutral: 'bg-surface-sunken text-ink-muted',
  danger: 'bg-danger-bg text-danger-fg',
  locked: 'bg-warning-bg text-warning-fg',
}

interface StatePanelProps {
  icon: IconName
  tone?: StateTone
  title: string
  description?: ReactNode
  action?: ReactNode
  /** 2 when the state stands directly under the page heading; 3 (default) inside a section. */
  headingLevel?: 2 | 3
}

/** The shared layout of the empty, error and access states: icon, heading, explanation, one next action. */
export function StatePanel({ icon, tone = 'neutral', title, description, action, headingLevel = 3 }: StatePanelProps) {
  const Heading = headingLevel === 2 ? 'h2' : 'h3'
  return (
    <div className="flex flex-col items-center px-6 py-12 text-center">
      <div className={cx('flex size-11 items-center justify-center rounded-full', STATE_ICON_CLASSES[tone])}>
        <Icon name={icon} className="size-5" />
      </div>
      <Heading className="mt-4 text-sm font-semibold text-ink">{title}</Heading>
      {description && <div className="mt-1 max-w-md text-sm text-ink-muted">{description}</div>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  )
}

interface EmptyStateProps {
  icon?: IconName
  title: string
  description?: ReactNode
  action?: ReactNode
  headingLevel?: 2 | 3
}

export function EmptyState({ icon = 'inbox', ...props }: EmptyStateProps) {
  return <StatePanel icon={icon} {...props} />
}

interface ErrorStateProps {
  title?: string
  message: string
  onRetry?: () => void
}

/** An error the user can act on; announced as an alert. */
export function ErrorState({ title = 'Unable to load data', message, onRetry }: ErrorStateProps) {
  return (
    <div role="alert" className="rounded-panel border border-danger-line bg-surface shadow-panel">
      <StatePanel
        icon="alert"
        tone="danger"
        headingLevel={2}
        title={title}
        description={<p className="max-w-lg text-ink-secondary">{message}</p>}
        action={
          onRetry && (
            <Button onClick={onRetry}>
              <Icon name="refresh" className="size-4" />
              Try again
            </Button>
          )
        }
      />
    </div>
  )
}
