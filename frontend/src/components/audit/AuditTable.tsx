import type { AuditEvent } from '../../api/activity'
import { actionLabel, describeResource, describeUser, formatAuditTime } from '../../lib/auditDisplay'
import { Badge } from '../ui/Badge'
import { DataTable, type Column } from '../ui/DataTable'

const COLUMNS: Column<AuditEvent>[] = [
  {
    key: 'time',
    header: 'Time',
    className: 'whitespace-nowrap',
    cell: (event) => <time dateTime={event.createdAt}>{formatAuditTime(event.createdAt)}</time>,
  },
  { key: 'user', header: 'User', cell: (event) => describeUser(event.userId) },
  {
    key: 'action',
    header: 'Action',
    cell: (event) => {
      const label = actionLabel(event.action)
      return (
        <>
          <span className="font-mono text-[0.8125rem] break-all">{event.action}</span>
          {label && <span className="block text-xs text-ink-muted">{label}</span>}
        </>
      )
    },
  },
  {
    key: 'resource',
    header: 'Resource',
    cell: (event) => {
      const resource = describeResource(event.resourceType, event.resourceId)
      return (
        <>
          <span className="font-mono text-[0.8125rem] break-all">{resource.type}</span>{' '}
          <span className="text-ink-secondary">{resource.id}</span>
        </>
      )
    },
  },
  {
    key: 'outcome',
    header: 'Outcome',
    cell: (event) =>
      event.outcome === 'success' ? (
        <Badge tone="success" icon>
          Success
        </Badge>
      ) : (
        <Badge tone="danger" icon>
          Failure
        </Badge>
      ),
  },
]

/** Events exactly as the server ordered them (newest first); only listed fields, all as text. */
export function AuditTable({ events }: { events: AuditEvent[] }) {
  return (
    <DataTable
      caption="Audit events"
      columns={COLUMNS}
      rows={events}
      getRowKey={(event) => event.id}
      emptyState={null}
      minWidth="720px"
    />
  )
}
