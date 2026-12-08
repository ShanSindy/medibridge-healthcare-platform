import { useCallback, useState } from 'react'
import { hasPermission } from '../auth/permissions'
import { AuditLiveView } from '../components/audit/AuditLiveView'
import { AccessDeniedState } from '../components/auth/AccessDeniedState'
import { DATA_SOURCE } from '../config/api'
import { useAuthSession } from '../hooks/useAuthSession'
import type { AuthUser } from '../services/auth'
import { Badge } from '../components/ui/Badge'
import { Card } from '../components/ui/Card'
import { Icon } from '../components/ui/Icon'
import { Callout } from '../components/ui/Misc'
import { EmptyState } from '../components/ui/States'

const EVENT_FIELDS = [
  { field: 'action', description: 'What happened, e.g. a record was created, read or updated.' },
  { field: 'resource_type', description: 'The kind of record affected, such as a patient or appointment.' },
  { field: 'resource_id', description: 'Identifier of the affected record, when applicable.' },
  { field: 'outcome', description: 'Either success or failure.' },
  { field: 'user_id', description: 'The authenticated user who performed the action.' },
  { field: 'details', description: 'Supporting context. Never contains passwords, tokens or patient data.' },
]

/** Column headers with their share of the width: fixed for short values, flexible for text. */
const COLUMNS = [
  { header: 'Time', className: 'w-48' },
  { header: 'User', className: 'w-44' },
  { header: 'Action', className: '' },
  { header: 'Resource', className: '' },
  { header: 'Outcome', className: 'w-36' },
]

const PLANNED = [
  'Paginated event history using the endpoint’s limit and offset parameters.',
  'Filters for action, resource type, outcome and date range.',
  'Access restricted to users holding the audit:read permission.',
  'Export of filtered results for compliance reviews.',
]

/**
 * Audit history is recorded by the backend but not read by this page yet, so the page shows the
 * table's structure, the recorded fields and how outcomes will appear, and no events at all.
 */
export function AuditLogsPage() {
  return DATA_SOURCE === 'api' ? <ApiAuditView /> : <PlannedAuditPage />
}

function ApiAuditView() {
  const { session } = useAuthSession()
  // The route guard shows sign-in while signed out; this only guards a render race.
  if (!session) return null
  // Keyed by session, so a new sign-in (even with an identical token) starts afresh.
  return <ApiAudit key={session.id} user={session.user} />
}

function ApiAudit({ user }: { user: AuthUser | null }) {
  // Set when the server refuses the role (e.g. it changed after sign-in).
  const [refused, setRefused] = useState(false)
  const onForbidden = useCallback(() => setRefused(true), [])
  // No request is made without audit:read; the backend still enforces it.
  if (refused || !hasPermission(user?.role, 'audit:read')) {
    return (
      <AccessDeniedState
        title="You don’t have access to audit logs"
        user={user}
        explanation="Audit logs are available to administrators only. Ask an administrator for access, or sign in with a different account."
      />
    )
  }
  return <AuditLiveView onForbidden={onForbidden} />
}

function PlannedAuditPage() {
  return (
    <div className="space-y-6">
      <Callout title="Planned feature — audit events are not loaded" tone="info">
        The backend records audit events and exposes them at <code className="font-mono">GET /audit-logs</code> for
        administrators with the <code className="font-mono">audit:read</code> permission. This page will display them
        once dashboard authentication is in place. No audit data is shown or fabricated here.
      </Callout>

      <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_22rem]">
        <Card title="Audit events" description="Security and data-access history" bodyClassName="p-0">
          <div
            role="region"
            aria-label="Audit events (not yet connected)"
            tabIndex={0}
            className="relative overflow-x-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
          >
            <table className="w-full min-w-[720px] table-fixed text-left text-sm">
              <caption className="sr-only">Audit events (not yet connected)</caption>
              <thead>
                <tr className="border-b border-line bg-surface-sunken">
                  {COLUMNS.map((column) => (
                    <th
                      key={column.header}
                      scope="col"
                      className={`px-4 py-2.5 text-xs font-semibold whitespace-nowrap text-ink-secondary first:pl-5 last:pr-5 ${column.className}`}
                    >
                      {column.header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td colSpan={COLUMNS.length}>
                    <EmptyState
                      icon="lock"
                      title="No audit events to display"
                      description="Sign-in and API integration are required before audit history can be retrieved."
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </Card>

        <div className="grid content-start gap-6 md:grid-cols-2 2xl:grid-cols-1">
          <Card title="Event fields" description="Recorded by the backend for each audit event">
            <dl className="divide-y divide-line-subtle">
              {EVENT_FIELDS.map((item) => (
                <div key={item.field} className="py-2.5 first:pt-0 last:pb-0">
                  <dt className="font-mono text-sm text-ink">{item.field}</dt>
                  <dd className="mt-0.5 text-sm text-ink-secondary">{item.description}</dd>
                  {item.field === 'outcome' && (
                    <dd className="mt-2">
                      <ul aria-label="Outcome values" className="flex flex-wrap gap-2">
                        <li>
                          <Badge tone="success" icon>
                            Success
                          </Badge>
                        </li>
                        <li>
                          <Badge tone="danger" icon>
                            Failure
                          </Badge>
                        </li>
                      </ul>
                    </dd>
                  )}
                </div>
              ))}
            </dl>
          </Card>

          <Card title="Planned capabilities">
            <ul className="space-y-3">
              {PLANNED.map((item) => (
                <li key={item} className="flex gap-3 text-sm text-ink-secondary">
                  <Icon name="check" className="mt-0.5 size-4 shrink-0 text-accent" />
                  {item}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  )
}
