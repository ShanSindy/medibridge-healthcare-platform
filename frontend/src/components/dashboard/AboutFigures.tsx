import { Icon } from '../ui/Icon'

/**
 * "About these figures": how each number on the page is defined, behind a native disclosure so it
 * is available without crowding the dashboard. Definitions only; no data.
 */
export function AboutFigures({ items }: { items: Array<[term: string, definition: string]> }) {
  return (
    <details className="group rounded-panel border border-line bg-surface shadow-panel">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-panel px-5 py-3.5 text-sm font-medium text-ink hover:bg-surface-hover [&::-webkit-details-marker]:hidden">
        <Icon name="info" className="size-4 text-ink-muted" />
        About these figures
        <Icon name="chevronDown" className="ml-auto size-4 text-ink-muted transition-transform group-open:rotate-180" />
      </summary>
      <dl className="grid gap-x-8 gap-y-3 border-t border-line-subtle px-5 py-4 text-sm md:grid-cols-2">
        {items.map(([term, definition]) => (
          <div key={term}>
            <dt className="font-medium text-ink">{term}</dt>
            <dd className="text-ink-muted">{definition}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}
