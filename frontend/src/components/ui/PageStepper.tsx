import { Button } from './Button'
import { Icon } from './Icon'

interface PageStepperProps {
  /** Plural noun for the rows, e.g. "events". */
  noun: string
  /** 1-based position of the first and last row on this page; 0 when the page is empty. */
  first: number
  last: number
  hasPrevious: boolean
  /** Only a hint when the backend sends no total: a full page may be followed by an empty one. */
  hasNext: boolean
  onPrevious: () => void
  onNext: () => void
  /** Announce the visible range (default). Off when the page already has one status message for it. */
  announce?: boolean
}

/**
 * Previous / next paging for lists whose backend sends no total (`GET /audit-logs`,
 * `GET /hl7/messages`): it states the visible range and never a total or a page count.
 * Hidden when there is nothing to step to. An unavailable direction stays in the tab order
 * (aria-disabled) so focus is not stranded, like `Pagination`.
 */
export function PageStepper({ noun, first, last, hasPrevious, hasNext, onPrevious, onNext, announce = true }: PageStepperProps) {
  if (!hasPrevious && !hasNext) return null

  return (
    <nav
      aria-label={`${noun} pages`}
      className="flex flex-wrap items-center justify-between gap-3 border-t border-line-subtle px-5 py-3"
    >
      <p className="text-sm text-ink-muted tabular-nums" aria-live={announce ? 'polite' : undefined}>
        Showing{' '}
        <span className="font-medium text-ink">
          {first}–{last}
        </span>
      </p>
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          aria-disabled={!hasPrevious || undefined}
          className={!hasPrevious ? 'cursor-not-allowed text-ink-disabled ring-line-strong hover:bg-surface' : undefined}
          onClick={() => hasPrevious && onPrevious()}
        >
          <Icon name="chevronLeft" className="size-4" />
          Previous
        </Button>
        <Button
          size="sm"
          aria-disabled={!hasNext || undefined}
          className={!hasNext ? 'cursor-not-allowed text-ink-disabled ring-line-strong hover:bg-surface' : undefined}
          onClick={() => hasNext && onNext()}
        >
          Next
          <Icon name="chevronRight" className="size-4" />
        </Button>
      </div>
    </nav>
  )
}
