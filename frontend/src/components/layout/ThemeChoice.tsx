import { useId } from 'react'
import { cx } from '../../lib/cx'
import { THEME_OPTIONS } from '../../theme/themeOptions'
import { useThemePreference } from '../../theme/useThemePreference'
import { Icon } from '../ui/Icon'

/**
 * Light / Dark / System as a native radio group of three cards (Settings → Appearance, the only place
 * the theme is chosen). Each card has an icon, a text label and a one-line description; the chosen
 * card is outlined and says "Selected", so the state never depends on colour alone. Arrow keys move
 * between choices as in any radio group, and a choice applies at once.
 */
export function ThemeChoice({ className }: { className?: string }) {
  const { preference, setPreference, persisted } = useThemePreference()
  const labelId = useId()
  const name = useId()

  return (
    <div className={className}>
      <p id={labelId} className="mb-2 text-sm font-medium text-ink">
        Theme
      </p>
      <div role="radiogroup" aria-labelledby={labelId} className="grid gap-3 sm:grid-cols-3">
        {THEME_OPTIONS.map((option) => {
          const checked = option.value === preference
          return (
            <label
              key={option.value}
              className={cx(
                'flex cursor-pointer flex-col gap-3 rounded-panel border p-4 text-sm transition-colors duration-150 ease-standard',
                'has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus',
                checked
                  ? 'border-accent bg-accent-subtle ring-1 ring-accent ring-inset'
                  : 'border-line-control bg-surface hover:bg-surface-hover',
              )}
            >
              <input
                type="radio"
                name={name}
                value={option.value}
                checked={checked}
                onChange={() => setPreference(option.value)}
                className="sr-only"
              />
              <span className="flex items-center justify-between gap-2">
                <span
                  aria-hidden="true"
                  className={cx(
                    'flex size-9 items-center justify-center rounded-control',
                    checked ? 'bg-surface text-accent-ink' : 'bg-surface-sunken text-ink-secondary',
                  )}
                >
                  <Icon name={option.icon} className="size-5" />
                </span>
                {checked && (
                  // The radio's checked state already tells assistive technology; this is the visible cue.
                  <span aria-hidden="true" className="inline-flex items-center gap-1 text-xs font-semibold text-accent-ink">
                    <Icon name="check" className="size-4" />
                    Selected
                  </span>
                )}
              </span>
              <span className="flex flex-col">
                <span className="font-semibold text-ink">{option.label}</span>
                <span className="text-ink-secondary">{option.hint}</span>
              </span>
            </label>
          )
        })}
      </div>
      {!persisted && (
        <p role="status" className="mt-2 text-sm text-warning-fg">
          Browser storage is unavailable, so this choice applies until the page is reloaded.
        </p>
      )}
    </div>
  )
}
