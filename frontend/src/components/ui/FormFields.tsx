import { useId } from 'react'
import { cx } from '../../lib/cx'
import { Icon } from './Icon'

const controlClasses =
  'block w-full rounded-control border-0 bg-surface py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control placeholder:text-ink-muted focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden disabled:bg-surface-sunken disabled:text-ink-muted'

interface SearchFieldProps {
  label: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  className?: string
}

/** Search input with a visible label above it, like the other toolbar controls. */
export function SearchField({ label, value, onChange, placeholder, className }: SearchFieldProps) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">
        {label}
      </label>
      <div className="relative">
        <Icon
          name="search"
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-muted"
        />
        <input
          id={id}
          type="search"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={placeholder}
          autoComplete="off"
          spellCheck={false}
          className={cx(controlClasses, 'pr-3 pl-9')}
        />
      </div>
    </div>
  )
}

export interface SelectOption<V extends string> {
  value: V
  label: string
}

interface SelectFieldProps<V extends string> {
  label: string
  value: V
  options: ReadonlyArray<SelectOption<V>>
  onChange: (value: V) => void
  /** Hide the label visually (still announced to screen readers). */
  hideLabel?: boolean
  className?: string
  hint?: string
  error?: string
  /** The control's id, e.g. so an error summary can link to it. Generated when omitted. */
  id?: string
  required?: boolean
  disabled?: boolean
}

export function SelectField<V extends string>({
  label,
  value,
  options,
  onChange,
  hideLabel = false,
  className,
  hint,
  error,
  id: givenId,
  required,
  disabled,
}: SelectFieldProps<V>) {
  const generatedId = useId()
  const id = givenId ?? generatedId
  const hintId = `${id}-hint`
  const describedBy = [hint && hintId, error && `${id}-error`].filter(Boolean).join(' ') || undefined
  return (
    <div className={className}>
      <label htmlFor={id} className={hideLabel ? 'sr-only' : 'mb-1.5 block text-sm font-medium text-ink'}>
        {label}
        {required && (
          <span className="text-danger-fg" aria-hidden="true">
            {' '}
            *
          </span>
        )}
      </label>
      <select
        id={id}
        value={value}
        required={required}
        disabled={disabled}
        aria-describedby={describedBy}
        aria-invalid={error ? true : undefined}
        onChange={(event) => onChange(event.target.value as V)}
        className={cx(controlClasses, 'pr-8 pl-3', error && 'ring-2 ring-danger-fg focus:ring-danger-fg')}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {hint && (
        <p id={hintId} className="mt-1.5 text-xs text-ink-muted">
          {hint}
        </p>
      )}
      {error && <FieldError id={`${id}-error`} message={error} />}
    </div>
  )
}

interface TextFieldProps {
  label: string
  value: string
  onChange: (value: string) => void
  hint?: string
  required?: boolean
  error?: string
  maxLength?: number
  type?: 'text' | 'password' | 'date'
  autoComplete?: string
  disabled?: boolean
  /** Bounds for a date field, as YYYY-MM-DD. */
  min?: string
  max?: string
  /** The input's id, e.g. so an error summary can link to it. Generated when omitted. */
  id?: string
}

export function TextField({
  label,
  value,
  onChange,
  hint,
  required,
  error,
  maxLength,
  type = 'text',
  autoComplete,
  disabled,
  min,
  max,
  id: givenId,
}: TextFieldProps) {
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
        type={type}
        value={value}
        required={required}
        maxLength={maxLength}
        autoComplete={autoComplete}
        disabled={disabled}
        min={min}
        max={max}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
        className={cx(controlClasses, 'px-3', error && 'ring-2 ring-danger-fg focus:ring-danger-fg')}
      />
      {hint && (
        <p id={`${id}-hint`} className="mt-1.5 text-xs text-ink-muted">
          {hint}
        </p>
      )}
      {error && <FieldError id={`${id}-error`} message={error} />}
    </div>
  )
}

interface CheckboxFieldProps {
  label: string
  description?: string
  checked: boolean
  onChange: (checked: boolean) => void
}

export function CheckboxField({ label, description, checked, onChange }: CheckboxFieldProps) {
  const id = useId()
  return (
    <div className="flex gap-3">
      <div className="flex h-6 items-center">
        <input
          id={id}
          type="checkbox"
          checked={checked}
          onChange={(event) => onChange(event.target.checked)}
          aria-describedby={description ? `${id}-description` : undefined}
          className="size-4 rounded border-line-control accent-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
        />
      </div>
      <div className="text-sm">
        <label htmlFor={id} className="font-medium text-ink">
          {label}
        </label>
        {description && (
          <p id={`${id}-description`} className="text-ink-muted">
            {description}
          </p>
        )}
      </div>
    </div>
  )
}

/** A field's validation message: text plus an icon, linked to the field with aria-describedby. */
function FieldError({ id, message }: { id: string; message: string }) {
  return (
    <p id={id} className="mt-1.5 flex items-start gap-1 text-xs font-medium text-danger-fg">
      <Icon name="xCircle" className="mt-px size-3.5 shrink-0" />
      {message}
    </p>
  )
}
