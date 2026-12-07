import type { ReactNode } from 'react'
import { cx } from '../../lib/cx'

export interface Column<T> {
  key: string
  header: string
  cell: (row: T) => ReactNode
  className?: string
  /** Hide the visible header text (it stays available to screen readers). */
  hideHeader?: boolean
}

interface DataTableProps<T> {
  /** Describes the table for assistive technology. */
  caption: string
  columns: Column<T>[]
  rows: T[]
  getRowKey: (row: T) => string | number
  /** Rendered in place of the body when `rows` is empty. */
  emptyState: ReactNode
  minWidth?: string
}

/**
 * Semantic, horizontally scrollable table. Cells are 16 px apart with 20 px at the edges, matching
 * the card padding.
 * The scroll region is keyboard-focusable so it can be scrolled without a mouse. It is also the
 * containing block (`relative`), so visually hidden header text (absolutely positioned) scrolls
 * with the table instead of widening the page on narrow screens.
 */
export function DataTable<T>({ caption, columns, rows, getRowKey, emptyState, minWidth = '760px' }: DataTableProps<T>) {
  if (rows.length === 0) return <>{emptyState}</>

  return (
    <div
      role="region"
      aria-label={caption}
      tabIndex={0}
      className="relative overflow-x-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
    >
      <table className="w-full border-collapse text-left text-sm tabular-nums" style={{ minWidth }}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-line bg-surface-sunken">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={cx(
                  'px-4 py-2.5 text-xs font-semibold whitespace-nowrap text-ink-secondary first:pl-5 last:pr-5',
                  column.className,
                )}
              >
                <span className={column.hideHeader ? 'sr-only' : undefined}>{column.header}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line-subtle">
          {rows.map((row) => (
            <tr key={getRowKey(row)} className="transition-colors hover:bg-surface-sunken">
              {columns.map((column) => (
                <td key={column.key} className={cx('px-4 py-3 align-middle text-ink first:pl-5 last:pr-5', column.className)}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
