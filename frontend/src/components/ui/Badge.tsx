import type { ReactNode } from 'react'
import { cx } from '../../lib/cx'
import { Icon, type IconName } from './Icon'

export type BadgeTone = 'neutral' | 'brand' | 'info' | 'success' | 'warning' | 'danger'

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: 'bg-neutral-bg text-neutral-fg ring-neutral-line',
  brand: 'bg-accent-subtle text-accent-ink ring-accent-line',
  info: 'bg-info-bg text-info-fg ring-info-line',
  success: 'bg-success-bg text-success-fg ring-success-line',
  warning: 'bg-warning-bg text-warning-fg ring-warning-line',
  danger: 'bg-danger-bg text-danger-fg ring-danger-line',
}

/** The shape that accompanies each status colour, so status never depends on colour alone. */
const TONE_ICONS: Record<BadgeTone, IconName> = {
  neutral: 'minusCircle',
  brand: 'info',
  info: 'info',
  success: 'check',
  warning: 'alert',
  danger: 'xCircle',
}

interface BadgeProps {
  tone?: BadgeTone
  /** Shows the tone's icon (or the given one). Meaning is always carried by the text label too. */
  icon?: boolean | IconName
  children: ReactNode
  className?: string
}

export function Badge({ tone = 'neutral', icon = false, children, className }: BadgeProps) {
  const iconName = icon === true ? TONE_ICONS[tone] : icon || null
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset',
        TONE_CLASSES[tone],
        className,
      )}
    >
      {iconName && <Icon name={iconName} className="-ml-0.5 size-3.5 shrink-0" />}
      {children}
    </span>
  )
}
