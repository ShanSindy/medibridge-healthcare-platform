import type { ReactNode } from 'react'
import { cx } from '../../lib/cx'
import { Badge } from './Badge'
import { Icon, type IconName } from './Icon'

/** Compact label marking content as synthetic demo data. */
export function DemoBadge() {
  return (
    <Badge tone="warning" icon>
      Demo data
    </Badge>
  )
}

type CalloutTone = 'info' | 'warning' | 'success' | 'danger'

const CALLOUT_STYLES: Record<CalloutTone, { classes: string; icon: IconName }> = {
  info: { classes: 'border-info-line bg-info-bg text-info-fg', icon: 'info' },
  warning: { classes: 'border-warning-line bg-warning-bg text-warning-fg', icon: 'alert' },
  success: { classes: 'border-success-line bg-success-bg text-success-fg', icon: 'check' },
  danger: { classes: 'border-danger-line bg-danger-bg text-danger-fg', icon: 'xCircle' },
}

interface CalloutProps {
  title: string
  children: ReactNode
  tone?: CalloutTone
  className?: string
}

/** A short, page-level notice. Not announced: use it for context that is present when the page renders. */
export function Callout({ title, children, tone = 'info', className }: CalloutProps) {
  const { classes, icon } = CALLOUT_STYLES[tone]
  return (
    <div className={cx('flex gap-3 rounded-panel border px-4 py-3.5 text-sm', classes, className)}>
      <Icon name={icon} className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0">
        <p className="font-semibold">{title}</p>
        <div className="mt-0.5 text-ink-secondary">{children}</div>
      </div>
    </div>
  )
}

interface AvatarProps {
  initials: string
  size?: 'sm' | 'md' | 'lg'
}

export function Avatar({ initials, size = 'md' }: AvatarProps) {
  const sizes = { sm: 'size-8 text-xs', md: 'size-9 text-xs', lg: 'size-12 text-sm' }
  return (
    <span
      aria-hidden="true"
      className={cx(
        'inline-flex shrink-0 items-center justify-center rounded-full bg-accent-subtle font-semibold text-accent-ink ring-1 ring-inset ring-accent-line',
        sizes[size],
      )}
    >
      {initials}
    </span>
  )
}

interface CodeBlockProps {
  label: string
  code: string
}

/** Scrollable, keyboard-focusable code sample. */
export function CodeBlock({ label, code }: CodeBlockProps) {
  return (
    <figure className="min-w-0 overflow-hidden rounded-control border border-code-line bg-code-bg">
      <figcaption className="border-b border-code-line px-4 py-2 text-xs font-medium text-code-muted">{label}</figcaption>
      <pre
        tabIndex={0}
        className="overflow-x-auto p-4 font-mono text-[0.8125rem] leading-relaxed text-code-ink focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
      >
        <code>{code}</code>
      </pre>
    </figure>
  )
}

interface ResultCountProps {
  shown: number
  total: number
  noun: string
  /**
   * The list is paginated, so not every match is on screen: count matches instead of claiming
   * they are all shown (the pager states which rows are visible).
   */
  paginated?: boolean
}

export function ResultCount({ shown, total, noun, paginated = false }: ResultCountProps) {
  if (paginated) {
    return (
      <p className="text-sm text-ink-muted" aria-live="polite">
        {shown === total ? (
          <>
            <span className="font-medium text-ink tabular-nums">{total}</span> {noun}
          </>
        ) : (
          <>
            <span className="font-medium text-ink tabular-nums">{shown}</span> of{' '}
            <span className="tabular-nums">{total}</span> {noun} match
          </>
        )}
      </p>
    )
  }
  return (
    <p className="text-sm text-ink-muted" aria-live="polite">
      Showing <span className="font-medium text-ink tabular-nums">{shown}</span> of{' '}
      <span className="tabular-nums">{total}</span> {noun}
    </p>
  )
}
