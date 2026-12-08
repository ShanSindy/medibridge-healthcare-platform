import { useId, type FormEvent } from 'react'
import type { AuditForm, AuditFormErrors } from '../../lib/auditDisplay'
import { Button } from '../ui/Button'
import { SelectField, TextField, type SelectOption } from '../ui/FormFields'
import { Icon } from '../ui/Icon'

const OUTCOMES: SelectOption<AuditForm['outcome']>[] = [
  { value: '', label: 'Any' },
  { value: 'success', label: 'Success' },
  { value: 'failure', label: 'Failure' },
]

interface AuditFiltersProps {
  draft: AuditForm
  errors: AuditFormErrors
  canClear: boolean
  onChange: <K extends keyof AuditForm>(name: K, value: AuditForm[K]) => void
  onSubmit: () => void
  onClear: () => void
}

/** Date and time in the viewer's local time; sent to the backend as an instant. */
function DateTimeField({
  label,
  value,
  error,
  onChange,
}: {
  label: string
  value: string
  error?: string
  onChange: (value: string) => void
}) {
  const id = useId()
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-ink">
        {label}
      </label>
      <input
        id={id}
        type="datetime-local"
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        onChange={(event) => onChange(event.target.value)}
        className={`block w-full rounded-control border-0 bg-surface px-3 py-2 text-sm text-ink shadow-panel ring-1 ring-inset ring-line-control focus:ring-2 focus:ring-inset focus:ring-focus focus:outline-hidden ${error ? 'ring-2 ring-danger-fg focus:ring-danger-fg' : ''}`}
      />
      {error && (
        <p id={`${id}-error`} className="mt-1.5 flex items-start gap-1 text-xs font-medium text-danger-fg">
          <Icon name="xCircle" className="mt-px size-3.5 shrink-0" />
          {error}
        </p>
      )}
    </div>
  )
}

/** The filters `GET /audit-logs` supports, applied by Search or Enter (never while typing). */
export function AuditFilters({ draft, errors, canClear, onChange, onSubmit, onClear }: AuditFiltersProps) {
  function submit(event: FormEvent) {
    event.preventDefault()
    onSubmit()
  }
  return (
    <form
      role="search"
      aria-label="Filter audit events"
      onSubmit={submit}
      className="space-y-4 rounded-panel border border-line bg-surface px-5 py-4 shadow-panel"
    >
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <TextField
          label="Action"
          hint="Exact action name, e.g. patient.create"
          value={draft.action}
          error={errors.action}
          maxLength={100}
          autoComplete="off"
          onChange={(value) => onChange('action', value)}
        />
        <TextField
          label="Resource type"
          hint="Exact name, e.g. patient"
          value={draft.resourceType}
          error={errors.resourceType}
          maxLength={100}
          autoComplete="off"
          onChange={(value) => onChange('resourceType', value)}
        />
        <TextField
          label="Resource ID"
          hint="Exact identifier"
          value={draft.resourceId}
          error={errors.resourceId}
          maxLength={100}
          autoComplete="off"
          onChange={(value) => onChange('resourceId', value)}
        />
        <TextField
          label="User ID"
          hint="Number of the user who acted"
          value={draft.userId}
          error={errors.userId}
          maxLength={10}
          autoComplete="off"
          onChange={(value) => onChange('userId', value)}
        />
        <SelectField
          label="Outcome"
          value={draft.outcome}
          options={OUTCOMES}
          onChange={(value) => onChange('outcome', value)}
        />
        <DateTimeField label="From" value={draft.from} error={errors.from} onChange={(value) => onChange('from', value)} />
        <DateTimeField label="To" value={draft.to} error={errors.to} onChange={(value) => onChange('to', value)} />
        <div className="flex items-end gap-2">
          <Button type="submit" variant="primary">
            <Icon name="search" className="size-4" />
            Search
          </Button>
          <Button onClick={onClear} disabled={!canClear}>
            Clear filters
          </Button>
        </div>
      </div>
    </form>
  )
}
