import type { ButtonHTMLAttributes, Ref } from 'react'
import { cx, focusRing } from '../../lib/cx'
import { Icon, type IconName } from './Icon'

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
type Size = 'sm' | 'md'

const VARIANTS: Record<Variant, string> = {
  primary: 'bg-accent text-ink-inverse shadow-panel hover:bg-accent-hover disabled:bg-accent/50',
  secondary:
    'bg-surface text-ink ring-1 ring-inset ring-line-control shadow-panel hover:bg-surface-sunken disabled:text-ink-disabled disabled:ring-line-strong',
  ghost: 'text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:text-ink-disabled',
  danger: 'bg-danger-fg text-ink-inverse shadow-panel hover:bg-danger-hover disabled:bg-danger-fg/50',
}

const SIZES: Record<Size, string> = {
  sm: 'gap-1.5 px-2.5 py-1.5 text-sm',
  md: 'gap-2 px-3.5 py-2 text-sm',
}

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  size?: Size
  /** Shows a spinner, disables the button and marks it busy; keep the label meaningful. */
  loading?: boolean
  ref?: Ref<HTMLButtonElement>
}

export function Button({
  variant = 'secondary',
  size = 'md',
  loading = false,
  disabled,
  className,
  type = 'button',
  children,
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cx(
        'inline-flex items-center justify-center rounded-control font-medium transition-colors duration-150 ease-standard disabled:cursor-not-allowed',
        SIZES[size],
        VARIANTS[variant],
        focusRing,
        className,
      )}
      {...props}
    >
      {loading && <Icon name="spinner" className="size-4 animate-spin" />}
      {children}
    </button>
  )
}

interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children' | 'aria-label'> {
  icon: IconName
  /** Accessible name; required because the button shows no text. */
  label: string
  ref?: Ref<HTMLButtonElement>
}

/** Square, icon-only button with a 40px target and an accessible name. */
export function IconButton({ icon, label, className, type = 'button', ...props }: IconButtonProps) {
  return (
    <button
      type={type}
      className={cx(
        'inline-flex size-10 shrink-0 items-center justify-center rounded-control text-ink-secondary transition-colors duration-150 ease-standard hover:bg-surface-hover hover:text-ink disabled:cursor-not-allowed disabled:text-ink-disabled',
        focusRing,
        className,
      )}
      {...props}
    >
      <Icon name={icon} className="size-5" />
      <span className="sr-only">{label}</span>
    </button>
  )
}
