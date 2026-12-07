import { cx, focusRing } from '../../lib/cx'

interface SegmentedControlProps<T extends string> {
  /** Accessible name for the group, e.g. "Breakdown". */
  label: string
  options: Array<{ value: T; label: string; disabled?: boolean }>
  value: T
  onChange: (value: T) => void
}

/** Compact switch between a few views of the same data. */
export function SegmentedControl<T extends string>({ label, options, value, onChange }: SegmentedControlProps<T>) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-control bg-surface-sunken p-0.5">
      {options.map((option) => {
        const selected = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={selected}
            disabled={option.disabled}
            onClick={() => onChange(option.value)}
            className={cx(
              'min-h-8 rounded-md px-3 py-1 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50',
              focusRing,
              selected ? 'bg-surface text-ink shadow-panel ring-1 ring-line' : 'text-ink-secondary hover:text-ink',
            )}
          >
            {option.label}
          </button>
        )
      })}
    </div>
  )
}
