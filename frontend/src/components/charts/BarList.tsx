import type { CountSlice } from '../../types/domain'

interface BarListProps {
  rows: CountSlice[]
  /** Fill color for the bars. */
  color: string
}

/**
 * Horizontal share-of-total bars. Every count and percentage is printed, so
 * the bars themselves are decorative.
 */
export function BarList({ rows, color }: BarListProps) {
  const total = rows.reduce((sum, row) => sum + row.count, 0)

  return (
    <dl className="space-y-4">
      {rows.map((row) => {
        const percent = total === 0 ? 0 : Math.round((row.count / total) * 100)
        return (
          <div key={row.label} className="grid grid-cols-[1fr_auto] items-baseline gap-x-3 text-sm">
            <dt className="font-medium text-ink">{row.label}</dt>
            <dd className="text-ink-muted tabular-nums">
              <span className="font-semibold text-ink">{row.count}</span> · {percent}%
            </dd>
            <dd aria-hidden="true" className="col-span-2 mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-sunken">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{ width: `${percent}%`, backgroundColor: color }}
              />
            </dd>
          </div>
        )
      })}
    </dl>
  )
}
