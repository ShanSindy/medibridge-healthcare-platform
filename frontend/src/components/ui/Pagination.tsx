import type { PageSlice } from '../../lib/pagination'
import { Button } from './Button'
import { Icon } from './Icon'

interface PaginationProps {
  slice: Pick<PageSlice<unknown>, 'page' | 'pageCount' | 'first' | 'last' | 'total'>
  /** Plural noun for the rows, e.g. "patients". */
  noun: string
  onPageChange: (page: number) => void
  /** Announce the visible range (default). Off when the page already has one status message for it. */
  announce?: boolean
}

/**
 * Previous / next paging with the visible range announced politely. Hidden when everything fits on
 * one page. Buttons stay in the tab order when disabled would strand focus, so they use aria-disabled.
 */
export function Pagination({ slice, noun, onPageChange, announce = true }: PaginationProps) {
  const { page, pageCount, first, last, total } = slice
  if (pageCount <= 1) return null

  const atStart = page <= 1
  const atEnd = page >= pageCount

  return (
    <nav
      aria-label={`${noun} pages`}
      className="flex flex-wrap items-center justify-between gap-3 border-t border-line-subtle px-5 py-3"
    >
      <p className="text-sm text-ink-muted tabular-nums" aria-live={announce ? 'polite' : undefined}>
        <span className="font-medium text-ink">
          {first}–{last}
        </span>{' '}
        of {total} {noun} · Page {page} of {pageCount}
      </p>
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          aria-disabled={atStart || undefined}
          className={atStart ? 'cursor-not-allowed text-ink-disabled ring-line-strong hover:bg-surface' : undefined}
          onClick={() => !atStart && onPageChange(page - 1)}
        >
          <Icon name="chevronLeft" className="size-4" />
          Previous
        </Button>
        <Button
          size="sm"
          aria-disabled={atEnd || undefined}
          className={atEnd ? 'cursor-not-allowed text-ink-disabled ring-line-strong hover:bg-surface' : undefined}
          onClick={() => !atEnd && onPageChange(page + 1)}
        >
          Next
          <Icon name="chevronRight" className="size-4" />
        </Button>
      </div>
    </nav>
  )
}
