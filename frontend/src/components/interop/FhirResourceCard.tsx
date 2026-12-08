import type { FhirResource } from '../../api/fhir'
import { describeResource } from '../../lib/fhirDisplay'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Icon } from '../ui/Icon'

interface Props {
  resource: FhirResource
  onOpen: (title: string) => void
}

/** One search result: a readable summary built from the fields present, and a read-only view. */
export function FhirResourceCard({ resource, onOpen }: Props) {
  const { title, summary } = describeResource(resource)
  return (
    <article className="flex h-full flex-col gap-3 rounded-panel border border-line bg-surface p-4 shadow-panel">
      <div className="min-w-0">
        <h3 className="text-sm font-semibold break-words text-ink">{title}</h3>
        <p className="mt-1">
          <Badge>
            {resource.resourceType}/{resource.id}
          </Badge>
        </p>
      </div>
      {summary.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          {summary.map((detail) => (
            <div key={`${detail.label}-${detail.value}`} className="contents">
              <dt className="text-ink-muted">{detail.label}</dt>
              <dd className="min-w-0 break-words text-ink">{detail.value}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="mt-auto pt-1">
        <Button size="sm" onClick={() => onOpen(title)} aria-label={`View resource: ${title}`}>
          <Icon name="file" className="size-4" />
          View resource
        </Button>
      </div>
    </article>
  )
}
