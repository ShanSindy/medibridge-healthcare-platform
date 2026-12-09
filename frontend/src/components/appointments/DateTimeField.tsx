import { useId } from 'react'
import { cx } from '../../lib/cx'
import { Icon } from '../ui/Icon'

interface Props {
  label: string
  /** `YYYY-MM-DDTHH:mm`, the local time the browser reports. */
  value: string
  onChange: (value: string) => void
  id?: string
  required?: boolean
  error?: string
  hint?: string
  disabled?: boolean
}

const controlClasses =
  'block w-full rounded-control border-0 bg-surface px-3 py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden disabled:bg-surface-sunken disabled:text-ink-muted'

/** A local date and time input styled like the shared form fields (which have no date-time type). */
export function DateTimeField({ label, value, onChange, id: givenId, required, error, hint, disabled }: Props) {
  const generatedId = useId()
  const id = givenId ?? generatedId
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ') || undefined
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">
        {label}
        {required && (
          <span className="text-danger-fg" aria-hidden="true">
            {' '}
            *
          </span>
        )}
      </label>
      <input
        id={id}
        type="datetime-local"
        value={value}
        required={required}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
        className={cx(controlClasses, error && 'ring-2 ring-danger-fg focus:ring-danger-fg')}
      />
      {hint && (
        <p id={`${id}-hint`} className="mt-1.5 text-xs text-ink-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="mt-1.5 flex items-start gap-1 text-xs font-medium text-danger-fg">
          <Icon name="xCircle" className="mt-px size-3.5 shrink-0" />
          {error}
        </p>
      )}
    </div>
  )
}
